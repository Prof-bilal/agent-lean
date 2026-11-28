#!/usr/bin/env python3
"""Trim memory of unused, quiet apps without stopping them. Dry run unless --live.

usage: app_sleep.py [--live | --once | --selftest]
"""
import json
import os
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

INTERVAL_S = 30
HISTORY = 10  # samples kept per app, so peaks cover the last 5 minutes
MAX_FAILURES = 10  # then exit, so systemd restarts us with the current Hyprland session
ROOT = Path("/sys/fs/cgroup")
LOG = Path(__file__).with_name("trim.log")


def should_trim(app):
    """True if this unused app is quiet enough to trim.

    app keys:
      idle_s     seconds since any of its windows had focus (0 = in use now)
      samples    how many measurements the two peaks cover (max HISTORY)
      cpu_peak   highest CPU use in those samples, percent of one core
      io_peak    highest disk read+write in those samples, KiB/s
      audio      True if it is playing or recording sound right now
      memory_mb  size of its app group, MiB
    """
    # shortcut: fixed limits, and an agent waiting on a network reply looks idle; tune from trim.log.
    return (
        not app["audio"]
        and app["idle_s"] >= 300
        and app["samples"] >= HISTORY
        and app["cpu_peak"] < 5
        and app["io_peak"] < 512
        and app["memory_mb"] >= 200
    )


def hypr(what):
    return json.loads(subprocess.check_output(["hyprctl", what, "-j"], timeout=5))


def is_app_scope(group):
    # Only app scopes: never the compositor, audio or other session services.
    return bool(group) and "/app.slice/" in group and group.endswith(".scope")


def window_apps(clients, focused, cgroup_of, exe_of):
    """{executable: (has focus?, {cgroups})} for every app that owns a window."""
    apps = {}
    for c in clients:
        group = cgroup_of(c["pid"])
        exe = exe_of(c["pid"])
        if not is_app_scope(group) or not exe:
            continue
        used, groups = apps.get(exe, (False, set()))
        apps[exe] = (used or c["address"] == focused, groups | {group})
    # Trimming works per group, so an app sharing one with the focused app counts as in use.
    hot = {g for used, groups in apps.values() if used for g in groups}
    return {exe: (used or bool(groups & hot), groups) for exe, (used, groups) in apps.items()}


def add_windowless(apps, leaders):
    """Some apps split off a second scope with no window; attach it if the app started it."""
    windowed = {g for _, groups in apps.values() for g in groups}
    for group, exe in leaders.items():
        if group not in windowed and exe in apps:
            apps[exe][1].add(group)
    return apps


def exe_of(pid):
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return None


def group_leader(group):
    """Executable of the oldest process in a group; None if unknown or a headless browser."""
    try:
        pids = sorted((ROOT / group.lstrip("/") / "cgroup.procs").read_text().split(), key=int)
        for pid in pids:
            exe = exe_of(pid)
            # Crash reporters ship beside Chromium and Electron apps and can start first.
            if exe and "crashpad" not in exe:
                return None if b"--headless" in Path(f"/proc/{pid}/cmdline").read_bytes() else exe
    except OSError:
        pass


def find_apps():
    # shortcut: focus is checked once per round, so a visit shorter than INTERVAL_S can be missed.
    apps = window_apps(hypr("clients"), hypr("activewindow").get("address"), cgroup_of, exe_of)
    root = ROOT / f"user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service"
    groups = ["/" + str(d.relative_to(ROOT)) for d in (root / "app.slice").rglob("*.scope")]
    return add_windowless(apps, {g: group_leader(g) for g in groups})


def cgroup_of(pid):
    try:
        return Path(f"/proc/{pid}/cgroup").read_text().strip().split("::", 1)[1]
    except (OSError, IndexError):
        return None


def audio_groups():
    """Cgroups with an unpaused sound stream. Raises if sound state is unknown."""
    groups = set()
    for kind in ("sink-inputs", "source-outputs"):
        out = subprocess.check_output(["pactl", "-f", "json", "list", kind], timeout=5)
        for stream in json.loads(out):
            pid = stream.get("properties", {}).get("application.process.id")
            if not stream.get("corked") and pid:
                groups.add(cgroup_of(pid))
    return groups


def counters(group):
    """(CPU microseconds, disk bytes) used so far by an app group."""
    d = ROOT / group.lstrip("/")
    cpu = int((d / "cpu.stat").read_text().split()[1])
    disk = 0
    for pid in (d / "cgroup.procs").read_text().split():
        try:
            io = dict(line.split(": ") for line in Path(f"/proc/{pid}/io").read_text().splitlines())
            disk += int(io["read_bytes"]) + int(io["write_bytes"])
        except OSError:
            pass  # exited, or a protected process we may not read
    return cpu, disk


def memory_mb(group):
    return int((ROOT / group.lstrip("/") / "memory.current").read_text()) // 2**20


def available_mb():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024


