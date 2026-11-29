#!/usr/bin/env python3
"""Memory benchmark of real native apps on an invisible test display. Touches only apps it starts.

usage: native_bench.py [--heavy] [--smoke]      needs labwc, wtype, grim, systemd-run

--heavy runs browsers, Electron apps and terminal agents instead, each with an empty temporary HOME.
"""
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from app_sleep import ROOT, available_mb, trim

SMOKE, HEAVY = "--smoke" in sys.argv, "--heavy" in sys.argv
OUT = Path(__file__).with_name(f"{'heavy' if HEAVY else 'native'}-{'smoke' if SMOKE else 'results'}.jsonl")
SETTLE, AFTER = 60 if HEAVY else 12, 15  # heavy apps keep shrinking for a while after launch
TRIM_REPS, VARIANT_REPS = (1, 1) if SMOKE else (3, 0) if HEAVY else (4, 3)

GTK = {"cairo renderer": {"GSK_RENDERER": "cairo"}, "gl renderer": {"GSK_RENDERER": "gl"}}
QT = {"software renderer": {"QT_QUICK_BACKEND": "software"}}
ARENA = {"2 malloc arenas": {"MALLOC_ARENA_MAX": "2"}}


def apps(work):
    text = work / "long.txt"
    text.write_text("".join(f"Line {i}: memory test text for the editor and viewer.\n" for i in range(20000)))
    found = {
        "nautilus": (["nautilus", "--new-window", "/usr/share/icons/Adwaita/symbolic/actions"], {**GTK, **ARENA}),
        "omacalc": (["omacalc"], {**QT, **ARENA}),
        "omawrite": (["omawrite", str(text)], {**QT, **ARENA}),
        "libreoffice": (["libreoffice", f"-env:UserInstallation=file://{work}/lo", "--norestore", "--nologo",
                         "--writer", str(text)], ARENA),
    }
    pdf = next(Path("/usr/share").glob("**/*.pdf"), None)
    if pdf:
        found["papers"] = (["papers", str(pdf)], {**GTK, **ARENA})
    return {n: v for n, v in found.items() if shutil.which(v[0][0])}


def heavy_apps(work):
    pages = work / "pages"
    pages.mkdir()
    urls = []
    for i in range(8):  # ordinary heavy pages: a long document plus live script data
        (pages / f"{i}.html").write_text(
            "<!doctype html><title>t</title><body><script>window.keep=Array.from({length:120000},(_,i)=>"
            "({i,t:'item '+i+' '+Math.random()}));for(let i=0;i<4000;i++){const p=document.createElement('p');"
            "p.textContent=keep[i].t.repeat(4);document.body.append(p)}</script>")
        urls.append(f"file://{pages}/{i}.html")
    project = work / "project"
    project.mkdir()
    for i in range(200):
        (project / f"module{i}.py").write_text("".join(f"def f{i}_{j}(x):\n    return x + {j}\n\n" for j in range(150)))
    which = lambda tool: subprocess.run(["mise", "which", tool], capture_output=True, text=True).stdout.strip() or shutil.which(tool)
    term = ["foot", "-o", "scrollback.lines=100000", "-e"]
    electron = ["--ozone-platform=wayland", "--password-store=basic"]
    editor = lambda binary: [binary, *electron, "--user-data-dir={home}/data", "--extensions-dir={home}/ext", str(project)]
    found = {
        "chromium": ["chromium", *electron, "--user-data-dir={home}/data", "--no-first-run", *urls],
        "firefox": ["firefox", "--no-remote", "--profile", "{home}", *urls],
        "claude-desktop": ["claude-desktop", *electron, "--user-data-dir={home}/data"],
        "antigravity": editor("/opt/Antigravity/antigravity"),
        "vscode": editor("code"),
        "t3code": ["t3code", *electron, "--user-data-dir={home}/data"],
        "terminal": [*term, "bash", "-c", "seq 400000; exec sleep 600"],
        "claude-code": [*term, which("claude")],
        "codex": [*term, which("codex"), "--no-daemon"],
    }
    return {n: (c, {}) for n, c in found.items() if all(c) and shutil.which(c[0])}


