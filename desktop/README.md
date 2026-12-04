# app-sleep

Trims the memory of apps you are not using, without closing or freezing them. For Hyprland (tested on Omarchy), cgroups v2 and zram. Early version, tested on one 7.2 GiB machine.

An app is trimmed (`memory.reclaim`) once it has had no focus for 5 minutes, plays and records no sound, holds no busy Claude Code session, stays under 5% CPU and 512 KiB/s disk, and uses at least 200 MiB. Visible but unfocused windows count too.

## Use

Needs Python 3, `hyprctl` and `pactl`.

```bash
python3 app_sleep.py
```

That is a dry run. Add `--live` to trim. `--selftest` checks the rules.

All commands here run from the `desktop/` folder. The service file expects the repository at `~/Documents/agent-lean`: `git clone https://github.com/Prof-bilal/lean-desktop ~/Documents/agent-lean`. To run it as a service, adjust the path in `app-sleep.service` (it expects `~/Documents/agent-lean/desktop`), then:

```bash
systemctl --user enable --now "$PWD/app-sleep.service"
```

## Adaptive mode (opt-in, experimental)

In a short [benchmark](docs/adaptive-sleep-benchmarks.md) on test apps it trimmed 60% less and spent far less total time on returns, but kept fewer of the savings and missed 5 of its pass criteria, so it is off by default.

app-sleep records what each return to a trimmed app cost (`~/.local/state/app-sleep/episodes.jsonl`) and can learn a longer idle limit for apps that are expensive to come back to. Off by default; without it, the rule above is unchanged. Design: [docs](docs/adaptive-sleep-architecture.md).

```bash
python3 probe.py --calibrate
```

```bash
python3 app_sleep.py --live --shadow
```

The first measures this machine's cost per page (about 25 minutes, throwaway apps only). `--shadow` computes thresholds without applying them, and leaves some trims out as a baseline. To apply them, set `adaptive = true` in `~/.config/app-sleep/config.toml`:

```toml
adaptive = false        # true: learned idle limits, 300 to 3600 s
holdout_every = 5       # every 5th eligible time is left untrimmed as a baseline; 0 turns this off
min_idle_s = 300        # 150 to 300: how early a cheap app may be trimmed
chunk_mb = 0            # above 0: reclaim in steps and stop when you return
reclaim_fraction = 1.0  # share of the app's memory asked back, 0.1 to 1

[apps."firefox"]
never = true

[apps."code"]
idle_s = 900            # fixed limit, never adapted
```

`python3 app_sleep.py --status` shows what was learned; `--replay episodes.jsonl` reruns the rules over a log. Delete `state.json` to start over. Restart the service after calibrating.

## Results

![Benchmark: RAM of nine heavy apps, untrimmed vs trimmed](heavy-benchmark.png)

Test on one 7.2 GiB laptop, 3 runs each, each app compared with an untrimmed copy at the same moment:

| App | Untrimmed (MiB) | Saved right after trim | Saved after use |
|---|---|---|---|
| VS Code | 815 | 381 (47%) | 362 (44%) |
| Chromium (test pages) | 650 | 305 (47%) | 288 (44%) |
| Firefox (test pages) | 805 | 298 (37%) | 288 (36%) |
| T3 Code | 670 | 297 (44%) | 297 (44%) |
| Antigravity | 649 | 250 (38%) | 247 (38%) |
| Claude Desktop | 510 | 228 (45%) | 207 (41%) |
| Terminal (long scrollback) | 192 | 122 (63%) | 121 (63%) |
| Claude Code (terminal) | 178 | 49 (28%) | 36 (20%) |
| Codex (terminal) | 136 | 31 (23%) | 26 (19%) |

Total: 43% right after trim, 41% after use. Details and the earlier tests are in [RESULTS.md](RESULTS.md); the chart is drawn by `heavy_chart.py` from `heavy-results.jsonl`.

## Limits

- Apps were on sign-in screens or empty files, not in real work. Real savings may differ.
- Ranges are wide for VS Code and Antigravity.
- Smoothness, battery and the live Hyprland desktop were not tested.
- An app waiting on the network can look idle and may respond slowly afterwards.

## License

GPL-3.0-only. See [LICENSE](LICENSE).
