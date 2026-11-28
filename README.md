# app-sleep

Trims the memory of apps you are not using, without closing or freezing them. For Hyprland (tested on Omarchy), cgroups v2 and zram. Early version, tested on one 7.2 GiB machine.

An app is trimmed (`memory.reclaim`) once it has had no focus for 5 minutes, plays and records no sound, stays under 5% CPU and 512 KiB/s disk, and uses at least 200 MiB. Visible but unfocused windows count too.

## Use

Needs Python 3, `hyprctl` and `pactl`.

```bash
python3 app_sleep.py
```

That is a dry run. Add `--live` to trim. `--selftest` checks the rules.

To run it as a service, adjust the path in `app-sleep.service` (it expects `~/Documents/omarchy/app-sleep`), then:

```bash
systemctl --user enable --now "$PWD/app-sleep.service"
```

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