def trim(group):
    d = ROOT / group.lstrip("/")
    # Unbuffered: one write only. A partial reclaim (EAGAIN, normal) then returns None instead of retrying.
    with open(d / "memory.reclaim", "wb", buffering=0) as f:
        f.write((d / "memory.current").read_bytes().strip())


def sample(state, now):
    """Measure every windowed app once; returns {executable: (cgroups, facts for should_trim)}."""
    apps = find_apps()
    sound = audio_groups()
    for gone in set(state) - set(apps):
        del state[gone]
    facts = {}
    for exe, (used, groups) in apps.items():
        try:
            cpu, disk = map(sum, zip(*map(counters, groups)))
            size = sum(map(memory_mb, groups))
        except OSError:
            continue  # part of the app closed while we looked
        s = state.setdefault(exe, {"seen": now, "last": None, "groups": groups,
                                   "rates": deque(maxlen=HISTORY), "trimmed": False})
        if used:
            s["seen"], s["trimmed"] = now, False
        if s["groups"] != groups:  # totals are not comparable across a change, so measure afresh
            s["groups"], s["last"] = groups, None
            s["rates"].clear()
        if s["last"]:
            then, old_cpu, old_disk = s["last"]
            dt = now - then
            s["rates"].append((max(0, cpu - old_cpu) / dt / 1e4, max(0, disk - old_disk) / dt / 1024,
                               bool(groups & sound)))
        s["last"] = (now, cpu, disk)
        facts[exe] = (groups, {
            "idle_s": round(now - s["seen"]),
            "samples": len(s["rates"]),
            "cpu_peak": round(max((r[0] for r in s["rates"]), default=0), 1),
            "io_peak": round(max((r[1] for r in s["rates"]), default=0)),
            "audio": bool(groups & sound) or any(r[2] for r in s["rates"]),
            "memory_mb": size,
        })
    return facts


def safe_to_trim(exe, groups):
    """Fresh check: trims take seconds, so focus or sound may have changed since sampling."""
    return not find_apps().get(exe, (True,))[0] and not groups & audio_groups()


def run(live, once):
    state, failures = {}, 0
    while True:
        try:
            for exe, (groups, app) in sample(state, time.monotonic()).items():
                name = Path(exe).name
                if once:
                    print(name, len(groups), "group(s)", app)
                # One trim per unused period.
                if state[exe]["trimmed"] or app["idle_s"] == 0 or not should_trim(app):
                    continue
                if not safe_to_trim(exe, groups):
                    continue
                row = {"time": time.strftime("%F %T"), "app": name, "live": live, **app, "avail_before": available_mb()}
                if live:
                    done = 0
                    for group in groups:
                        if done and not safe_to_trim(exe, groups):
                            break
                        trim(group)
                        done += 1
                    row.update(groups_trimmed=f"{done}/{len(groups)}",
                               memory_after=sum(map(memory_mb, groups)), avail_after=available_mb())
                state[exe]["trimmed"] = True
                print(json.dumps(row), flush=True)
                with LOG.open("a") as log:
                    log.write(json.dumps(row) + "\n")
            failures = 0
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"skipped this round: {e}", file=sys.stderr, flush=True)
            state.clear()  # use during the gap went unseen, so start measuring again
            failures += 1
            if failures >= MAX_FAILURES and not once:
                sys.exit("too many failed rounds")
        if once:
            return
        time.sleep(INTERVAL_S)


def selftest():
    win = lambda pid, address: {"pid": pid, "address": address}
    groups = {1: "/u/app.slice/a.scope", 2: "/u/app.slice/b.scope", 3: "/u/session.slice/c.scope"}
    exes = {1: "a", 2: "b", 3: "c"}.get
    clients = [win(1, "w1"), win(1, "w2"), win(2, "w3"), win(3, "w4")]
    seen = window_apps(clients, "w2", groups.get, exes)
    assert seen == {"a": (True, {groups[1]}), "b": (False, {groups[2]})}, seen
    assert not any(used for used, _ in window_apps(clients, None, groups.get, exes).values())
    shared = window_apps([win(1, "w1"), win(2, "w3")], "w1", lambda pid: groups[1], exes)
    assert shared["b"][0], "an app sharing the focused app's group is in use"
    merged = add_windowless(seen, {"split": "b", "headless": None, "other": "z", groups[1]: "b"})
    assert merged["b"][1] == {groups[2], "split"} and merged["a"][1] == {groups[1]}, merged

    quiet = {"idle_s": 3600, "samples": HISTORY, "cpu_peak": 0.0, "io_peak": 0, "audio": False, "memory_mb": 800}
    assert should_trim(quiet), "a long-unused idle app should be trimmed"
    assert not should_trim({**quiet, "audio": True}), "never trim an app using sound"
    assert not should_trim({**quiet, "idle_s": 10}), "do not trim right after you leave it"
    assert not should_trim({**quiet, "cpu_peak": 90.0}), "do not trim a working app"
    assert not should_trim({**quiet, "samples": 0}), "do not trim before anything was measured"
    print("ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        run(live="--live" in sys.argv, once="--once" in sys.argv)
