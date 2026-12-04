#!/usr/bin/env bash
# Runs the combinations that are still missing (Claude bare, Codex lean, Codex bare).
set -u
cd "$(dirname "$0")/../.."
for combo in "claude bare" "codex lean" "codex bare"; do set -- $combo; for task in question survey; do
  python3 -B bench/tokens/run.py --repo ~/Projects/Axiom --agent "$1" --task "$task" --mode "$2" --runs 3
done; done
echo ALL_DONE