def isolate(work, label, command):
    """An empty HOME per run: no sign-ins, settings or running copy of yours are ever seen."""
    home = work / "homes" / label
    home.mkdir(parents=True)
    env = {"HOME": str(home), "XDG_CONFIG_HOME": f"{home}/.config", "XDG_CACHE_HOME": f"{home}/.cache",
           "XDG_DATA_HOME": f"{home}/.local/share", "XDG_STATE_HOME": f"{home}/.local/state",
           "CODEX_HOME": f"{home}/.codex", "CLAUDE_CONFIG_DIR": f"{home}/.claude", "MOZ_ENABLE_WAYLAND": "1"}
    for directory in (env["CODEX_HOME"], env["CLAUDE_CONFIG_DIR"]):
        Path(directory).mkdir()
    return [c.replace("{home}", str(home)) for c in command], env


class App:
    def __init__(self, command, extra, display, unit):
        self.unit, self.env = unit, {**os.environ, "WAYLAND_DISPLAY": display}
        self.blank = self.screen()
        env = {"WAYLAND_DISPLAY": display, "DISPLAY": "", "GDK_BACKEND": "wayland", "QT_QPA_PLATFORM": "wayland",
               # No bus: otherwise the app hands the window to your already running copy.
               "DBUS_SESSION_BUS_ADDRESS": "disabled:", **extra}
        self.proc = subprocess.Popen(
            ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}", "env",
             *[f"{k}={v}" for k, v in env.items()], *command], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(SETTLE)
        group = subprocess.check_output(["systemctl", "--user", "show", "-p", "ControlGroup", "--value",
                                         f"{unit}.scope"], text=True).strip()
        if not group.endswith(f"/{unit}.scope"):  # never measure or trim anything but our own group
            self.stop()
            raise RuntimeError("app did not stay running in its own group")
        self.group, self.dir = group, ROOT / group.lstrip("/")

    def stop(self):
        # SIGKILL: these are throwaway copies, and some apps ignore a polite stop for a long time.
        subprocess.run(["systemctl", "--user", "kill", "--signal=SIGKILL", f"{self.unit}.scope"], capture_output=True)
        subprocess.run(["systemctl", "--user", "stop", f"{self.unit}.scope"], capture_output=True)
        self.proc.wait(30)

    def screen(self):
        return subprocess.run(["grim", "-t", "ppm", "-"], env=self.env, capture_output=True, timeout=20).stdout

    def use(self):
        """Come back to the app: scroll, move the cursor and type for about 10 seconds."""
        for key in ["Page_Down", "Page_Down", "Down", "Right", "Page_Up", "End", "Home", "Page_Down"]:
            subprocess.run(["wtype", "-k", key], env=self.env, timeout=10)
            time.sleep(1.2)

    def measure(self):
        stat = dict(line.split() for line in (self.dir / "memory.stat").read_text().splitlines())
        orig, _, used = map(int, Path("/sys/block/zram0/mm_stat").read_text().split()[:3])
        current = int((self.dir / "memory.current").read_text()) / 2**20
        swap = int((self.dir / "memory.swap.current").read_text()) / 2**20
        stall = (self.dir / "memory.pressure").read_text().split("total=")[1].split()[0]
        ratio = used / orig if orig else 1
        pss = swapped = unreadable = 0
        for pid in (self.dir / "cgroup.procs").read_text().split():
            try:
                rollup = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()[1:])
                pss += int(rollup["Pss"].split()[0]) / 1024
                swapped += int(rollup["SwapPss"].split()[0]) / 1024
            except PermissionError:
                unreadable += 1
            except (OSError, KeyError):
                pass
        # RAM the app costs: its share of resident pages plus what its swapped pages take once compressed.
        # (Group totals depend on which group first read a shared file, so they don't compare across runs.)
        return {"group": current, "swap": swap, "ram": pss + swapped * ratio, "pss": pss, "swap_pss": swapped,
                "group_ram": current + swap * ratio, "unreadable": unreadable,
                "processes": len((self.dir / "cgroup.procs").read_text().split()), "avail": available_mb(), "stall_ms": int(stall) / 1000,
                "refaults": int(stat["workingset_refault_anon"]) + int(stat["workingset_refault_file"])}


