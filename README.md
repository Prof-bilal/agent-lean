# agent-lean

Two plugins that save memory for AI coding agents on Linux.

- **[claude-lean](claude-lean/)**: for Claude Code. Idle desktop chats stop after 15 minutes and idle terminal sessions after 60; MCP servers start only when a tool is called; `lean-safe` and automatic low priority keep heavy work from freezing the desktop.
- **[codex-lean](codex-lean/)**: for Codex. MCP servers start only when a tool is called, and the same low-priority and `lean-safe` tools apply.

Each folder is a standalone plugin with its own README and install steps.
