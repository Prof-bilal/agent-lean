#!/usr/bin/env python3
"""Night 1: memory saved, return speed and launch cost for every installed app, agent and terminal.

usage: run.py [--smoke] [--reps=3] [--only=a,b] [--out=DIR] | run.py --report DIR | run.py --selftest
Stop with Ctrl+C; the same command later continues where it stopped. Needs labwc, wtype, grim.
Apps run on an invisible test display with an empty temporary HOME. app-sleep.service is paused meanwhile.
"""
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import native_bench as nb  # noqa: E402
from app_sleep import ROOT, available_mb, trim  # noqa: E402

import apps  # noqa: E402

ARMS = ("nothing", "trim")
AFTER, SECOND_SETTLE = 15, 30
WORK = Path.home() / ".cache" / "appsleep-suite"  # on disk: /tmp is RAM and would distort memory
BACKUPS = Path.home() / ".local" / "state" / "app-sleep" / "login-backups"
KEEP_ENV = ("PATH", "XDG_RUNTIME_DIR", "XDG_DATA_DIRS", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "SHELL", "TERM")


# ---- login files -------------------------------------------------------------

def write_private(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".suite-new")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "wb") as f:
        f.write(data)
    temporary.replace(path)


def renewal(before, copy, current):
    """The bytes to write to the real login file, or None to leave it alone."""
    if copy == before or current != before:
        return None  # not renewed, or the real file changed meanwhile
    try:
        old, new = json.loads(before), json.loads(copy)
    except ValueError:
        return None
    # A copy that lost entries means signed out or cut off, never a renewal.
    return copy if isinstance(new, dict) and isinstance(old, dict) and set(old) <= set(new) and all(
        new[k] not in (None, "", {}, []) or old[k] == new[k] for k in old) else None


def lend_logins(names, home):
    """Copy each login file into the temporary HOME, after backing up the original."""
    lent = []
    for name in names:
        real = Path.home() / name
        if not real.is_file():
            continue
        data = real.read_bytes()
        backup = BACKUPS / f"{time.strftime('%Y%m%d')}-{name.replace('/', '_')}"
        if not backup.exists():  # the first copy of the day is the pre-run one
            write_private(backup, data)
        write_private(home / name, data)
        write_private(home.with_name(home.name + ".before") / name, data)
        lent.append(name)
    (home.with_name(home.name + ".lent")).write_text(json.dumps(lent))


def return_logins(home):
    """Save renewals back. Safe to repeat; also used for leftovers of a killed run."""
    record, before_dir = home.with_name(home.name + ".lent"), home.with_name(home.name + ".before")
    if record.is_file():
        for name in json.loads(record.read_text()):
            real, copy, before = Path.home() / name, home / name, before_dir / name
            if real.is_file() and copy.is_file() and before.is_file():
                data = renewal(before.read_bytes(), copy.read_bytes(), real.read_bytes())
                if data is not None:
                    write_private(real, data, real.stat().st_mode & 0o777)
                    print(f"  saved renewed login: ~/{name}", flush=True)
                elif copy.read_bytes() != before.read_bytes():
                    print(f"  WARNING: ~/{name} changed in the test copy and was not saved back", flush=True)
        record.unlink()
    shutil.rmtree(before_dir, ignore_errors=True)
    shutil.rmtree(home, ignore_errors=True)


# ---- one app -----------------------------------------------------------------

def changed(a, b, size=4096):
    return sum(a[i:i + size] != b[i:i + size] for i in range(0, max(len(a), len(b)), size))


