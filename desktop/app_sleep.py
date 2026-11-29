#!/usr/bin/env python3
"""Trim memory of unused, quiet apps without stopping them. Dry run unless --live.

usage: app_sleep.py [--live] [--shadow] [--once] | --status | --replay episodes.jsonl | --selftest
"""
import json
import os
import select
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import adaptive

INTERVAL_S = 30
HISTORY = 10  # samples kept per app, so peaks cover the last 5 minutes
MAX_FAILURES = 10  # then exit, so systemd restarts us with the current Hyprland session
ROOT = Path("/sys/fs/cgroup")
LOG = Path(__file__).with_name("trim.log")


def should_trim(app, idle_limit=300):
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
        and app["idle_s"] >= idle_limit
        and app["samples"] >= quiet_samples(idle_limit)
        and app["cpu_peak"] < 5
        and app["io_peak"] < 512
        and app["memory_mb"] >= 200
    )


def quiet_samples(idle_limit):
    """Samples the peaks must cover: five minutes, or less where the idle limit is shorter."""
    return max(2, min(HISTORY, idle_limit // INTERVAL_S))


class FocusEvents:
    """Hyprland's event socket. Without it, wait() just sleeps and focus is seen once per round."""

    def __init__(self, path=None):
        self.path = path or f"{hypr_dir()}/.socket2.sock"
        self.sock, self.buffer = None, b""

    @property
    def connected(self):
        return self.sock is not None

    def connect(self):
        if self.sock:
            return
        sock = socket.socket(socket.AF_UNIX)
        try:
            sock.connect(self.path)
            sock.setblocking(False)
            self.sock, self.buffer = sock, b""
        except OSError:
            sock.close()

    def close(self):
        if self.sock:
            self.sock.close()
        self.sock = None

    def wait(self, timeout):
        """Sleep up to timeout seconds; returns early with the window addresses that gained focus."""
        self.connect()
        if not self.sock:
            time.sleep(timeout)
            return []
        if not select.select([self.sock], [], [], timeout)[0]:
            return []
        try:
            while chunk := self.sock.recv(65536):
                self.buffer += chunk
            self.close()  # the compositor closed it
        except BlockingIOError:
            pass
        except OSError:
            self.close()
        hits, self.buffer = focus_events(self.buffer)
        return hits


def focus_events(data):
    """(addresses from complete activewindowv2 lines, unfinished rest)."""
    *lines, rest = data.split(b"\n")
    prefix = b"activewindowv2>>"
    return ["0x" + line[len(prefix):].decode(errors="replace").strip().removeprefix("0x")
            for line in lines if line.startswith(prefix)], rest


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


def proc_stat(pid):
    """(parent pid, start time) of a live process, or None."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except OSError:
        return None
    return int(fields[1]), fields[19]


def agent_groups(sessions=Path.home() / ".claude/sessions", stat_of=proc_stat, group_of=cgroup_of):
    """Cgroups to leave alone because a Claude Code session is working: its own and its parents'.

    A working agent can look idle while it waits for the network. Parents count too, because a tool may
    have moved the session out of the terminal or app that the user sees.
    """
    # shortcut: only Claude Code records whether it is busy; other agents rely on the CPU and disk checks.
    groups = set()
    for path in sessions.glob("*.json"):
        try:
            session = json.loads(path.read_text())
            pid = int(session["pid"])
            stat = stat_of(pid)
            if session["status"] != "busy" or not stat or stat[1] != session["procStart"]:
                continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        while pid > 1 and stat:
            groups.add(group_of(pid))
            pid = stat[0]
            stat = stat_of(pid)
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


def trim(group, fraction=1.0, chunk=0, keep_going=lambda: True):
    """Ask the kernel to reclaim a share of a group, in chunk-byte steps if given.

    Between steps, stops when keep_going() says so or when the kernel reclaims less than asked.
    """
    d = ROOT / group.lstrip("/")
    left = int(int((d / "memory.current").read_text()) * fraction)
    while left > 0:
        step = min(left, chunk or left)
        # Unbuffered: one write only. A partial reclaim (EAGAIN, normal) then returns None instead of retrying.
        with open(d / "memory.reclaim", "wb", buffering=0) as f:
            done = f.write(str(step).encode())
        left -= step
        if done is None or (left > 0 and not keep_going()):
            return


def sample(state, now, window=lambda exe: HISTORY):
    """Measure every windowed app once; returns {executable: (cgroups, facts for should_trim)}.

    window(exe): how many of the latest samples that app's peaks cover.
    """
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
        s["used"] = used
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
        recent = list(s["rates"])[-window(exe):]
        facts[exe] = (groups, {
            "idle_s": round(now - s["seen"]),
            "samples": len(s["rates"]),
            "cpu_peak": round(max((r[0] for r in recent), default=0), 1),
            "io_peak": round(max((r[1] for r in recent), default=0)),
            "audio": bool(groups & sound) or any(r[2] for r in recent),
            "memory_mb": size,
        })
    return facts


def safe_to_trim(exe, groups):
    """Fresh check: trims take seconds, so focus, sound or agent work may have changed since sampling."""
    return not find_apps().get(exe, (True,))[0] and not groups & (audio_groups() | agent_groups())


def addresses(groups):
    return {c["address"] for c in hypr("clients") if cgroup_of(c["pid"]) in groups}


def hypr_dir():
    return f"{os.environ.get('XDG_RUNTIME_DIR')}/hypr/{os.environ.get('HYPRLAND_INSTANCE_SIGNATURE')}"


def focused_group():
    # Hyprland's request socket directly: starting hyprctl costs about 15 ms of CPU each time.
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(5)
        s.connect(f"{hypr_dir()}/.socket.sock")
        s.sendall(b"j/activewindow")
        reply = b"".join(iter(lambda: s.recv(65536), b""))
    return cgroup_of(json.loads(reply).get("pid"))


def focus_changed(state, ctl):
    """A window gained focus: reset those idle timers and start any recovery window."""
    # Runs on every focus change, so it asks only for the active window instead of calling find_apps().
    group = focused_group()
    used = {exe for exe, s in state.items() if group in s["groups"]}
    for exe in used:
        state[exe].update(seen=time.monotonic(), trimmed=False, used=True)
    ctl.recorder.focus(used, time.monotonic(), late=False)


def trim_app(state, exe, groups, live, holdout, ctl, events):
    """Trim one eligible app (or hold it out) and open its episode; returns log fields."""
    try:
        before = adaptive.snapshot(groups) if live else None
    except (OSError, KeyError, ValueError):
        before = None  # nothing to measure with; trimming still works
    row, hits = {}, []
    if live and not holdout:
        chunk = ctl.config["chunk_mb"] << 20

        def keep_going():
            hits.extend(events.wait(0) if events.connected else [])
            return safe_to_trim(exe, groups)

        done = 0
        for group in groups:
            if done and not safe_to_trim(exe, groups):
                break
            trim(group, ctl.config["reclaim_fraction"], chunk, keep_going)
            done += 1
        row.update(groups_trimmed=f"{done}/{len(groups)}",
                   memory_after=sum(map(memory_mb, groups)), avail_after=available_mb())
    if before:
        try:
            after = before if holdout else adaptive.snapshot(groups)
            hits.extend(events.wait(0) if events.connected else [])
            interrupted = bool(hits) and bool(set(hits) & addresses(groups))
            ctl.recorder.open(exe, groups, time.monotonic(), before, after, holdout=holdout,
                              interrupted=interrupted, idle_limit=ctl.threshold(exe))
        except (OSError, KeyError, ValueError, subprocess.SubprocessError) as e:
            print(f"not measuring {Path(exe).name}: {e}", file=sys.stderr, flush=True)
    if hits:  # events read during the trim must still reset timers and start a recovery window
        focus_changed(state, ctl)
    return row


def one_round(state, ctl, live, once, events):
    ctl.reload()
    live = live and not ctl.broken
    facts = sample(state, time.monotonic(),
                   lambda exe: quiet_samples(ctl.threshold(exe) or adaptive.T0))
    ctl.recorder.observe({exe: groups for exe, (groups, _) in facts.items()})
    ctl.recorder.focus({exe for exe in facts if state[exe]["used"]}, time.monotonic(), late=not events.connected)
    for exe, (groups, app) in facts.items():
        name = Path(exe).name
        if once:
            print(name, len(groups), "group(s)", app)
        # One trim per unused period, and none while a return is being measured.
        if state[exe]["trimmed"] or app["idle_s"] == 0 or ctl.recorder.recovering():
            continue
        limit = ctl.threshold(exe)
        if limit is None or not should_trim(app, limit) or not safe_to_trim(exe, groups):
            continue
        holdout = live and ctl.holdout(exe)
        row = {"time": time.strftime("%F %T"), "app": name, "live": live, "holdout": holdout,
               "idle_limit": limit, **app, "avail_before": available_mb()}
        row.update(trim_app(state, exe, groups, live, holdout, ctl, events))
        state[exe]["trimmed"] = True
        print(json.dumps(row), flush=True)
        with LOG.open("a") as log:
            log.write(json.dumps(row) + "\n")


def run(live, once, shadow=False, events=None):
    state, failures, next_round = {}, 0, 0
    events = events or FocusEvents()
    ctl = adaptive.Controller(shadow and live)
    events.connect()
    while True:
        try:
            if time.monotonic() >= next_round:
                one_round(state, ctl, live, once, events)
                failures, next_round = 0, time.monotonic() + INTERVAL_S
            if once:
                return
            wait = max(0, next_round - time.monotonic())
            if events.wait(min(wait, 1) if ctl.recorder.recovering() else wait):
                try:
                    focus_changed(state, ctl)
                except (OSError, ValueError, subprocess.SubprocessError) as e:
                    print(f"focus change missed: {e}", file=sys.stderr, flush=True)
            ctl.recorder.tick(time.monotonic())
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"skipped this round: {e}", file=sys.stderr, flush=True)
            state.clear()  # use during the gap went unseen, so start measuring again
            ctl.recorder.clear()
            failures += 1
            if failures >= MAX_FAILURES and not once:
                sys.exit("too many failed rounds")
            if once:
                return
            time.sleep(INTERVAL_S)
            next_round = 0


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
    assert should_trim({**quiet, "idle_s": 160, "samples": 5}, 150), "a short limit needs fewer samples"
    assert not should_trim({**quiet, "idle_s": 600, "samples": HISTORY}, 900), "a learned limit is respected"

    got = focus_events(b"activewindow>>a,b\nactivewindowv2>>55aa\nopenwindow>>1\nactivewindowv2>>0x1f\nactivewi")
    assert got == (["0x55aa", "0x1f"], b"activewi"), got
    assert focus_events(got[1] + b"ndowv2>>2\n") == (["0x2"], b"")
    missing = FocusEvents("/nonexistent")
    assert missing.wait(0) == [] and not missing.connected

    import tempfile
    global ROOT
    saved = ROOT
    with tempfile.TemporaryDirectory() as tmp:
        ROOT = Path(tmp)
        try:
            (ROOT / "g").mkdir()
            (ROOT / "g/memory.current").write_text("1000\n")
            asked = []
            # The fake file keeps only the last write, so record what each step was told to continue after.
            trim("/g", 1.0, 400, lambda: asked.append((ROOT / "g/memory.reclaim").read_text()) or True)
            assert asked == ["400", "400"] and (ROOT / "g/memory.reclaim").read_text() == "200", asked
            trim("/g", 0.5)
            assert (ROOT / "g/memory.reclaim").read_text() == "500"
            trim("/g", 1.0, 400, lambda: False)
            assert (ROOT / "g/memory.reclaim").read_text() == "400", "stops after one chunk"
        finally:
            ROOT = saved
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for pid, status in ((30, "busy"), (40, "idle")):
            Path(tmp, f"{pid}.json").write_text(json.dumps({"pid": pid, "status": status, "procStart": "7"}))
        Path(tmp, "broken.json").write_text("{")
        stats = {30: (20, "7"), 20: (1, "1"), 40: (1, "7")}.get
        held = agent_groups(Path(tmp), stats, {30: "lean", 20: "terminal", 40: "other"}.get)
        assert held == {"lean", "terminal"}, "a busy agent protects its group and the app that started it"
        assert agent_groups(Path(tmp), {30: (20, "8")}.get, str) == set(), "a reused process id does not count"

    from types import SimpleNamespace
    global focused_group
    real, seen = focused_group, []
    ctl = SimpleNamespace(recorder=SimpleNamespace(focus=lambda used, now, late: seen.append(used)))
    state = {name: {"groups": groups, "seen": 0, "trimmed": True} for name, groups in
             (("a", {"g1", "g2"}), ("b", {"g2"}), ("c", {"g3"}))}
    try:
        focused_group = lambda: "g2"
        focus_changed(state, ctl)
        assert seen == [{"a", "b"}] and not state["a"]["trimmed"] and state["c"]["trimmed"], (seen, state)
        focused_group = lambda: None
        focus_changed(state, ctl)
        assert seen[-1] == set()
    finally:
        focused_group = real
    adaptive.selftest()
    print("ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--status" in sys.argv:
        adaptive.status()
    elif "--replay" in sys.argv:
        adaptive.replay(sys.argv[sys.argv.index("--replay") + 1])
    else:
        run(live="--live" in sys.argv, once="--once" in sys.argv, shadow="--shadow" in sys.argv)
