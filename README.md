# lean-desktop

Save memory in AI coding agents: MCP servers start only when a tool is called. Tested on Linux.

## In this repository

| Part | What it saves memory in | Licence |
|---|---|---|
| [claude-lean](claude-lean/), [codex-lean](codex-lean/), `agent-lean-cli` (`bin/`, `src/`) | AI coding agents and their MCP servers | MIT |
| [browser](browser/): browser-lean (early) | Unused Chromium tabs | MIT |
| [desktop](desktop/): app-sleep | Idle desktop apps on Hyprland | GPL-3.0-only ([licence](desktop/LICENSE)) |
| [panel](panel/): Usage | Shows live memory and Lean activity on Hyprland | MIT |

The root [LICENSE](LICENSE) (MIT) covers everything outside `desktop/`. The rest of this page is about the agent tools; desktop has its [own README](desktop/README.md).

## Install: one command for 10 agents

```bash
npx agent-lean-cli
```

Pick agents from the checklist. To see where it is installed:

```bash
npx agent-lean-cli status
```

To remove it and restore your MCP servers:

```bash
npx agent-lean-cli uninstall
```

The npm package is `agent-lean-cli`. The package named `agent-lean` on npm is not this project.

Supported: Claude Code, Codex, GitHub Copilot, Cursor, Gemini CLI, Antigravity, OpenCode, Windsurf (Devin Desktop), Cline, Command Code.

- Claude Code and Codex use the plugins above. The others get lazy MCP start only (no idle-chat sleep).
- Only user-level, local (stdio) servers are moved. Remote servers, and entries with extra settings or variables, stay as they are.
- Each edited config is backed up next to itself. Configs with comments are not edited.
- Tool names become `<server>__<tool>`, so saved tool permissions may need to be granted again.
- The installer needs Node 18+. The Claude Code and Codex plugins also need Python 3 and Linux.

Tests (temporary home, your configs are not touched): `npm test`.

## The plugins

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