class App(nb.App):
    """nb.App with a clean environment, a working directory, and launch time."""

    def __init__(self, command, extra, display, unit, settle, cwd):
        self.unit = unit
        clean = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
        self.env = {**clean, "WAYLAND_DISPLAY": display}
        self.blank = self.screen()
        env = {**clean, "WAYLAND_DISPLAY": display, "DISPLAY": "", "GDK_BACKEND": "wayland", "QT_QPA_PLATFORM": "wayland",
               # No bus: otherwise the app hands the window to your already running copy.
               "DBUS_SESSION_BUS_ADDRESS": "disabled:", **extra}
        started = time.monotonic()
        self.proc = subprocess.Popen(
            ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}", "env", "-i",
             *[f"{k}={v}" for k, v in env.items()], *command],
            cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.launch_s = None
            while time.monotonic() - started < settle:
                if self.launch_s is None and self.screen() != self.blank:
                    self.launch_s = round(time.monotonic() - started, 2)
                time.sleep(0.25 if self.launch_s is None else 1)
            group = subprocess.run(["systemctl", "--user", "show", "-p", "ControlGroup", "--value", f"{unit}.scope"],
                                   capture_output=True, text=True).stdout.strip()
            if not group.endswith(f"/{unit}.scope"):  # never measure or trim anything but our own group
                raise RuntimeError("app did not stay running in its own group")
            self.group, self.dir = group, ROOT / group.lstrip("/")
        except BaseException:
            self.stop()
            raise

    def measure(self):
        row = super().measure()
        orig, _, used = map(int, Path("/sys/block/zram0/mm_stat").read_text().split()[:3])
        row["ratio"] = used / orig if orig else 1
        cpu = dict(line.split() for line in (self.dir / "cpu.stat").read_text().splitlines())
        row["cpu_s"] = int(cpu["usage_usec"]) / 1e6
        return row

    def react_ms(self, key, floor):
        """Press a key and time the first screen change bigger than what changes by itself. None: no change."""
        frames = [self.screen()]
        for _ in range(3):
            time.sleep(0.3)
            frames.append(self.screen())
        threshold = max(floor, 2 * max(changed(a, b) for a, b in zip(frames, frames[1:])) + 1)
        *modifiers, name = key.split("+")
        press = ["wtype", *[x for m in modifiers for x in ("-M", m)], "-k", name]
        start = time.monotonic()
        subprocess.run(press, env=self.env, timeout=10)
        while time.monotonic() - start < 5:
            if changed(frames[-1], self.screen()) >= threshold:
                return round((time.monotonic() - start) * 1000)
        return None


def trial(name, spec, display, arm, rep, work, project, smoke, shots):
    unit = f"suite-{os.getpid()}-{name}-{rep}-{arm}"
    home = work / "homes" / unit
    command, env = nb.isolate(work, unit, spec["command"])
    app = None
    try:
        for relative, text in spec["seed"].items():
            (home / relative).parent.mkdir(parents=True, exist_ok=True)
            (home / relative).write_text(text)
        lend_logins(spec["auth"], home)
        settle = min(spec["settle"], 25 if not spec["auth"] else 45) if smoke else spec["settle"]
        app = App(command, env, display, unit, settle, project)
        row = {"app": name, "arm": arm, "rep": rep, "launch_s": app.launch_s, "start": app.measure(),
               "drew": app.screen() != app.blank}
        if smoke or rep == 0:  # to check in the morning what each app was showing
            (shots / f"{name}.png").write_bytes(subprocess.check_output(["grim", "-t", "png", "-"], env=app.env, timeout=20))
        if arm == "trim":
            begun = time.monotonic()
            trim(app.group)
            row["trim_s"] = round(time.monotonic() - begun, 2)
        time.sleep(AFTER)
        row["away"] = app.measure()
        row["react_ms"] = app.react_ms(spec["key"], spec["floor"])
        app.use()
        row["back"] = app.measure()
        if arm == "trim":  # second trim, after what the use brought back has settled
            time.sleep(5 if smoke else SECOND_SETTLE)
            trim(app.group)
            time.sleep(AFTER)
            row["again"] = app.measure()
            row["react_again_ms"] = app.react_ms(spec["key"], spec["floor"])
        return row
    finally:
        if app:
            app.stop()
        time.sleep(3)
        return_logins(home)


# ---- run ---------------------------------------------------------------------

def done_and_failed(rows):
    done = {(r["app"], r["arm"], r["rep"]) for r in rows if "error" not in r}
    failed = {}
    for r in rows:
        if "error" in r:
            key = (r["app"], r["arm"], r["rep"])
            failed[key] = failed.get(key, 0) + 1
    return done | {k for k, n in failed.items() if n >= 2}  # give up after two failures


def read_rows(path):
    rows = []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass  # a line cut off by a power loss
    return rows


def service(action):
    return subprocess.run(["systemctl", "--user", action, "app-sleep.service"], capture_output=True).returncode == 0


