# codex-lean

A Codex plugin for Linux that saves memory and keeps your machine usable. Early version, tested on one machine with Codex CLI 0.172.0. Ported from [claude-lean](https://github.com/Prof-bilal/claude-lean).

- **MCP servers:** a local (stdio) server starts only when one of its tools is called, and stops after 10 idle minutes.
- **`$lean-low`:** lowers this session's CPU priority (`off` restores).
- **Automatic low priority (optional service):** while the machine is busy, busy Codex sessions get less CPU and a soft memory cap.
- **`lean-safe`:** keeps a heavy command from taking over the machine.

## Requirements

Linux, Python 3.11 or newer, no Python packages. The priority features need systemd with a user session; `lean-safe` also needs `taskset` and `ionice`.

## Install

```bash
codex plugin marketplace add Prof-bilal/codex-lean
```

```bash
codex plugin add codex-lean@codex-lean
```

Start a new session, run `$lean-import`, then start another. Import edits `~/.codex/config.toml` after backing it up: it adds `enabled = false # codex-lean` to each moved server and lists them in `~/.config/codex-lean/servers.json`. HTTP servers, servers you already enabled or disabled, and servers using other settings such as `env_vars` stay as they are.

Before uninstalling, run `$lean-restore`, then:

```bash
codex plugin remove codex-lean@codex-lean
```

## Automatic low priority

From a clone at `~/Documents/agent-lean/codex-lean` (otherwise edit the path in the service file):

```bash
systemctl --user enable --now "$HOME/Documents/agent-lean/codex-lean/codex-auto-low.service"
```

A session counts as busy when it uses more than 20% of one CPU core. Limits start above 75% machine CPU and end below 40%.

## lean-safe

```bash
~/Documents/agent-lean/codex-lean/bin/lean-safe ./build.sh
```

It limits the command to half the CPU threads, low priority, and slows and swaps it above 45% of RAM. Change with `LEAN_CPUS` or `LEAN_MEM`.

## Limits

- Anything a server holds open (an app, a file, a session) is lost when it is stopped for being idle.
- Tool names change to `<server>__<tool>` under the `lean` server, so per-tool approvals must be given again.
- There is no idle-session stopper: stopping a terminal session would close your work. The Codex app server unloads idle threads itself.
- The Codex desktop app has not been tested.

## Measured

One idle terminal session with three servers: about 600 MiB without the gateway, 294 MiB with it. One run each.

## Tests

```bash
python3 gateway.py --selftest
```

```bash
python3 low.py --selftest
```

```bash
python3 auto_low.py --selftest
```
