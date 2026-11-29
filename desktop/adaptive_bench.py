#!/usr/bin/env python3
"""A/B benchmark: never trim (N), fixed threshold (A), adaptive (B), on throwaway apps with scripted focus.

usage: adaptive_bench.py [--minutes=15] [--reps=2] [--smoke] | --report | --selftest
The real controller runs with every time scaled to a tenth; it can only see and trim this script's own groups.
Needs the calibration from `probe.py --calibrate`.
If something on the machine moves processes between cgroups (a priority daemon, say), start it outside your session:
    systemd-run --user --wait --pipe --same-dir --setenv=PATH="$PATH" python3 adaptive_bench.py
"""
import json
import os
import random
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import adaptive
import app_sleep
import probe
from app_sleep import ROOT, available_mb

SMOKE = "--smoke" in sys.argv
HERE = Path(__file__).parent
OUT = HERE / ("smoke-adaptive.jsonl" if SMOKE else "adaptive-results.jsonl")
SCALE = 10
INTERVAL, T0 = 3, adaptive.T0 // SCALE
VISIT_S, SAMPLE_S = 10, 5
PREFIX = "abench-app-"
# Away time between visits, as multiples of T0.
PATTERNS = {"frequent": [(1.1, 2.0)], "rare": [(6, 12)], "mixed": [(1.1, 2.0), (6, 12)]}
APPS = {"anon": "frequent", "file": "rare", "mixed": "mixed", "chromium": "frequent"}
ARMS = ("never", "fixed", "adaptive")
med = statistics.median


def schedule(seed, seconds):
    """[(start, app)], identical for every arm of a repetition; visits never overlap."""
    rng = random.Random(seed)
    wanted = []
    for name, pattern in APPS.items():
        t = 0.0
        while True:
            t += rng.uniform(*rng.choice(PATTERNS[pattern])) * T0
            if t >= seconds:
                break
            wanted.append((t, name))
    visits, free = [], 0.0
    for t, name in sorted(wanted):
        start = max(t, free)
        if start + VISIT_S <= seconds:
            visits.append((start, name))
            free = start + VISIT_S + 1
    return visits


# --- controller side ---------------------------------------------------------------------------------------------

def controller(work, arm):
    """Run the real loop with scaled times, seeing only the benchmark's apps."""
    work = Path(work)
    app_sleep.INTERVAL_S, app_sleep.LOG = INTERVAL, work / "trim.log"
    for name in ("T0", "TMAX", "FLOOR", "QUICK_S", "COOLDOWN_S", "SUSPEND_S"):
        setattr(adaptive, name, getattr(adaptive, name) // SCALE)
    adaptive.STATE_DIR, adaptive.CONFIG = work / "state", work / "config.toml"
    adaptive.CONFIG.write_text(f"adaptive = {'true' if arm == 'adaptive' else 'false'}\nmin_idle_s = {adaptive.T0}\n")
    adaptive.DEFAULTS["min_idle_s"] = adaptive.T0
    groups = json.loads((work / "apps.json").read_text())
    assert all(Path(g).name.startswith(PREFIX) for g in groups.values()), "refusing foreign groups"
    focused = lambda: (work / "focus").read_text()
    app_sleep.find_apps = lambda: {n: (n == focused(), {g}) for n, g in groups.items()}
    app_sleep.focused_group = lambda: groups.get(focused())
    app_sleep.addresses = lambda wanted: {"0x" + n for n, g in groups.items() if g in wanted}
    real_trim = app_sleep.trim

    def guarded(group, *args):
        assert group in groups.values(), f"refusing to trim {group}"
        real_trim(group, *args)

    app_sleep.trim = guarded
    app_sleep.run(live=True, once=False, events=app_sleep.FocusEvents(str(work / "events.sock")))


# --- driver side -------------------------------------------------------------------------------------------------

def memory(group, ratio):
    """RAM an app costs: its proportional resident pages plus its swapped pages at their compressed size."""
    total = 0.0
    d = ROOT / group.lstrip("/")
    for pid in (d / "cgroup.procs").read_text().split():
        try:
            rollup = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()[1:])
            total += (int(rollup["Pss"].split()[0]) + int(rollup["SwapPss"].split()[0]) * ratio) / 1024
        except (OSError, KeyError):
            pass
    return total