def run(options):
    smoke = "--smoke" in options
    out = Path(options.get("--out") or HERE / "results" / (f"smoke-{time.strftime('%Y%m%d-%H%M%S')}" if smoke else "night1"))
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    reps = 1 if smoke else int(options.get("--reps") or 3)
    for stop_signal in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(stop_signal, signal.default_int_handler)
    for leftover in (WORK / "homes").glob("*.lent"):
        return_logins(leftover.with_suffix(""))
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, mode=0o700)
    (WORK / "cfg" / "labwc").mkdir(parents=True)
    chosen, project = apps.targets(WORK)
    if options.get("--only"):
        chosen = {n: v for n, v in chosen.items() if n in options["--only"].split(",")}
    arms_of = lambda rep: ("trim",) if smoke else ARMS[rep % 2:] + ARMS[:rep % 2]  # alternate order
    todo = [(name, arm, rep) for rep in range(reps) for name in chosen for arm in arms_of(rep)]
    todo = [t for t in todo if t not in done_and_failed(read_rows(results))]
    seconds = sum(chosen[n]["settle"] + (35 if a == "nothing" else 90) for n, a, _ in todo)
    print(f"{len(chosen)} apps, {len(todo)} trials left, about {seconds / 3600:.1f} h (estimate). Results: {out}", flush=True)

    sockets = lambda: {p.name for p in Path(os.environ["XDG_RUNTIME_DIR"]).glob("wayland-*") if p.is_socket()}
    before, compositor = sockets(), f"suitecomp-{os.getpid()}"
    was_active = subprocess.run(["systemctl", "--user", "is-active", "--quiet", "app-sleep.service"]).returncode == 0
    awake = subprocess.Popen(["systemd-inhibit", "--what=idle:sleep:handle-lid-switch", "--who=app benchmark",
                              "--why=overnight benchmark", "sleep", "infinity"], start_new_session=True)
    try:
        if was_active:
            assert service("stop"), "could not pause app-sleep.service"
        subprocess.run(["systemd-run", "--user", "--quiet", "--collect", f"--unit={compositor}", "-E",
                        "WLR_BACKENDS=headless", "-E", "WLR_LIBINPUT_NO_DEVICES=1", "-E",
                        f"XDG_CONFIG_HOME={WORK}/cfg", "labwc"], check=True)
        time.sleep(3)
        new = sockets() - before
        assert len(new) == 1, f"expected one new test display, got {new}"
        display = new.pop()
        for index, (name, arm, rep) in enumerate(todo, 1):
            for _ in range(20):
                if available_mb() >= 2000:
                    break
                print("waiting: less than 2000 MiB available", flush=True)
                time.sleep(30)
            else:
                print("stopping: not enough free memory. Close apps and run the same command again.")
                break
            try:
                row = trial(name, chosen[name], display, arm, rep, WORK, project, smoke, out)
                note = (f"start {row['start']['ram']:.0f} away {row['away']['ram']:.0f} back {row['back']['ram']:.0f} MiB, "
                        f"react {row['react_ms']} ms{'' if row['drew'] else ' BLANK'}")
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                row = {"app": name, "arm": arm, "rep": rep, "error": str(error)}
                note = f"FAILED {error}"
            with results.open("a") as f:
                f.write(json.dumps(row) + "\n")
            print(f"[{index}/{len(todo)}] {time.strftime('%H:%M')} {name} {arm} {rep}: {note}", flush=True)
    except KeyboardInterrupt:
        print("\nstopped; run the same command to continue")
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # finish cleaning up
        subprocess.run(["systemctl", "--user", "stop", compositor], capture_output=True)
        if was_active and not service("start"):
            print("WARNING: could not restart app-sleep.service: systemctl --user start app-sleep.service")
        awake.terminate()
        shutil.rmtree(WORK, ignore_errors=True)
        report(out)


# ---- report ------------------------------------------------------------------

def ram(m, ratio=None):
    """PSS plus all swapped memory (including swapped shared memory PSS misses) at its compressed size."""
    return m["pss"] + max(m["swap"], m["swap_pss"]) * (m["ratio"] if ratio is None else ratio)


