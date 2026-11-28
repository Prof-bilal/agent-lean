# agent-lean

Two plugins that save memory for AI coding agents on Linux.

- **[claude-lean](claude-lean/)**: for Claude Code. Idle desktop chats stop after 15 minutes and idle terminal sessions after 60; MCP servers start only when a tool is called; `lean-safe` and automatic low priority keep heavy work from freezing the desktop.
- **[codex-lean](codex-lean/)**: for Codex. MCP servers start only when a tool is called, and the same low-priority and `lean-safe` tools apply.

Each folder is a standalone plugin with its own README and install steps.

## Results

Measured on one Linux machine. Details and how to re-run: [REPORT.md](REPORT.md).

| | claude-lean | codex-lean |
|---|---|---|
| MCP memory, 3 servers | 350 → 37 MB per chat | 296 → 39 MB |
| Heavy task under full load | 1.06 → 0.65 s | 1.23 → 0.68 s |
| Idle stop | Desktop 15 min, terminal 60 min (about 312 MB per stopped chat, one observation) | not included (Codex unloads idle threads itself) |

Tokens were not measured. See the report for limits.