def zram_ratio():
    orig, compressed = map(int, Path("/sys/block/zram0/mm_stat").read_text().split()[:2])
    return compressed / orig if orig else 1.0


def emit(row):
    with OUT.open("a") as f:
        f.write(json.dumps(row) + "\n")


def arm_run(arm, rep, seconds):
    cache = Path.home() / ".cache"
    work = Path(tempfile.mkdtemp(prefix="app-sleep-bench-", dir=cache))
    apps, control, server, clients = {}, None, None, []
    try:
        for name in APPS:
            unit = f"{PREFIX}{os.getpid()}-{arm}-{rep}-{name}"
            apps[name] = (probe.start_chromium(unit, work) if name == "chromium"
                          else probe.start_synthetic(unit, name, work))
        (work / "focus").write_text("")
        (work / "apps.json").write_text(json.dumps({n: a.group for n, a in apps.items()}))
        (work / "state").mkdir()
        shutil.copy(probe.CALIBRATION, work / "state" / "calibration.json")
        if arm != "never":
            server = socket.socket(socket.AF_UNIX)
            server.bind(str(work / "events.sock"))
            server.listen()
            server.setblocking(False)
            unit = f"abench-control-{os.getpid()}-{arm}-{rep}"
            with (work / "controller.log").open("w") as log:
                proc, group = probe.scope(unit, [sys.executable, "-u", __file__, "--controller", str(work), arm],
                                          stdout=log, stderr=subprocess.STDOUT)
            control = (unit, proc, ROOT / group.lstrip("/"))

        def announce(name):
            (work / "focus").write_text(name)
            while server:
                try:
                    clients.append(server.accept()[0])
                except BlockingIOError:
                    break
            for client in clients:
                client.sendall(f"activewindowv2>>{name}\n".encode())

        visits = schedule(rep, seconds)
        start = time.monotonic()
        left, next_sample, last_left = list(visits), 0.0, {}
        while (now := time.monotonic() - start) < seconds:
            if control and control[1].poll() is not None:
                raise RuntimeError("controller died: " + (work / "controller.log").read_text()[-2000:])
            if now >= next_sample:
                full = probe.psi(Path("/proc/pressure/memory"))["full"]
                emit({"kind": "sample", "arm": arm, "rep": rep, "t": round(now, 1), "ratio": zram_ratio(),
                      "avail": available_mb(), "psi_full_ms": full,
                      "ram": {n: round(memory(a.group, zram_ratio()), 1) for n, a in apps.items()}})
                line = Path("/proc/pressure/memory").read_text().split("full avg10=")[1].split()[0]
                if float(line) > 20:
                    raise RuntimeError("stopping: the machine is stalling on memory")
                next_sample += SAMPLE_S
            if left and now >= left[0][0]:
                _, name = left.pop(0)
                d = ROOT / apps[name].group.lstrip("/")
                before, wall = probe.psi(d / "memory.pressure"), time.time()
                announce(name)
                time.sleep(0.3)  # the controller takes its first snapshot, as it would before an app repaints
                latency = apps[name].touch()
                time.sleep(max(0, VISIT_S - (time.monotonic() - start - now)))
                announce("")
                emit({"kind": "visit", "arm": arm, "rep": rep, "app": name, "wall": wall,
                      "away_s": round(now - last_left.get(name, 0), 1), "latency_ms": round(latency, 1),
                      "psi_some_ms": round(probe.psi(d / "memory.pressure")["some"] - before["some"], 1)})
                last_left[name] = time.monotonic() - start
            time.sleep(0.2)
        if control:
            cpu = int((control[2] / "cpu.stat").read_text().split()[1])
            trims = [json.loads(line) for line in read_lines(work / "trim.log")]
            for row in trims:
                row["wall"] = time.mktime(time.strptime(row["time"], "%Y-%m-%d %H:%M:%S"))
            emit({"kind": "controller", "arm": arm, "rep": rep, "cpu_percent": cpu / seconds / 1e4,
                  "peak_mb": int((control[2] / "memory.peak").read_text()) / 2**20, "trims": trims,
                  "episodes": [json.loads(line) for line in read_lines(work / "state" / "episodes.jsonl")],
                  "errors": [l for l in read_lines(work / "controller.log") if not l.startswith("{")][:20]})
    finally:
        if control:
            probe.stop(control[0], control[1])
        for app in apps.values():
            app.close()
        for s in [*clients, server]:
            if s:
                s.close()
        shutil.rmtree(work, ignore_errors=True)