def summarise(rows):
    good = [r for r in rows if "error" not in r and r["drew"]]
    table = {}
    for name in dict.fromkeys(r["app"] for r in good):
        by = {arm: {r["rep"]: r for r in good if r["app"] == name and r["arm"] == arm} for arm in ARMS}
        trimmed, idle = by["trim"], by["nothing"]
        if not trimmed:
            continue
        med = lambda values: round(statistics.median(values), 1) if (values := [v for v in values if v is not None]) else None
        pairs = [(idle[k], trimmed[k]) for k in idle.keys() & trimmed.keys()]
        saved = lambda phase, ratio=None: [100 * (1 - ram(t[phase], ratio) / ram(i["back" if phase == "again" else phase], ratio))
                                           for i, t in pairs]
        table[name] = {
            "runs": len(pairs), "start_mb": med(ram(r["start"]) for r in trimmed.values()),
            "saved_after_pct": med(saved("away")), "saved_after_use_pct": med(saved("back")),
            "saved_after_use_range": [round(min(v)), round(max(v))] if (v := saved("back")) else None,
            "saved_second_trim_pct": med(saved("again")), "saved_after_use_pct_at_ratio_0.5": med(saved("back", 0.5)),
            "own_start_to_after_use_pct": med(100 * (1 - ram(r["back"]) / ram(r["start"])) for r in trimmed.values()),
            "react_ms_nothing": med(r["react_ms"] for r in idle.values()),
            "react_ms_trim": med(r["react_ms"] for r in trimmed.values()),
            "react_ms_trim_worst": max((r["react_ms"] for r in trimmed.values() if r["react_ms"] is not None), default=None),
            "launch_s": med(r["launch_s"] for r in [*idle.values(), *trimmed.values()]),
            "launch_cpu_s": med(r["start"]["cpu_s"] for r in [*idle.values(), *trimmed.values()]),
        }
    return table


def report(out):
    rows = read_rows(out / "results.jsonl")
    table = summarise(rows)
    (out / "summary.json").write_text(json.dumps(table, indent=1))
    columns = ["runs", "start_mb", "saved_after_pct", "saved_after_use_pct", "saved_second_trim_pct",
               "saved_after_use_pct_at_ratio_0.5", "own_start_to_after_use_pct", "react_ms_nothing", "react_ms_trim",
               "react_ms_trim_worst", "launch_s", "launch_cpu_s"]
    lines = ["# Night 1", "", "Memory is PSS plus swapped memory at the zram ratio, in MiB. `saved_*` compares the trimmed",
             "copy with the untrimmed copy of the same run, so it is empty in a smoke pass.", "",
             "| app | " + " | ".join(columns) + " |", "|---" * (len(columns) + 1) + "|"]
    lines += ["| " + " | ".join([n, *["" if e[c] is None else str(e[c]) for c in columns]]) + " |" for n, e in table.items()]
    bad = sorted({(r["app"], r.get("error", "window stayed blank")) for r in rows if "error" in r or not r.get("drew")})
    lines += ["", "## Failed or blank", *[f"- {a}: {why}" for a, why in bad], "", "## Services (never trimmed), MiB now"]
    for unit in ("mongodb", "postgresql", "docker", "containerd"):
        value = subprocess.run(["systemctl", "show", "-p", "MemoryCurrent", "--value", unit],
                               capture_output=True, text=True).stdout.strip()
        if value.isdigit():
            lines.append(f"- {unit}: {int(value) / 2**20:.0f}")
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print(f"report: {out / 'report.md'}")


def selftest():
    old = b'{"tokens": {"a": 1}, "id": "x"}'
    new = b'{"tokens": {"a": 2}, "id": "x"}'
    assert renewal(old, new, old) == new
    assert renewal(old, old, old) is None
    assert renewal(old, new, b'{"changed": 1}') is None
    for bad in (b"", b"{}", b'{"tokens": {}, "id": "x"}', b'{"id": "x"}', b"[1]"):
        assert renewal(old, bad, old) is None, bad
    assert ram({"pss": 100, "swap": 50, "swap_pss": 20, "ratio": 0.5}) == 125
    assert changed(b"a" * 9000, b"a" * 9000) == 0 and changed(b"a" * 9000, b"b" + b"a" * 8999) == 1
    key = {"app": "x", "arm": "trim", "rep": 0}
    assert done_and_failed([{**key, "error": "e"}]) == set()
    assert done_and_failed([{**key, "error": "e"}] * 2) == {("x", "trim", 0)}
    point = lambda mb: {"pss": mb, "swap": 0, "swap_pss": 0, "ratio": 1, "cpu_s": 1}
    row = lambda arm, mb: {"app": "x", "arm": arm, "rep": 0, "drew": True, "react_ms": 10, "launch_s": 1,
                           "start": point(100), "away": point(mb), "back": point(mb), "again": point(mb)}
    assert summarise([row("nothing", 100), row("trim", 40)])["x"]["saved_after_use_pct"] == 60
    print("ok")


if __name__ == "__main__":
    arguments = dict(a.split("=", 1) if "=" in a else (a, True) for a in sys.argv[1:])
    if "--selftest" in arguments:
        selftest()
    elif "--report" in arguments:
        report(Path(sys.argv[sys.argv.index("--report") + 1]))
    else:
        run(arguments)
