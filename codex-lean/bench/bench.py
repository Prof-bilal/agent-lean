#!/usr/bin/env python3
"""Measure codex-lean on this machine and write bench/results.json.

Uses the servers in ~/.config/codex-lean/servers.json. The CPU test keeps every core busy for about a minute.
"""
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gateway  # noqa: E402

RUNS = 3


def tree(root):
    children = {}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            ppid = int(d.joinpath("stat").read_text().rsplit(")", 1)[1].split()[1])
            children.setdefault(ppid, []).append(int(d.name))
        except (OSError, ValueError, IndexError):
            pass
    pids = [root]
    for pid in pids:
        pids += children.get(pid, [])
    return pids


def pss_mb(pids):
    total = 0
    for pid in pids:
        try:
            total += next(int(l.split()[1]) for l in open(f"/proc/{pid}/smaps_rollup") if l.startswith("Pss:"))
        except (OSError, StopIteration):
            pass
    return total / 1024


def memory_direct(servers):
    children = [gateway.Child(n, e) for n, e in servers.items()]
    try:
        for c in children:
            c.list_tools()
        time.sleep(4)
        return pss_mb([p for c in children for p in tree(c.proc.pid)])
    finally:
        for c in children:
            c.stop()


def memory_and_latency(servers):
    """Gateway idle memory, then cold (first) and warm (second) call time per server."""
    process = subprocess.Popen([sys.executable, "-B", str(HERE.parent / "gateway.py")], text=True,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    ids = iter(range(1, 10_000))

    def rpc(method, params):
        i = next(ids)
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
        process.stdin.flush()
        return json.loads(process.stdout.readline())

    try:
        rpc("initialize", {})
        rpc("tools/list", {})
        time.sleep(4)
        idle = pss_mb(tree(process.pid))  # gateway itself plus any servers it started
        cold, warm = {}, {}
        for name in servers:
            tool = gateway.load_json(gateway.CACHE, {})[name]["tools"][0]["name"]
            began = time.monotonic()
            rpc("tools/call", {"name": f"{name}__{tool}", "arguments": {}})
            cold[name] = time.monotonic() - began
            began = time.monotonic()
            rpc("tools/call", {"name": f"{name}__{tool}", "arguments": {}})
            warm[name] = time.monotonic() - began
        return idle, cold, warm
    finally:
        process.stdin.close()
        process.wait(30)


WORKER = "import time\nend=time.time()+float(__import__('sys').argv[1])\nwhile time.time()<end: sum(range(20000))"
PROBE = "for _ in range(1500): sum(range(20000))"


def probe_seconds():
    began = time.monotonic()
    jobs = [subprocess.Popen([sys.executable, "-I", "-c", PROBE]) for _ in range(4)]
    for job in jobs:
        job.wait()
    return time.monotonic() - began


def cpu_case(prefix, seconds=15):
    loop = f'for i in $(seq {os.cpu_count()}); do "$0" -I -c "$1" {seconds} & done; wait'
    load = subprocess.Popen([*prefix, "sh", "-c", loop, sys.executable, WORKER], stdout=subprocess.PIPE, text=True)
    time.sleep(2)
    times = [probe_seconds() for _ in range(5)]
    load.communicate(timeout=seconds * 4)
    return statistics.median(times)


def main():
    servers = gateway.load_json(gateway.REGISTRY, {})
    direct, idle, cold, warm = [], [], [], []
    for _ in range(RUNS):
        direct.append(memory_direct(servers))
        i, c, w = memory_and_latency(servers)
        idle.append(i)
        cold.append(c)
        warm.append(w)
        print(f"memory run: direct {direct[-1]:.0f} MB, gateway {i:.0f} MB", flush=True)
    quiet = statistics.median(probe_seconds() for _ in range(5))
    plain = [cpu_case([]) for _ in range(RUNS)]
    safe = [cpu_case([str(HERE.parent / "bin" / "lean-safe")]) for _ in range(RUNS)]
    results = {
        "machine": {"cpu_threads": os.cpu_count(), "kernel": platform.release(),
                    "ram_gb": round(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30, 1)},
        "runs": RUNS,
        "mcp": {"servers": len(servers), "direct_mb": statistics.median(direct),
                "gateway_idle_mb": statistics.median(idle), "raw_direct_mb": direct, "raw_gateway_mb": idle,
                "cold_call_s": {n: statistics.median(c[n] for c in cold) for n in servers},
                "warm_call_s": {n: statistics.median(w[n] for w in warm) for n in servers}},
        "cpu": {"probe_idle_s": quiet, "probe_load_s": statistics.median(plain),
                "probe_safe_s": statistics.median(safe), "raw_plain": plain, "raw_safe": safe},
    }
    (HERE / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results["mcp"] | {"cpu": results["cpu"]}, indent=2))


if __name__ == "__main__":
    main()
