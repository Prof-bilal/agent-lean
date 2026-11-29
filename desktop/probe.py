#!/usr/bin/env python3
"""Phase 0: which kernel signals track the delay of returning to a trimmed app? Trims only apps it starts.

usage: probe.py [--smoke | --calibrate | --selftest | --report]     --calibrate also saves the per-page costs
"""
import fcntl
import json
import mmap
import os
import select
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, NamedTuple

from app_sleep import ROOT, available_mb, cgroup_of
from native_bench import isolate

SMOKE = "--smoke" in sys.argv
HERE = Path(__file__).parent
OUT = HERE / ("smoke-probe.jsonl" if SMOKE else "probe-results.jsonl")
CALIBRATION = Path.home() / ".local/state/app-sleep/calibration.json"
REPS = 1 if SMOKE else 5
FRACTIONS = (0.0, 0.5, 1.0)
SHAPES = {"anon": (384, 0), "file": (0, 384), "mixed": (256, 128)}  # MiB
TABS = 2 if SMOKE else 6
KEYS = ("pswpin", "workingset_refault_anon", "workingset_refault_file", "pgmajfault",
        "pgsteal_proactive", "pgsteal_kswapd", "pgsteal_direct",
        "file", "shmem")  # the last two are sizes in bytes
med = statistics.median


def worker(anon_mb, file_mb, path):
    """The throwaway app: holds memory and, on request, reads one byte of every page."""
    maps = []
    if anon_mb:
        m = mmap.mmap(-1, anon_mb << 20, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
        m.madvise(mmap.MADV_NOHUGEPAGE)
        for at in range(0, len(m), 4096):  # partly random, so it compresses like real data and no page is zero
            m[at:at + 4096] = os.urandom(1200) + b"x" * 2896
        maps.append(m)
    if file_mb:
        with open(path, "w+b") as f:  # written here, so its cache is charged to this group
            for _ in range(file_mb):
                f.write(os.urandom(1 << 20))
            f.flush()
            os.fsync(f.fileno())
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            maps.append(mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ))
    for line in sys.stdin:  # the first request is answered once the memory above exists
        start = time.perf_counter()
        for m in maps:
            m[::4096]
        print((time.perf_counter() - start) * 1000, flush=True)


def scope(unit, command, **popen):
    """Start a command in its own app scope; returns (process, cgroup)."""
    proc = subprocess.Popen(["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}",
                             *command], **popen)
    for _ in range(100):
        group = cgroup_of(proc.pid) or ""
        if group.endswith(f"/{unit}.scope"):  # never measure or trim anything but our own group
            return proc, group
        time.sleep(0.1)
    stop(unit, proc)
    raise RuntimeError(f"{unit} did not get its own group")


def stop(unit, proc):
    subprocess.run(["systemctl", "--user", "kill", "--signal=SIGKILL", f"{unit}.scope"], capture_output=True)
    proc.kill()  # in case something moved it out of the scope
    proc.wait(30)


def psi(path):
    """{'some': ms, 'full': ms} total stall from a pressure file."""
    return {line.split()[0]: int(line.rsplit("total=", 1)[1]) / 1000 for line in path.read_text().splitlines()}


def disk_swap_kb():
    rows = [line.split() for line in Path("/proc/swaps").read_text().splitlines()[1:]]
    return sum(int(r[3]) for r in rows if "zram" not in r[0])


def snapshot(group, own):
    d = ROOT / group.lstrip("/")
    stat = dict(line.split() for line in (d / "memory.stat").read_text().splitlines())
    app, me, system = psi(d / "memory.pressure"), psi(own / "memory.pressure"), psi(Path("/proc/pressure/memory"))
    return {**{k: int(stat[k]) for k in KEYS},
            "current": int((d / "memory.current").read_text()), "swap": int((d / "memory.swap.current").read_text()),
            "psi_some": app["some"], "psi_full": app["full"], "own_psi_some": me["some"],
            "sys_psi_full": system["full"], "disk_swap_kb": disk_swap_kb()}


def delta(before, after):
    return {k: after[k] - before[k] for k in before}


def reclaim(group, fraction):
    d = ROOT / group.lstrip("/")
    if not fraction:
        return 0.0
    amount = int(int((d / "memory.current").read_text()) * fraction)
    start = time.monotonic()
    with open(d / "memory.reclaim", "wb", buffering=0) as f:  # one write; partial reclaim is normal
        f.write(str(amount).encode())
    return time.monotonic() - start


