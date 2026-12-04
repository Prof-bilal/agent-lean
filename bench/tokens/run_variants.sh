#!/usr/bin/env bash
# Claude variants to isolate the extra context: gateway only (gw) and plugin only (plugin).
set -u
cd "$(dirname "$0")/../.."
for mode in gw plugin; do for task in question survey; do
  python3 -B bench/tokens/run.py --repo ~/Projects/Axiom --agent claude --task "$task" --mode "$mode" --runs 3
done; done
echo ALL_DONE
