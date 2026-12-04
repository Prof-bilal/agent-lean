#!/usr/bin/env python3
"""Tokens and cost of one agent task, with lean and without, read from the agent's own session log.

Reuses bench/agents/run.py to run the task. Lean runs use the real HOME; bare runs use the
temporary HOME that has lean disabled (AGENT_BENCH_HOME). Writes bench/tokens/results/*.json.
"""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("agent_run", HERE.parent / "agents" / "run.py")
agent_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent_run)

RESULTS = HERE / "results"
BARE_HOME = {"claude": "/tmp/agent-bench/home-nolean", "codex": "/tmp/agent-bench/home-nolean-codex"}
VARIANT_HOME = {"gw": "/tmp/agent-bench/cl-gw", "plugin": "/tmp/agent-bench/cl-plugin"}  # claude only

# USD per million tokens. Sources: anthropic/claude-haiku-5-5 (third-party aggregators, not verified
# on Anthropic's page); developers.openai.com/api/docs/models/gpt-5.6-luna (OpenAI, 2026-07-30).
# Cache writes for Claude have no published rate here; they are billed at the input rate (assumption).
PRICES = {
    "claude": {"input": 0.10, "cache_write": 0.10, "cache_read": 0.01, "output": 0.50},
    "codex": {"input": 0.20, "cache_read": 0.02, "output": 1.20},
}


def newest_log(root, start):
    logs = [p for p in root.rglob("*.jsonl") if p.stat().st_mtime >= start - 2]
    return max(logs, key=lambda p: p.stat().st_mtime) if logs else None


def claude_usage(home, start):
    log = newest_log(home / ".claude" / "projects", start)
    total = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "tool_calls": 0}
    if not log:
        return None, total
    for line in log.read_text().splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        m = msg.get("message") or {}
        if msg.get("type") != "assistant" or not isinstance(m, dict):
            continue
        u = m.get("usage") or {}
        total["input"] += u.get("input_tokens", 0)
        total["cache_write"] += u.get("cache_creation_input_tokens", 0)
        total["cache_read"] += u.get("cache_read_input_tokens", 0)
        total["output"] += u.get("output_tokens", 0)
        total["tool_calls"] += sum(1 for c in m.get("content", []) if isinstance(c, dict) and c.get("type") == "tool_use")
    return log.name, total


def codex_usage(home, start):
    log = newest_log(home / ".codex" / "sessions", start)
    total = {"input": 0, "cache_read": 0, "output": 0, "tool_calls": 0}
    if not log:
        return None, total
    last = None
    for line in log.read_text().splitlines():
        if '"total_token_usage"' in line:
            try:
                last = json.loads(line)["payload"]["info"]["total_token_usage"]
            except (ValueError, KeyError, TypeError):
                continue
        if '"function_call"' in line:
            total["tool_calls"] += 1
    if last:  # Codex reports a running total, so the last event is the whole run
        total["input"] = last.get("input_tokens", 0) - last.get("cached_input_tokens", 0)
        total["cache_read"] = last.get("cached_input_tokens", 0)
        total["output"] = last.get("output_tokens", 0)
    return log.name, total


def cost(agent, t):
    p = PRICES[agent]
    usd = sum(t.get(k, 0) * p.get(k, 0) for k in p) / 1_000_000
    return round(usd, 6)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--agent", required=True, choices=["claude", "codex"])
    ap.add_argument("--task", required=True, choices=sorted(agent_run.TASKS))
    ap.add_argument("--mode", required=True, choices=["lean", "bare", "gw", "plugin"])
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    os.environ["AGENT_BENCH_HOME"] = "" if args.mode == "lean" else VARIANT_HOME.get(args.mode, BARE_HOME.get(args.agent, ""))
    home = Path(os.environ["AGENT_BENCH_HOME"] or Path.home())
    usage_of = claude_usage if args.agent == "claude" else codex_usage
    for n in range(1, args.runs + 1):
        started = time.time()
        result = agent_run.run_once(args.agent, args.task, args.repo.expanduser(), n)
        log_name, tokens = usage_of(home, started)
        result.update({"mode": args.mode, "tokens": tokens, "cost_usd": cost(args.agent, tokens),
                       "log": log_name, "cost_model": PRICES[args.agent]})
        out = RESULTS / f"{args.agent}-{args.task}-{args.mode}-{n}-{int(time.time())}.json"
        out.write_text(json.dumps(result, indent=2))
        print(f"{args.agent} {args.task} {args.mode} run {n}: exit {result['exit']}, in {tokens['input']}, "
              f"cache {tokens.get('cache_read', 0)}, out {tokens['output']}, tools {tokens['tool_calls']}, "
              f"${result['cost_usd']}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