def measure(group, own, fraction, touch):
    """Trim, wait, come back, then come back again for the warm reference."""
    before = snapshot(group, own)
    trim_s = reclaim(group, fraction)
    trimmed = snapshot(group, own)
    time.sleep(1 if SMOKE else 5)
    away = snapshot(group, own)
    touch_ms = touch()
    back = snapshot(group, own)
    warm_ms = touch()
    return {"fraction": fraction, "trim_s": trim_s, "touch_ms": touch_ms, "warm_ms": warm_ms,
            "size_mb": before["current"] >> 20, "trim": delta(before, trimmed), "back": delta(away, back)}


class Running(NamedTuple):
    group: str
    touch: Callable[[], float]  # come back to the app; returns the milliseconds that took
    close: Callable[[], None]


def start_synthetic(unit, shape, work):
    anon, file = (m // 4 if SMOKE else m for m in SHAPES[shape])
    path = work / f"{unit}.bin"
    proc, group = scope(unit, [sys.executable, "-I", "-c",
                               f"import sys; sys.path.insert(0, {str(HERE)!r}); import probe; "
                               f"probe.worker({anon}, {file}, {str(path)!r})"],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def touch():
        proc.stdin.write("touch\n")
        proc.stdin.flush()
        return float(proc.stdout.readline())

    def close():
        stop(unit, proc)
        path.unlink(missing_ok=True)

    try:
        touch()
    except (OSError, ValueError):
        close()
        raise
    return Running(group, touch, close)


def synthetic(unit, shape, heat, fraction, own, work):
    app = start_synthetic(unit, shape, work)
    try:
        for _ in range(7 if heat == "hot" else 0):  # hot pages were used repeatedly before the trim
            app.touch()
            time.sleep(0.2)
        return measure(app.group, own, fraction, app.touch)
    finally:
        app.close()


# The same page as bench.mjs: text-like objects plus partly random bytes, and touch() reads all of it.
PAGE = """<!doctype html><body><script>
const W='memory page kernel window browser tab idle process swap cache render node value'.split(' ');
const word=()=>W[Math.random()*W.length|0]+(Math.random()*1e6|0);
window.keep=[];
for(let i=0;i<25000;i++)keep.push(JSON.parse(JSON.stringify({id:i,t:Array.from({length:60},word).join(' ')})));
window.bin=new Uint8Array(25*1048576);
for(let o=0;o<bin.length;o+=4096)crypto.getRandomValues(bin.subarray(o,o+1200));
for(let i=0;i<1500;i++)document.body.append(Object.assign(document.createElement('p'),{textContent:keep[i].t}));
window.touch=()=>{let s=0;for(const k of keep)s+=k.t.charCodeAt(0)+k.id;for(let o=0;o<bin.length;o+=4096)s+=bin[o];return s};
document.title='ready';
</script>"""


def chromium(unit, fraction, own, work):
    app = start_chromium(unit, work)
    try:
        return measure(app.group, own, fraction, app.touch)
    finally:
        app.close()


def launch_chromium(unit, work, extra=()):
    """Headless Chromium driven over --remote-debugging-pipe (fd 3 in, fd 4 out, NUL-separated JSON).

    Returns (cgroup, call(method, session=None, **params), close).
    """
    command, env = isolate(work, unit, ["chromium", "--headless=new", "--remote-debugging-pipe",
                                        "--user-data-dir={home}/data", "--no-first-run", *extra, "about:blank"])
    read_cmd, send = os.pipe()
    receive, write_reply = os.pipe()
    child = [fcntl.fcntl(fd, fcntl.F_DUPFD, 20) for fd in (read_cmd, write_reply)]  # clear of 3 and 4
    os.close(read_cmd)
    os.close(write_reply)
    # No bus: stops Chromium moving itself to another scope.
    proc, group = scope(unit, ["bash", "-c", f'exec "$@" 3<&{child[0]} 4>&{child[1]}', "bash", "env",
                               "DBUS_SESSION_BUS_ADDRESS=disabled:", *[f"{k}={v}" for k, v in env.items()], *command],
                        pass_fds=child, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for fd in child:
        os.close(fd)
    replies, count = os.fdopen(receive, "rb", buffering=0), [0]
    buffer = bytearray()

    def call(method, session=None, **params):
        count[0] += 1
        message = {"id": count[0], "method": method, "params": params}
        if session:
            message["sessionId"] = session
        os.write(send, json.dumps(message).encode() + b"\0")
        while True:
            while b"\0" not in buffer:
                if not select.select([replies], [], [], 120)[0]:
                    raise RuntimeError("timeout " + method)
                chunk = replies.read(1 << 20)
                if not chunk:
                    raise RuntimeError("chromium closed the pipe")
                buffer.extend(chunk)
            raw, _, rest = bytes(buffer).partition(b"\0")
            buffer[:] = rest
            reply = json.loads(raw)
            if reply.get("id") == count[0]:
                if "error" in reply:
                    raise RuntimeError(reply["error"]["message"])
                return reply["result"]

    def close():
        stop(unit, proc)
        os.close(send)
        replies.close()
        shutil.rmtree(work / "homes" / unit, ignore_errors=True)

    return group, call, close


def start_chromium(unit, work):
    (work / "page.html").write_text(PAGE)
    group, call, close = launch_chromium(unit, work)
    try:
        tabs = []
        for i in range(TABS):
            target = call("Target.createTarget", url=f"file://{work}/page.html?{i}")["targetId"]
            session = call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
            for _ in range(600):
                if call("Runtime.evaluate", session, expression="document.title")["result"].get("value") == "ready":
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("page did not load")
            tabs.append((target, session))

        def touch():
            start = time.perf_counter()
            for target, session in tabs:
                call("Target.activateTarget", targetId=target)
                call("Page.captureScreenshot", session, format="jpeg", quality=50)
                call("Runtime.evaluate", session, expression="touch()")
            return (time.perf_counter() - start) * 1000

        touch()
        time.sleep(1 if SMOKE else 10)
        outside = [p for p in subprocess.run(["pgrep", "-f", str(work / "homes" / unit)], capture_output=True,
                                             text=True).stdout.split() if (cgroup_of(p) or group) != group]
        if outside:
            raise RuntimeError(f"browser processes outside our scope: {outside}")
    except BaseException:
        close()
        raise
    return Running(group, touch, close)


def slope(points):
    """Least-squares ms per page through the origin, from (pages, extra ms) pairs."""
    square = sum(x * x for x, _ in points)
    return sum(x * y for x, y in points) / square if square else 0.0


def extras(rows):
    """Each row with 'extra': return time beyond what the same setup took without any trim."""
    base = {}
    for r in rows:
        if not r["fraction"]:
            base.setdefault((r["app"], r["heat"]), []).append(r["touch_ms"] - r["warm_ms"])
    return [{**r, "extra": r["touch_ms"] - r["warm_ms"] - med(base[r["app"], r["heat"]])}
            for r in rows if (r["app"], r["heat"]) in base]


def file_pages(back):
    """File pages brought back: cache regrowth, because the refault counter misses most of them after a full trim."""
    return max(back["workingset_refault_file"], (back["file"] - back["shmem"]) / 4096, 0)


def report(rows):
    rows = extras(rows)
    clean = [r for r in rows if not r["back"]["disk_swap_kb"] and not r["trim"]["disk_swap_kb"]]
    print(f"{len(rows)} trials, {len(rows) - len(clean)} dropped for disk-swap movement")
    table = []
    for app, heat, fraction in dict.fromkeys((r["app"], r["heat"], r["fraction"]) for r in clean):
        g = [r for r in clean if (r["app"], r["heat"], r["fraction"]) == (app, heat, fraction)]
        m = lambda f: round(med(map(f, g)), 1)
        table.append({"app": app, "heat": heat, "frac": fraction, "n": len(g), "extra_ms": m(lambda r: r["extra"]),
                      "psi_some": m(lambda r: r["back"]["psi_some"]), "pswpin": m(lambda r: r["back"]["pswpin"]),
                      "refault_anon": m(lambda r: r["back"]["workingset_refault_anon"]),
                      "refault_file": m(lambda r: r["back"]["workingset_refault_file"]),
                      "file_pages": m(lambda r: file_pages(r["back"])),
                      "majfault": m(lambda r: r["back"]["pgmajfault"]),
                      "swapped_pages": m(lambda r: r["trim"]["swap"] / 4096),
                      "proactive": m(lambda r: r["trim"]["pgsteal_proactive"]),
                      "trim_psi_app": m(lambda r: r["trim"]["psi_some"]),
                      "trim_psi_own": m(lambda r: r["trim"]["own_psi_some"]), "trim_s": m(lambda r: r["trim_s"])})
    for row in table:
        print(json.dumps(row))
    pswpin = lambda back: back["pswpin"]
    fit = lambda app, pages, part: slope([(pages(r["back"]), r["extra"]) for r in part
                                          if r["app"] == app and r["fraction"]])
    halves = [[r for r in clean if r["rep"] % 2 == h] for h in (0, 1)]
    result = {"k_swap": fit("anon", pswpin, clean), "k_file": fit("file", file_pages, clean),
              "k_swap_halves": [fit("anon", pswpin, h) for h in halves],
              "k_file_halves": [fit("file", file_pages, h) for h in halves], "predicted_over_measured": {}}
    for app in ("mixed", "chromium"):  # not used for fitting, so they test the model
        g = [r for r in clean if r["app"] == app and r["fraction"]]
        predicted = [r["back"]["pswpin"] * result["k_swap"] + file_pages(r["back"]) * result["k_file"]
                     for r in g]
        if g and med(r["extra"] for r in g) > 0:
            result["predicted_over_measured"][app] = med(predicted) / med(r["extra"] for r in g)
    ratios = result["predicted_over_measured"].values()
    result["gate"] = "pass" if len(ratios) == 2 and all(0.5 <= x <= 2 for x in ratios) else "fail"
    print(json.dumps(result, indent=1))
    return table, result


def main():
    assert available_mb() > 1500, "need 1500 MiB available"
    own_group = cgroup_of("self")
    own = ROOT / own_group.lstrip("/")
    cache = Path.home() / ".cache"  # on disk: /tmp is RAM, where file pages would behave like anonymous ones
    cache.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="app-sleep-probe-", dir=cache))
    OUT.write_text("")
    cases = [(shape, heat) for shape in SHAPES for heat in ("cold", "hot")]
    if shutil.which("chromium"):
        cases.append(("chromium", "cold"))
    try:
        for rep in range(REPS):
            for app, heat in cases:
                for fraction in FRACTIONS[rep % 3:] + FRACTIONS[:rep % 3]:  # rotate order to cancel drift
                    unit = f"probe-{os.getpid()}-{app}-{heat}-{rep}-{int(fraction * 100)}"
                    try:
                        if app == "chromium":
                            row = chromium(unit, fraction, own, work)
                        else:
                            row = synthetic(unit, app, heat, fraction, own, work)
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                        print(unit, "FAILED", error, flush=True)
                        continue
                    row = {"app": app, "heat": heat, "rep": rep, **row}
                    with OUT.open("a") as f:
                        f.write(json.dumps(row) + "\n")
                    print(app, heat, rep, fraction, f"touch={row['touch_ms']:.0f}ms warm={row['warm_ms']:.0f}ms "
                          f"pswpin={row['back']['pswpin']} file={file_pages(row['back']):.0f} "
                          f"psi={row['back']['psi_some']:.0f}ms", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    rows = [json.loads(line) for line in OUT.read_text().splitlines()]
    if SMOKE:  # counters must rise with the bytes touched after a full trim
        full = {r["app"]: r["back"] for r in rows if r["fraction"] == 1}
        assert full["anon"]["pswpin"] > 1000, full["anon"]
        assert file_pages(full["file"]) > 1000, full["file"]
        assert len(rows) == len(cases) * len(FRACTIONS), "some trials failed"
    _, result = report(rows)
    if "--calibrate" in sys.argv:
        assert result["k_swap"] > 0 and result["k_file"] > 0, "no usable slope; not saved"
        CALIBRATION.parent.mkdir(parents=True, exist_ok=True)
        temp = CALIBRATION.with_suffix(".tmp")
        temp.write_text(json.dumps({**result, "kernel": os.uname().release, "time": time.strftime("%F %T")}, indent=1))
        os.replace(temp, CALIBRATION)
        print("saved", CALIBRATION)


def selftest():
    assert slope([(100, 1.0), (200, 2.0)]) == 0.01 and slope([]) == 0
    row = lambda fraction, touch: {"app": "a", "heat": "cold", "fraction": fraction, "touch_ms": touch, "warm_ms": 10}
    back = {"workingset_refault_file": 5, "file": 40960, "shmem": 8192}
    assert file_pages(back) == 8 and file_pages({**back, "file": 0}) == 5
    assert [r["extra"] for r in extras([row(0, 15), row(1, 115)])] == [0, 100]
    print("ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--report" in sys.argv:
        report([json.loads(line) for line in OUT.read_text().splitlines()])
    else:
        # Its own scope, so pressure recorded for the process doing the trimming is only ours.
        if "--scoped" not in sys.argv:
            os.execvp("systemd-run", ["systemd-run", "--user", "--scope", "--quiet", "--collect", sys.executable,
                                      "-u", __file__, *sys.argv[1:], "--scoped"])
        main()
