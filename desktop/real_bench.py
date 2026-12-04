#!/usr/bin/env python3
"""Benchmark real apps and AI agents on an invisible test display: untrimmed, trimmed, and trimmed harder.

usage: real_bench.py [--reps=2] [--only=a,b] [--smoke] | --report
Real websites (Chromium, Firefox) need internet. Every app gets an empty temporary HOME: no sign-ins.
Needs labwc, wtype, grim, systemd-run; apps must be on PATH. Touches only apps it starts.
"""
import json
import os
import shutil
import statistics as s
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import native_bench as nb
from app_sleep import ROOT, available_mb, trim

nb.SETTLE, nb.AFTER = 90, 15  # real pages keep loading for a while after launch
SMOKE = "--smoke" in sys.argv
OUT = Path(__file__).with_name("real-smoke.jsonl" if SMOKE else "all-apps-results.jsonl")
# idle: nothing. trim: what app-sleep does today (one write). deep: experimental, repeated while it still helps.
ARMS = ("idle", "trim", "deep")
AGENTS = {"claude-code": ["claude"], "codex": ["codex", "--no-daemon"], "opencode": ["opencode"],
          "copilot-cli": ["copilot"], "crush": ["crush"], "cline": ["cline"]}
SITES = ["https://www.youtube.com", "https://github.com/Prof-bilal/omarchy-app-sleep",
         "https://news.ycombinator.com", "https://en.wikipedia.org/wiki/Linux",
         "https://github.com/omacom/omarchy", "https://www.bbc.com"]
ELECTRON = ["--ozone-platform=wayland", "--password-store=basic"]


def apps(work):
    """{name: command}. Documents are created inside work so nothing of the user's is opened."""
    doc = work / "notes.txt"
    doc.write_text("".join(f"Line {i}: test text for the editor.\n" for i in range(20000)))
    project = work / "project"
    project.mkdir()
    for i in range(200):
        (project / f"module{i}.py").write_text("".join(f"def f{i}_{j}(x):\n    return x + {j}\n\n" for j in range(150)))
    pdf = next(Path("/usr/share").glob("**/*.pdf"), None)
    found = {
        "chromium": ["chromium", *ELECTRON, "--user-data-dir={home}/data", "--no-first-run", *SITES],
        "firefox": ["firefox", "--no-remote", "--profile", "{home}", *SITES],
        "vscode": ["code", *ELECTRON, "--user-data-dir={home}/data", "--extensions-dir={home}/ext", str(project)],
        "antigravity": ["/opt/Antigravity/antigravity", *ELECTRON, "--user-data-dir={home}/data",
                        "--extensions-dir={home}/ext", str(project)],
        "claude-desktop": ["claude-desktop", *ELECTRON, "--user-data-dir={home}/data"],
        "t3code": ["t3code", *ELECTRON, "--user-data-dir={home}/data"],
        "libreoffice": ["libreoffice", "-env:UserInstallation=file://{home}/lo", "--norestore", "--nologo",
                        "--writer", str(doc)],
        "nautilus": ["nautilus", "--new-window", "/usr/share/icons/Adwaita"],
        "omawrite": ["omawrite", str(doc)],
        "papers": ["papers", str(pdf)] if pdf else None,
    }
    for name, (tool, *flags) in AGENTS.items():  # in a terminal, signed out
        # Real path, because version-manager shims do not work with an empty HOME.
        real = subprocess.run(["mise", "which", tool], capture_output=True, text=True).stdout.strip() or shutil.which(tool)
        found[name] = ["foot", "-e", real, *flags] if real and "/mise/shims/" not in real else None
    return {n: c for n, c in found.items() if c and shutil.which(c[0])}


def deep_trim(group, passes=4):
    """Reclaim again while a pass still frees at least 2%, preferring anonymous memory."""
    d = ROOT / group.lstrip("/")
    for _ in range(passes):
        before = int((d / "memory.current").read_text())
        with open(d / "memory.reclaim", "wb", buffering=0) as f:
            f.write(f"{before} swappiness=200".encode())
        if before - int((d / "memory.current").read_text()) < 0.02 * before:
            return


def emit(row):
    with OUT.open("a") as f:
        f.write(json.dumps(row) + "\n")