def trial(name, command, display, arm, rep, extra, work):
    unit = f"nat-{os.getpid()}-{name}-{rep}-{abs(hash(arm)) % 10000}"
    if HEAVY:
        command, isolated = isolate(work, unit, command)
        extra = {**isolated, **extra}
    app = App(command, extra, display, unit)
    try:
        row = {"app": name, "arm": arm, "rep": rep, "start": app.measure()}
        row["drew"] = app.screen() != app.blank  # an unchanged screen means no window to measure
        if HEAVY and rep == 0 and arm == "idle":
            (OUT.parent / f"shot-{name}.log").write_bytes(
                subprocess.check_output(["grim", "-t", "png", "-"], env=app.env, timeout=20))
        if arm in ("idle", "trim"):
            if arm == "trim":
                t = time.monotonic()
                trim(app.group)
                row["trim_s"] = time.monotonic() - t
            time.sleep(AFTER)
            row["away"] = app.measure()
            app.use()
            row["back"] = app.measure()
        with OUT.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(name, arm, rep, {k: round(row[k]["ram"]) for k in ("start", "away", "back") if k in row},
              "drew" if row["drew"] else "BLANK", flush=True)
    finally:
        app.stop()
        time.sleep(3)
        if HEAVY:  # /tmp is RAM: leftover profiles would skew later runs
            shutil.rmtree(work / "homes" / unit, ignore_errors=True)


def summarise():
    rows = [json.loads(line) for line in OUT.read_text().splitlines()]
    med = statistics.median
    table = []
    for name in dict.fromkeys(r["app"] for r in rows):
        for arm in dict.fromkeys(r["arm"] for r in rows if r["app"] == name):
            g = [r for r in rows if r["app"] == name and r["arm"] == arm]
            entry = {"app": name, "arm": arm, "runs": len(g), "drew": sum(r["drew"] for r in g),
                     "start_MB": med(r["start"]["ram"] for r in g), "start_pss_MB": med(r["start"]["pss"] for r in g)}
            if "away" in g[0]:
                for phase in ("away", "back"):
                    entry[f"{phase}_MB"] = med(r[phase]["ram"] for r in g)
                    entry[f"{phase}_avail_gain_MB"] = med(r[phase]["avail"] - r["start"]["avail"] for r in g)
                entry["return_stall_ms"] = med(r["back"]["stall_ms"] - r["away"]["stall_ms"] for r in g)
                entry["return_refaults"] = med(r["back"]["refaults"] - r["away"]["refaults"] for r in g)
            table.append({k: round(v, 1) if isinstance(v, float) else v for k, v in entry.items()})
    OUT.with_name(OUT.stem + "-summary.json").write_text(json.dumps(table, indent=1))
    for row in table:
        print(row)


def main():
    work = Path(tempfile.mkdtemp(prefix="natbench-"))
    config = work / "cfg" / "labwc"
    config.mkdir(parents=True)
    sockets = lambda: {p.name for p in Path(os.environ["XDG_RUNTIME_DIR"]).glob("wayland-*") if p.is_socket()}
    before, compositor = sockets(), f"natcomp-{os.getpid()}"
    subprocess.run(["systemd-run", "--user", "--quiet", "--collect", f"--unit={compositor}", "-E", "WLR_BACKENDS=headless",
                    "-E", "WLR_LIBINPUT_NO_DEVICES=1", "-E", f"XDG_CONFIG_HOME={work}/cfg", "labwc"], check=True)
    try:
        time.sleep(3)
        new = sockets() - before
        assert len(new) == 1, f"expected one new test display, got {new}"
        display = new.pop()
        OUT.write_text("")
        chosen = heavy_apps(work) if HEAVY else apps(work)
        only = next((a.split("=", 1)[1].split(",") for a in sys.argv if a.startswith("--only=")), None)
        if only:
            chosen = {n: v for n, v in chosen.items() if n in only}
        for name, (command, _) in chosen.items():  # warm the file cache so the first measured run isn't different
            try:
                extra = {}
                if HEAVY:
                    command, extra = isolate(work, f"warm-{name}", command)
                App(command, extra, display, f"nat-{os.getpid()}-warm-{name}").stop()
                shutil.rmtree(work / "homes" / f"warm-{name}", ignore_errors=True)
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                print(name, "warm-up FAILED", error, flush=True)
        for rep in range(TRIM_REPS):
            for name, (command, _) in chosen.items():
                for arm in (("idle", "trim") if rep % 2 == 0 else ("trim", "idle")):
                    try:
                        trial(name, command, display, arm, rep, {}, work)
                    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                        print(name, arm, rep, "FAILED", error, flush=True)
        for rep in range(VARIANT_REPS):
            for name, (command, variants) in chosen.items():
                order = [("default", {}), *variants.items()]
                for arm, extra in order[rep % len(order):] + order[:rep % len(order)]:
                    try:
                        trial(name, command, display, arm, rep, extra, work)
                    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                        print(name, arm, rep, "FAILED", error, flush=True)
        summarise()
    finally:
        subprocess.run(["systemctl", "--user", "stop", compositor], capture_output=True)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
