# agent-lean: measured savings

One Linux machine: 12 threads, 7.2 GB RAM, Arch-based. Memory is PSS (shared pages counted fairly). Medians of 3 runs unless noted. Re-run with `python3 claude-lean/bench/bench.py` and `python3 codex-lean/bench/bench.py`.

## claude-lean (Claude Code)

| What | Without | With |
|---|---|---|
| MCP memory, 3 servers, per chat, nothing called | 350 MB | 37 MB (gateway) |
| First call to a server (starts it) | — | 1.2–1.7 s |
| Heavy task under full CPU load (fixed 4-process task) | 1.06 s | 0.65 s (`lean-safe`) |
| Same task on an idle machine | 0.44 s | — |
| Idle desktop chat stopped | 312 MB freed (one observation) | — |
| Live desktop sessions now (process tree PSS) | 317–381 MB each | what an idle stop would free for a session like this |

Auto low priority (service): busy chats get CPU weight 20 and a 45% memory cap while the machine is busy. Verified once under load.

**Finding:** one session shows `busy` for 34 minutes. The idle rule only stops `idle` sessions, so it is not stopped.

## codex-lean (Codex)

| What | Without | With |
|---|---|---|
| MCP memory, 3 servers | 296 MB | 39 MB (gateway) |
| First call: `rea` / `codeatlas` / `aiskills` | — | 3.1 s / 1.2 s / 1.2 s |
| Later calls to the same server | — | 1–3 ms |
| Heavy task under full CPU load | 1.23 s | 0.68 s (`lean-safe`) |
| Same task on an idle machine | 0.44 s | — |
| Idle session (earlier run, from codex-lean README) | ~600 MiB | ~294 MiB |

Idle-stop for Codex is intentionally not included. Codex's app server unloads idle threads itself, and a terminal session can't be stopped safely without knowing its state.

## Not measured

- **`lean-safe` trade-off.** In the load test the heavy job ran at 58% of its normal speed under `lean-safe`.
- **Tokens.** No token results are published. The earlier research estimated token costs from schemas and config, not from usage logs.
- **Real long sessions.** Benchmarks use synthetic servers and CPU load, not a full day of work.
- **Other operating systems.** Only Linux.