def trial(name, command, display, arm, rep, work):
    unit = f"real-{os.getpid()}-{name}-{rep}-{arm}"
    command, env = nb.isolate(work, unit, command)
    nb.SETTLE = 20 if SMOKE else 45 if name in AGENTS else 90
    app = nb.App(command, env, display, unit)
    try:
        row = {"app": name, "arm": arm, "rep": rep, "start": app.measure()}
        started = time.monotonic()
        if arm == "trim":
            trim(app.group)
        elif arm == "deep":
            deep_trim(app.group)
        row["trim_s"] = round(time.monotonic() - started, 2)
        time.sleep(nb.AFTER)
        row["away"] = app.measure()
        app.use()
        row["back"] = app.measure()
        emit(row)
        print(name, arm, rep, round(row["start"]["ram"]), round(row["away"]["ram"]), round(row["back"]["ram"]),
              "stall", round(row["back"]["stall_ms"] - row["away"]["stall_ms"]), flush=True)
    finally:
        app.stop()
        time.sleep(3)
        shutil.rmtree(work / "homes" / unit, ignore_errors=True)


def run():
    work = Path(tempfile.mkdtemp(prefix="realbench-"))
    config = work / "cfg" / "labwc"
    config.mkdir(parents=True)
    sockets = lambda: {p.name for p in Path(os.environ["XDG_RUNTIME_DIR"]).glob("wayland-*") if p.is_socket()}
    before, compositor = sockets(), f"realcomp-{os.getpid()}"
    subprocess.run(["systemd-run", "--user", "--quiet", "--collect", f"--unit={compositor}", "-E", "WLR_BACKENDS=headless",
                    "-E", "WLR_LIBINPUT_NO_DEVICES=1", "-E", f"XDG_CONFIG_HOME={work}/cfg", "labwc"], check=True)
    try:
        time.sleep(3)
        new = sockets() - before
        assert len(new) == 1, f"expected one new test display, got {new}"
        display = new.pop()
        only = next((a.split("=", 1)[1].split(",") for a in sys.argv if a.startswith("--only=")), None)
        chosen = apps(work)
        if only:
            chosen = {n: c for n, c in chosen.items() if n in only}
        reps = 1 if SMOKE else int(next((a.split("=")[1] for a in sys.argv if a.startswith("--reps=")), 2))
        assert available_mb() > 2000, "need 2000 MiB available"
        OUT.write_text("")
        for rep in range(reps):
            for name, command in chosen.items():
                arms = ARMS[rep % 3:] + ARMS[:rep % 3]  # rotate order
                for arm in arms:
                    try:
                        trial(name, command, display, arm, rep, work)
                    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                        print(name, arm, rep, "FAILED", error, flush=True)
        report()
    finally:
        subprocess.run(["systemctl", "--user", "stop", compositor], capture_output=True)
        shutil.rmtree(work, ignore_errors=True)


def report():
    rows = [json.loads(line) for line in OUT.read_text().splitlines()]
    result = {}
    for name in dict.fromkeys(r["app"] for r in rows):
        arms = {arm: [r for r in rows if r["app"] == name and r["arm"] == arm] for arm in ARMS}
        if not arms["idle"] or not arms["trim"]:
            continue
        med = lambda arm, f: round(s.median(f(r) for r in arms[arm]))
        entry = {"untrimmed_mb": med("idle", lambda r: r["start"]["ram"])}
        for arm in ARMS:
            if not arms[arm]:
                continue
            entry[arm] = {"after_mb": med(arm, lambda r: r["away"]["ram"]), "back_mb": med(arm, lambda r: r["back"]["ram"]),
                          "return_stall_ms": med(arm, lambda r: r["back"]["stall_ms"] - r["away"]["stall_ms"]),
                          "refaults": med(arm, lambda r: r["back"]["refaults"] - r["away"]["refaults"]),
                          "trim_s": round(s.median(r.get("trim_s", 0) for r in arms[arm]), 1), "runs": len(arms[arm])}
        result[name] = entry
    totals = {}
    for arm in ARMS[1:]:
        have = [e for e in result.values() if arm in e]
        base = sum(e["untrimmed_mb"] for e in have)
        if base:
            totals[arm] = {"apps": len(have), "untrimmed_mb": base,
                           **{f"saved_{k}_pct": round(100 * (1 - sum(e[arm][f"{k}_mb"] for e in have) / base), 1)
                              for k in ("after", "back")}}
    out = {"apps": result, "totals": totals}
    OUT.with_name(OUT.stem + "-summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    if "--report" in sys.argv:
        report()
    else:
        run()