def read_lines(path):
    return path.read_text().splitlines() if path.exists() else []


def p95(values):
    ordered = sorted(values)
    return ordered[max(0, -(-95 * len(ordered) // 100) - 1)]


def summarise(rows):
    out = {"arms": {}, "criteria": {}}
    pick = lambda kind, arm, rep=None: [r for r in rows if r["kind"] == kind and r["arm"] == arm
                                        and (rep is None or r["rep"] == rep)]
    reps = sorted({r["rep"] for r in rows})
    for arm in ARMS:
        samples, visits, controls = pick("sample", arm), pick("visit", arm), pick("controller", arm)
        if not samples or not visits:
            continue
        per_app = {}
        for name in APPS:
            lat = [v["latency_ms"] for v in visits if v["app"] == name]
            ram = [s["ram"][name] for s in samples]
            if lat:
                per_app[name] = {"returns": len(lat), "p50_ms": med(lat), "p95_ms": p95(lat), "max_ms": max(lat),
                                 "psi_ms": med(v["psi_some_ms"] for v in visits if v["app"] == name),
                                 "avg_ram_mb": round(statistics.mean(ram)), "peak_ram_mb": round(max(ram))}
        entry = {"apps": per_app, "avg_total_ram_mb": round(statistics.mean(sum(s["ram"].values()) for s in samples)),
                 "avg_avail_mb": round(statistics.mean(s["avail"] for s in samples)),
                 "zram_ratio": round(1 / med(s["ratio"] for s in samples), 2),
                 # Area under the total-RAM curve, per repetition.
                 "mib_minutes": [sum(sum(s["ram"].values()) * SAMPLE_S / 60 for s in pick("sample", arm, rep))
                                 for rep in reps]}
        if controls:
            trims = [(c["rep"], t) for c in controls for t in c["trims"] if not t["holdout"]]
            quick = sum(any(v["app"] == t["app"] and 0 <= v["wall"] - t["wall"] <= adaptive.QUICK_S / SCALE + 1
                            for v in pick("visit", arm, rep)) for rep, t in trims)
            episodes = [e for c in controls for e in c["episodes"]]
            paths = {n: [e["T_after"] for e in episodes if e["app"] == n and "T_after" in e] for n in APPS}
            entry.update(trims=len(trims), quick_returns=quick, controller_cpu_percent=round(
                med(c["cpu_percent"] for c in controls), 3), controller_peak_mb=round(
                max(c["peak_mb"] for c in controls), 1), episodes=len(episodes),
                discarded=sum(e["outcome"] != "closed" for e in episodes), thresholds=paths,
                suspensions=sum(bool(e.get("suspended")) for e in episodes),
                errors=[e for c in controls for e in c["errors"]])
        out["arms"][arm] = entry
    arms = out["arms"]
    if set(arms) == set(ARMS):
        never, a, b = (arms[x] for x in ARMS)
        saved = {x: [n - m for n, m in zip(never["mib_minutes"], arms[x]["mib_minutes"])] for x in ARMS[1:]}
        for x in saved:
            arms[x]["saved_mib_minutes"] = [round(v) for v in saved[x]]
        shared = [n for n in APPS if all(n in arms[x]["apps"] for x in ARMS)]
        lat = lambda entry, n: entry["apps"][n]["p95_ms"]
        costly = [n for n in shared if lat(a, n) - lat(never, n) > 200]
        verdict = lambda ok: "pass" if ok else "fail"
        c = out["criteria"]
        c["C1 p95 latency not worse"] = verdict(all(lat(b, n) <= 1.05 * lat(a, n) for n in shared))
        c["C2 costly apps 20% better"] = verdict(all(
            lat(b, n) - lat(never, n) <= 0.8 * (lat(a, n) - lat(never, n)) for n in costly)) if costly else "no costly app"
        c["C3 keeps 80% of savings"] = (verdict(med(saved["adaptive"]) >= 0.8 * med(saved["fixed"]))
                                        if med(saved["fixed"]) > 0 else "fixed saved nothing")
        c["C4 30% fewer quick returns"] = (verdict(b["quick_returns"] <= 0.7 * a["quick_returns"])
                                           if a["quick_returns"] else "no quick returns")
        c["C5 controller overhead"] = verdict(
            b["controller_cpu_percent"] <= min(0.5, 1.2 * a["controller_cpu_percent"]) and b["controller_peak_mb"] < 30)
        c["C6 under memory pressure"] = "not run"
        c["C7 no errors"] = verdict(not a["errors"] and not b["errors"])
        reversals = {}
        for n, path in b["thresholds"].items():
            moves = [y > x for x, y in zip(path, path[1:]) if x != y]
            reversals[n] = sum(x != y for x, y in zip(moves, moves[1:]))
        c["C8 at most 2 reversals"] = verdict(max(reversals.values()) <= 2)
    pairs = []
    for arm in ARMS[1:]:
        for control in pick("controller", arm):
            for e in control["episodes"]:
                if e["outcome"] != "closed" or e.get("holdout") or e.get("raw_ms") is None:
                    continue
                at = time.mktime(time.strptime(e["time"], "%Y-%m-%d %H:%M:%S"))
                for v in pick("visit", arm, control["rep"]):
                    base = arms.get("never", {}).get("apps", {}).get(e["app"])
                    if base and v["app"] == e["app"] and 0 <= at - v["wall"] <= VISIT_S + 3:
                        pairs.append((e["raw_ms"], v["latency_ms"] - base["p50_ms"]))
    if len(pairs) >= 5 and len({p[0] for p in pairs}) > 1:
        rho = statistics.correlation(*zip(*pairs), method="ranked")
        out["criteria"]["C9 estimate tracks latency"] = f"{'pass' if rho >= 0.5 else 'fail'} (rho {rho:.2f}, n {len(pairs)})"
    return out


def report():
    result = summarise([json.loads(line) for line in OUT.read_text().splitlines()])
    OUT.with_name(OUT.stem + "-summary.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))
    return result


def main():
    option = lambda name, default: next((float(a.split("=")[1]) for a in sys.argv if a.startswith(name + "=")), default)
    seconds = option("--minutes", 3 if SMOKE else 15) * 60
    reps = int(option("--reps", 1 if SMOKE else 2))
    assert adaptive.load_calibration(), "run probe.py --calibrate first"
    assert available_mb() > 2500, "need 2500 MiB available"
    OUT.write_text("")
    for rep in range(reps):
        for arm in ARMS[rep % 3:] + ARMS[:rep % 3]:  # rotate order to cancel drift
            print(f"rep {rep} {arm}, {seconds / 60:.0f} min", flush=True)
            arm_run(arm, rep, seconds)
            time.sleep(5 if SMOKE else 60)
    result = report()
    if SMOKE:
        fixed = result["arms"]["fixed"]
        assert fixed["trims"] and fixed["episodes"] > fixed["discarded"] and not fixed["errors"], fixed


def selftest():
    visits = schedule(0, 900)
    assert visits == schedule(0, 900) and len(visits) > 20
    assert all(b[0] - a[0] >= VISIT_S for a, b in zip(visits, visits[1:]))
    assert p95(list(range(1, 101))) == 95 and p95([7]) == 7
    print("ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--controller" in sys.argv:
        controller(*sys.argv[sys.argv.index("--controller") + 1:][:2])
    elif "--report" in sys.argv:
        report()
    else:
        main()
