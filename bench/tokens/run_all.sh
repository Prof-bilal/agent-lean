#!/usr/bin/env bash
# Full token benchmark: 2 agents x 2 tasks x 2 modes x 3 runs.
set -u
cd "$(dirname "$0")/../.."
for agent in claude codex; do for task in question survey; do for mode in lean bare; do
  python3 -B bench/tokens/run.py --repo ~/Projects/Axiom --agent "$agent" --task "$task" --mode "$mode" --runs 3
done; done; done
echo ALL_DONE
