#!/usr/bin/env python3
"""Measure how much RAM and CPU one coding-agent task uses, on a scratch copy of a repo.

  run.py --repo ~/Projects/Axiom --agent claude --task question --runs 3

Samples the agent's whole process tree (PSS, CPU ticks) every second and writes one JSON
per run under bench/agents/results/. The repo is cloned to scratch first, so it is never edited.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SCRATCH = Path(os.environ.get("AGENT_BENCH_SCRATCH", "/tmp/agent-bench"))

# Same fixed prompts for every agent, so the only variable is the agent.
TASKS = {
    "question": "Read the repository and explain in 5 bullet points what its main entry point does. Do not edit files.",
    "survey": "List every top-level directory in this repository and what it contains, in one line each. Do not edit files.",
}

# One non-interactive command per agent, with the fixed models chosen for this benchmark.
AGENTS = {
    "claude": lambda p, repo: ["claude", "-p", p, "--model", "haiku", "--effort", "low"],
    "codex": lambda p, repo: ["codex", "exec", "-m", "gpt-5.6-luna", "-C", str(repo), "-s", "read-only", p],
    "opencode": lambda p, repo: ["opencode", "run", "-m", "opencode/deepseek-v4.1-flash-free", p],
    "agy": lambda p, repo: ["agy", "-p", p, "--model", "gemini-3.8-flash-low"],
}

PAGE_KB = os.sysconf("SC_PAGE_SIZE") / 1024
TICK = os.sysconf("SC_CLK_TCK")


def children_map():
    kids = {}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            stat = d.joinpath("stat").read_text()
            kids.setdefault(int(stat.rsplit(")", 1)[1].split()[1]), []).append(int(d.name))
        except (OSError, ValueError, IndexError):
            pass
    return kids


def tree(root):
    kids, out = children_map(), [root]
    for pid in out:
        out += kids.get(pid, [])
    return out


def sample(pids):
    """(PSS MB, CPU seconds) summed over the given processes."""
    pss_kb, cpu = 0, 0.0
    for pid in pids:
        try:
            cpu += sum(map(int, Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[11:13])) / TICK
            pss_kb += next(int(l.split()[1]) for l in open(f"/proc/{pid}/smaps_rollup") if l.startswith("Pss:"))
        except (OSError, StopIteration, ValueError):
            pass
    return pss_kb / 1024, cpu


def run_once(agent, task, repo, run_no):
    work = SCRATCH / f"{agent}-{task}-{run_no}"
    shutil.rmtree(work, ignore_errors=True)
    subprocess.run(["git", "clone", "-q", "--local", "--no-hardlinks", str(repo), str(work)], check=True)
    cmd = AGENTS[agent](TASKS[task], work)
    began = time.monotonic()
    env = {**os.environ, **({"HOME": os.environ["AGENT_BENCH_HOME"]} if os.environ.get("AGENT_BENCH_HOME") else {})}
    proc = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    samples = []
    cpu_start = None
    while proc.poll() is None:
        pids = tree(proc.pid)
        pss, cpu = sample(pids)
        if cpu_start is None:
            cpu_start = cpu
        samples.append({"t": round(time.monotonic() - began, 1), "pss_mb": round(pss, 1), "procs": len(pids)})
        time.sleep(1)
    seconds = time.monotonic() - began
    _, cpu_end = sample([proc.pid])  # the root process; children have exited with it
    shutil.rmtree(work, ignore_errors=True)
    peaks = [s["pss_mb"] for s in samples] or [0]
    result = {
        "agent": agent, "task": task, "run": run_no, "exit": proc.returncode,
        "seconds": round(seconds, 1),
        "peak_mb": max(peaks), "median_mb": round(statistics.median(peaks), 1),
        "mb_minutes": round(sum(peaks) / 60, 1),  # one sample per second
        "samples": samples,
    }
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--agent", required=True, choices=sorted(AGENTS))
    ap.add_argument("--task", required=True, choices=sorted(TASKS))
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for n in range(1, args.runs + 1):
        result = run_once(args.agent, args.task, args.repo.expanduser(), n)
        out = RESULTS / f"{args.agent}-{args.task}-{n}-{int(time.time())}.json"
        out.write_text(json.dumps(result, indent=2))
        print(f"{args.agent} {args.task} run {n}: exit {result['exit']}, {result['seconds']} s, "
              f"peak {result['peak_mb']} MB, median {result['median_mb']} MB -> {out.name}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
