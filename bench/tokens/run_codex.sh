#!/usr/bin/env bash
# Codex part of the token benchmark: 2 tasks x 2 modes x 3 runs.
set -u
cd "$(dirname "$0")/../.."
for mode in lean bare; do for task in question survey; do
  python3 -B bench/tokens/run.py --repo ~/Projects/Axiom --agent codex --task "$task" --mode "$mode" --runs 3
done; done
echo ALL_DONE
