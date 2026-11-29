# Trimming an idle app: benchmark, 2026-11-27

Run: `node bench.mjs` (raw rows in `results.jsonl`). Throwaway headless Chromium, 6 tabs of synthetic data,
about 700 MiB, on a 7.2 GiB laptop with zram. Medians, with min..max where it matters.

**The tables below are from the 2026-11-27 run, whose raw rows are in git history (commit `b2be9be`).**
`results.jsonl` and `summary.json` now hold a rerun of 2026-11-28, which did not reproduce all of it (medians):

| Rerun, 2026-11-28 | no trim | half trim | full trim |
|---|---|---|---|
| Idle: available RAM gained, MiB | 4 | -142 | 276 |
| Idle: read all of one tab's data, ms | 83 | 103 | 178 |
| Pressure: time for the other program to get the memory, s | 10.5 | | 12.8 |
| Pressure: system memory stall, ms | 2973 | | 2790 |

In the rerun, trimming beforehand did **not** make the other program's allocation faster.

## Idle desktop (6 runs each)

| | no trim | half trim | full trim |
|---|---|---|---|
| App group size after, MiB | 663 | 470 | 332 |
| Available RAM gained, MiB | 2 (-163..40) | 181 (-179..418) | 312 (72..819) |
| Gain left after viewing all tabs, MiB | -26 | 102 | 149 (-85..666) |
| Show first tab, ms | 76 | 120 | 129 (113..170) |
| Read all of one tab's data, ms | 82 | 90 | 185 |
| Trim duration, s | 0 | 4.5 | 8.2 |

## Another program takes 1792 MiB (5 runs each)

| | no trim | full trim beforehand |
|---|---|---|
| Time for it to get the memory, s | 8.8 (6..12) | 5.8 (5..7) |
| System memory stall, ms | 1841 (694..3410) | 775 (529..1214) |

Trimmed was faster in all 5 pairs. The 6.6 s trim itself happened beforehand and is not in these times.

## Limits
- Synthetic pages in headless Chromium, not real apps. A one-off real-app trim gained only about 133 MiB.
- Desktop was in normal use, so available-RAM numbers are noisy. Few runs, no significance test.
- Switch-back is measured through DevTools, not on a real screen. Battery use not measured.
- Busy apps were not tested: every trim was on an idle app.

## Real-app checks, 2026-11-28 (after the bug fixes)

One trim of Claude Desktop (unfocused, about 3% CPU), MiB. Trim took 9.7 s. Available-RAM noise beforehand: 2776..2791.

| | before | after trim | +30 s | +60 s (focused at this reading) | +120 s |
|---|---|---|---|---|---|
| App group | 1330 | 313 | 503 | 773 | 960 |
| Available RAM | 2776 | 3318 | 3371 | 3120 | 2938 |
| zram used | 201 | 424 | 423 | 411 | 345 |

One run; other apps (including a newly opened Codex) were active. Switch-back delay not measured.

Idle Codex terminal (`--no-daemon`, no prompt, 45 s), PSS MiB: codex 313, rea 120, codeatlas 120, aiskills 49.
With those three MCP servers disabled for the run: codex alone, 176 (one run each).

Hyprland failure: with a fake instance ID the tool skipped 10 rounds and exited 1. A real compositor restart is untested.

## Corrections to the claims above
- Under memory pressure the same trim gained a median of only 59 MiB (-229..476) of available RAM.
- Stall time was lower in only 3 of 5 pairs; allocation was faster in 5 of 5, but trim plus allocation (about 12.4 s) is slower than no trim (8.8 s).
- Reading all six tabs afterwards took 1159 ms against 499 ms.
- App-group shrinkage is not the gain; use available RAM.

## Native apps, 2026-11-28 (`native_bench.py`, raw rows in `native-results.jsonl`)

Real apps started by the script on an invisible labwc display (GPU in use), not Hyprland. RAM per app, MiB:
share of resident pages (PSS) plus swapped pages at the zram compression ratio. Medians; trim 4 runs, settings 3 runs.

| App | Start | Saved right after trim | Still saved after ~10 s of keys | Return stall, ms per use window |
|---|---|---|---|---|
| Files (nautilus) | 126 | 44 | 4 | 19 |
| Calculator (omacalc) | 104 | 33 (19..56) | 32 | 3 |
| Omawrite | 425 | 121 | 16 | 0 |
| LibreOffice Writer | 364 | 196 (122..250) | 163 | 0 |
| Papers | 78 | 28 | 22 | 9 |
| **Total of medians** (unrounded) | **1096** | **421 (38%)** | **235 (21%)** | |

Savings are the median change from each run's start; no-trim runs changed by 0 after waiting in most cases (a few up to 36).
Available-RAM readings were too noisy (hundreds of MiB) to confirm the smaller apps.

| Launch setting | Start RAM | Saved | CPU in the short use test (one run) |
|---|---|---|---|
| omawrite `QT_QUICK_BACKEND=software` | 423 -> 181 | 242 (57%) | 2.23 -> 1.43 s |
| omacalc `QT_QUICK_BACKEND=software` | 103 -> 43 | 60 (58%) | 0.01 -> 0.01 s |
| nautilus `GSK_RENDERER=cairo` | 129 -> 112 | 17 (13%) | 0.16 -> 0.85 s |
| papers `GSK_RENDERER=cairo` | 79 -> 64 | 15 (19%) | not measured |
| `GSK_RENDERER=gl` | | uses 38..43 more | |
| `MALLOC_ARENA_MAX=2` | | 0..3, no real effect | |

Not measured: smoothness, animations, battery, behaviour on Hyprland, the combination of a launch setting with trimming.
