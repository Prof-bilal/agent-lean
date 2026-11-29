#!/usr/bin/env python3
"""Lower the CPU priority of busy Codex sessions while the machine is busy.

Runs as a systemd user service (see codex-auto-low.service). Without arguments it loops;
`--selftest` checks the decision rules. Needs no Codex hooks: "busy" is measured CPU use.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from low import LOW, NORMAL, name_of, proc_stat, set_weight, tree  # noqa: E402

HIGH, LOW_MARK = 0.75, 0.40  # lower above 75% CPU, restore below 40% (hysteresis avoids flapping)
SAMPLE_SECONDS = 3
BUSY_CORES = 0.2  # a session using this share of one core is working
MEM_HIGH = os.environ.get("LEAN_MEM", "45%")  # soft cap for the session's whole group: slows, never kills


def set_memory(pid, value):
    """Soft memory cap on the session's systemd scope (set_weight creates it first)."""
    unit = f"codex-lean-low-{pid}.scope"
    if Path(f"/proc/{pid}/cgroup").read_text().strip().endswith("/" + unit):
        subprocess.run(["systemctl", "--user", "set-property", "--runtime", unit, f"MemoryHigh={value}"],
                       check=True, stdout=subprocess.DEVNULL, timeout=10)


def capped(memory_high):
    """Scopes still holding a memory cap, from {scope: memory.high}. The manual low command sets none."""
    return sorted(unit for unit, value in memory_high.items() if value.strip() != "max")


def restore_leftovers():
    """Undo caps left by an earlier run of this service, which only remembered them in memory."""
    root = Path(f"/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service")
    found = {}
    for path in root.rglob("codex-lean-low-*.scope"):
        try:
            found[path.name] = (path / "memory.high").read_text()
        except OSError:
            continue
    for unit in capped(found):
        subprocess.run(["systemctl", "--user", "set-property", "--runtime", unit, f"CPUWeight={NORMAL}",
                        "MemoryHigh=infinity"], stdout=subprocess.DEVNULL, timeout=10)


def codex_roots():
    """Codex processes that no other Codex process started."""
    roots = set()
    for d in Path("/proc").glob("[0-9]*"):
        if name_of(d.name) != "codex":
            continue
        stat = proc_stat(d.name)
        pid = stat[0] if stat else 0
        while pid > 1 and name_of(pid) != "codex":
            stat = proc_stat(pid)
            pid = stat[0] if stat else 0
        if pid <= 1:
            roots.add(int(d.name))
    return roots


def cpu_ticks(pid):
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except OSError:
        return 0
    return sum(map(int, fields[11:15]))  # own and finished children's user and system time


def machine():
    fields = Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:]
    values = list(map(int, fields))
    return sum(values), values[3] + values[4]  # total, idle + iowait


def sample():
    """(machine busy fraction, busy Codex sessions) over one sample period."""
    roots = codex_roots()
    pids = {root: tree(root) for root in roots}
    before = {p: cpu_ticks(p) for group in pids.values() for p in group}
    total_a, idle_a = machine()
    time.sleep(SAMPLE_SECONDS)
    total_b, idle_b = machine()
    limit = BUSY_CORES * SAMPLE_SECONDS * os.sysconf("SC_CLK_TCK")
    busy = {root for root, group in pids.items()
            if sum(max(0, cpu_ticks(p) - before[p]) for p in group) >= limit}
    return 1 - (idle_b - idle_a) / max(1, total_b - total_a), busy


def decide(busy, lowered, load):
    """Return (pids to lower, pids to restore) for this sample."""
    if load >= HIGH:
        return busy - lowered, set()
    if lowered and load <= LOW_MARK:
        return set(), set(lowered)
    return (busy - lowered if lowered else set()), set()  # new busy sessions join while still busy


def run():
    restore_leftovers()
    lowered = set()
    while True:
        load, busy = sample()
        lower, restore = decide(busy, lowered, load)
        for pid in lower:
            try:
                set_weight(pid, LOW)
                set_memory(pid, MEM_HIGH)
                lowered.add(pid)
            except Exception as error:  # one session failing must not stop the rest
                print(f"auto-low: {pid}: {error}", file=sys.stderr, flush=True)
        for pid in restore | {p for p in lowered if not os.path.exists(f"/proc/{p}")}:
            if os.path.exists(f"/proc/{pid}"):
                try:
                    set_weight(pid, NORMAL)
                    set_memory(pid, "infinity")
                except Exception as error:
                    print(f"auto-low: restore {pid}: {error}", file=sys.stderr, flush=True)
            lowered.discard(pid)


def selftest():
    assert decide({1}, set(), 0.9) == ({1}, set()), "busy machine lowers busy sessions"
    assert decide({1}, set(), 0.5) == (set(), set()), "moderate load changes nothing"
    assert decide(set(), {1}, 0.2) == (set(), {1}), "quiet machine restores"
    assert decide({2}, {1}, 0.6) == ({2}, set()), "a new busy session joins while still busy"
    assert cpu_ticks(os.getpid()) >= 0 and 0 not in codex_roots()
    assert capped({"a": "max", "b": "3000"}) == ["b"], "only sessions this service capped are restored"
    print("ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else run()
