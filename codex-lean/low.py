#!/usr/bin/env python3
"""Give this Codex session and everything it runs less CPU when the machine is busy.

  low.py          lower priority
  low.py off      back to normal
  low.py --selftest
"""
import os
import subprocess
import sys
import time
from pathlib import Path

LOW, NORMAL = 20, 100  # systemd CPUWeight; 100 is the default


def proc_stat(pid):
    """(parent pid, start time) of a live process, or None."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except OSError:
        return None
    return int(fields[1]), fields[19]


def name_of(pid):
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return ""


def session_pid():
    """The nearest parent process that is Codex (a terminal session, or the app server)."""
    pid = os.getpid()
    while pid > 1:
        if name_of(pid) == "codex":
            return pid
        stat = proc_stat(pid)
        pid = stat[0] if stat else 0
    return None


def tree(root):
    children = {}
    for d in Path("/proc").glob("[0-9]*"):
        stat = proc_stat(d.name)
        if stat:
            children.setdefault(stat[0], []).append(int(d.name))
    pids = [root]
    for pid in pids:
        pids += children.get(pid, [])
    # A child in another cgroup was put there on purpose (its own app scope or service): leave it there.
    home = cgroup(root)
    return [p for p in pids if proc_stat(p) and cgroup(p) == home]


def cgroup(pid):
    try:
        return Path(f"/proc/{pid}/cgroup").read_text()
    except OSError:
        return None


def set_weight(root, weight):
    """Put root's process tree in its own systemd scope with this CPU weight."""
    unit = f"codex-lean-low-{root}.scope"
    if Path(f"/proc/{root}/cgroup").read_text().strip().endswith("/" + unit):
        command = ["systemctl", "--user", "set-property", "--runtime", unit, f"CPUWeight={weight}"]
    elif weight == NORMAL:
        return
    else:
        pids = [str(p) for p in tree(root)]
        command = ["busctl", "--user", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                   "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))",
                   unit, "fail", "3",
                   "PIDs", "au", str(len(pids)), *pids,
                   "CPUWeight", "t", str(weight),
                   "CollectMode", "s", "inactive-or-failed", "0"]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, timeout=10)
    # systemd moves the processes after replying; the memory cap that follows needs them there.
    for _ in range(50):
        if Path(f"/proc/{root}/cgroup").read_text().strip().endswith("/" + unit):
            return
        time.sleep(0.1)
    raise OSError(f"process did not move to {unit}")


def selftest():
    # The second child lives in a scope of its own, like an app the agent launched.
    other = f"lean-selftest-{os.getpid()}-{Path(__file__).parent.name}"
    process = subprocess.Popen(["sh", "-c", f"sleep 30 & systemd-run --user --scope --quiet --collect "
                                f"--unit={other} sleep 30 & wait"])
    outside = []
    try:
        def weight():
            group = Path(f"/proc/{process.pid}/cgroup").read_text().strip().split(":", 2)[2]
            return group, Path(f"/sys/fs/cgroup{group}/cpu.weight").read_text().strip()

        def wait_for(value):
            for _ in range(50):
                try:
                    group, found = weight()
                    if group.endswith(f"codex-lean-low-{process.pid}.scope") and found == value:
                        return
                except OSError:
                    pass
                time.sleep(0.1)
            raise AssertionError(f"weight never became {value}: {weight()}")

        time.sleep(1)
        outside = [int(d.name) for d in Path("/proc").glob("[0-9]*")
                   if (proc_stat(d.name) or (0,))[0] == process.pid and f"{other}.scope" in (cgroup(d.name) or "")]
        pids = tree(process.pid)
        assert len(outside) == 1 and len(pids) == 2 and outside[0] not in pids, (outside, pids)
        set_weight(process.pid, LOW)
        assert weight()[0].endswith(f"codex-lean-low-{process.pid}.scope"), "callers need the move done on return"
        wait_for(str(LOW))
        assert len({Path(f"/proc/{p}/cgroup").read_text() for p in pids}) == 1, "children must move too"
        set_weight(process.pid, NORMAL)
        wait_for(str(NORMAL))
        assert f"{other}.scope" in Path(f"/proc/{outside[0]}/cgroup").read_text(), "must stay in its own scope"
    finally:
        for pid in [*outside, *reversed(tree(process.pid))]:
            os.kill(pid, 9)
        process.wait()
    print("ok")


def main():
    argument = sys.argv[1:]
    if argument == ["--selftest"]:
        return selftest()
    turn_off = bool(argument) and argument[0] == "off"  # extra words typed after /lean:low are ignored
    root = session_pid()
    if root is None:
        sys.exit("run this inside a Codex session")
    try:
        set_weight(root, NORMAL if turn_off else LOW)
    except (OSError, subprocess.SubprocessError) as error:
        sys.exit(f"could not change priority (needs systemd with a user session): {error}")
    print("Codex is back to normal priority" if turn_off else "Codex now runs at low CPU priority")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
