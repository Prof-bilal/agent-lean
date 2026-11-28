---
name: lean-import
description: Move local MCP servers behind codex-lean so they load only when used.
---

Run `python3 -B <plugin>/gateway.py --import`, where `<plugin>` is the folder two levels above this SKILL.md file. It edits ~/.codex/config.toml, so ask for permission to run it outside the sandbox. Then run the same script with `--refresh`. Show the output and tell the user to start a new session.
