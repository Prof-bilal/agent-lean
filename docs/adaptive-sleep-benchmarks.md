# Adaptive Sleep: benchmarks

Sections 1-6 are the plan as set before running. Section 7 has the results of a **reduced** run and what it left out.

## 1. Question

Does **B** (adaptive) give the user cheaper returns than **A** (today's fixed 300 s) while keeping most of the memory saving, at acceptable overhead?

A third arm **N** (never trim) gives the baseline for savings and delay.

## 2. Harness

- New `adaptive_bench.py`, reusing `native_bench.App`, `isolate`, `heavy_apps`: throwaway apps in their own scopes, empty temporary HOME, headless `labwc`.
- The controller is the real one, with focus supplied by the script instead of Hyprland. It must refuse any group outside the benchmark's unit prefix.
- Audio, CPU, IO and size guards stay active.
- **Time scale 1/10:** interval 3 s, `T0` 30 s, `Tmax` 360 s, quick return 12 s, decrease cooldown 6 min. The 30 s recovery window, `HI` and `LO` are *not* scaled; scripted focus periods are at least 30 s. Results are reported as scaled runs.
- One unscaled confirmation: at least a week of real use per mode, compared through `episodes.jsonl` and holdouts (observational, labelled as such).

### 2.1 Schedule

A fixed, seeded schedule replayed identically for every arm. Each app gets a visit pattern:

| Pattern | Away time | Expectation |
|---|---|---|
| Frequent | 1.1-2 × `T0` | B should stop trimming if returns are expensive |
| Rare | 6-12 × `T0` | B and A should both save |
| Mixed | random of both | tests oscillation |

If every away time were far above or below the threshold, A and B would behave identically; the patterns straddle it on purpose, so also report each pattern separately.

At least 30 returns per app per run. Report a learning phase (first 10 returns) separately from the rest. At least 5 runs per arm, order rotated, 5 minutes settle between runs, mains power, other applications closed.

### 2.2 Return actions

Returns must touch memory, unlike the current key presses:

| App | Action |
|---|---|
| Firefox, Chromium (8 heavy local tabs) | cycle through all tabs, scroll each |
| VS Code (200-file project) | open 20 files in turn, project search |
| Discord (only if installed; signed-out screen, labelled so) | navigate and scroll |
| Terminal with long scrollback | scroll to top and back |

## 3. Scenarios

| ID | Scenario |
|---|---|
| S1 | Each app alone |
| S2 | Firefox, Chromium, VS Code, terminal together |
| S3 | S2 plus the memory hog from `bench.mjs` taking a fixed amount at set times |
| S4 | S2 on 8 GB (this 7.2 GiB machine) |
| S5 | S2 on 4 GB |
| S6 | Fault injection: kill and restart an app mid-episode; remove the event socket; corrupt state; disable `cgroup.pressure` on a test group |

4 GB: boot with `mem=4G` if possible. Otherwise run all apps in one slice with `MemoryMax=4G` and label it emulation (the kernel, compositor and page cache outside the slice are not limited). Pressure runs keep the existing abort when system `full avg10` exceeds 20 and require 1 GB available to start.

## 4. Metrics

| Metric | How |
|---|---|
| Average and peak RAM | per app PSS + SwapPss × zram ratio (`App.measure`), every 5 s; same sampling in all arms; also system `MemAvailable` |
| Memory saved | area between N and the arm, in MiB-minutes |
| Swap usage | `memory.swap.current`; `/proc/swaps` split into zram and disk |
| zram compression ratio | `orig_data_size / compr_data_size` from `mm_stat` |
| Wake-up latency | Chromium: DevTools show and read times as in `bench.mjs`. Others: key press to first stable changed frame via `grim`; report capture resolution |
| PSI stalls | app and system `some`/`full` totals per return and per run |
| CPU overhead | `cpu.stat` of the controller's own scope; also app CPU per run |
| Controller memory | `memory.peak` of its scope |
| Unnecessary trims | trims followed by a return within the quick-return time; trims whose refill before and just after return exceeds 70% of reclaimed pages |
| Responsiveness | p50, p95, max of wake-up latency; in S3, hog allocation time |
| Policy behaviour | threshold path per app, direction reversals, suspensions, discarded-episode share |
| Estimate quality | correlation of `cost_ms` with measured extra latency over N |

Collect `smaps_rollup` only from the harness, never from the controller; keep it identical across arms because reading it has a cost.

## 5. Success criteria

Set before running. Compare per run, report median and range; "better" requires the same direction in at least 4 of 5 paired runs.

| # | Criterion |
|---|---|
| C1 | p95 wake-up latency of B is not worse than A (within 5%) for every app |
| C2 | For apps where A's extra p95 over N exceeds 200 ms, B's extra is at least 20% lower |
| C3 | B keeps at least 80% of A's MiB-minutes saved (S2) |
| C4 | B has at least 30% fewer trims followed by a quick return (frequent and mixed patterns) |
| C5 | B controller CPU at most 1.2 × A and under 0.5% of one core; memory peak under 30 MB |
| C6 | S3: B's allocation time not worse than A by more than 10% |
| C7 | No crash, no trim of a focused or audio-playing app, no trim outside benchmark groups; every S6 fault falls back as designed |
| C8 | No app's threshold reverses direction more than twice per 30 returns in steady patterns |
| C9 | `cost_ms` rank-correlates with measured extra latency (Spearman ≥ 0.5) |

Any miss is reported as a miss. B becomes the default only if all pass. If C2 passes only by suspending apps, say so: that is not cheaper trimming.

## 6. Reporting and limits

Raw rows in `adaptive-results.jsonl`, summary beside it, with kernel, compositor, app versions, swap layout and calibration values.

Not covered: real signed-in workloads, battery, animation smoothness, the live Hyprland compositor (except the observational week), other hardware. Five runs support direction and size, not statistical significance.

## 7. Results, 2026-11-29 (`adaptive_bench.py --minutes=15 --reps=2`)

**Verdict: B does not pass; `adaptive` stays off by default.** It halved the trims and made returns much cheaper in total, but missed C1, C2, C3, C5 and C9.

Kernel 7.2.15, Chromium 158, 7.2 GiB, zram plus disk swapfile. Raw rows: `adaptive-results.jsonl`; summary: `adaptive-results-summary.json`.

### 7.1 Reductions from the plan

- 2 runs per arm, not 5; 15 minutes each; 5 to 36 returns per app per arm, not 30 or more (`file` had 5, `mixed` 7). No separate learning phase.
- Apps: three synthetic Python apps (384 MiB anonymous, file, mixed) and headless Chromium with 6 tabs, driven through DevTools. **No labwc, Firefox, VS Code, Discord or terminal.**
- Visits last 10 s, not 30 s or more.
- S3 and S5 (memory pressure, 4 GB) and the live fault injection of S6 were not run; S6 fault cases are covered only by the self-test.
- Not collected: swap usage as its own series, app CPU, the 70% refill form of "unnecessary trim".
- The driver ran as its own user service, because a CPU-priority daemon on this machine moves a chat session's processes into other cgroups.

### 7.2 Totals

| | Run | Never | Fixed (A) | Adaptive (B) |
|---|---|---|---|---|
| Sum of return times, 41-42 returns, s | 1 | 8.5 | 42.8 | 24.2 |
| | 2 | 15.1 | 45.6 | 19.6 |
| Returns slower than 200 ms | 1 | 18 | 36 | 25 |
| | 2 | 23 | 36 | 24 |
| Average RAM of the four apps, MiB | 1 | 1825 | 1151 | 1309 |
| | 2 | 1210 | 1083 | 1389 |
| Trims | both | 0 | 62 | 25 |
| Trims followed by a quick return | both | | 27 | 13 |

Run 2's never-trim arm is contaminated: system `full` memory stall was 13.9 s against under 1 s in the other fixed and never arms, and the kernel evicted memory itself. Its savings comparison (fixed 1 904, adaptive −2 682 MiB-minutes) is not meaningful. Run 1: fixed saved 10 123 and adaptive 7 753 MiB-minutes (77%).

### 7.3 Per app, return time in ms (both runs)

| App | Never p50 / p95 | Fixed p50 / p95 | Adaptive p50 / p95 |
|---|---|---|---|
| anon (frequent) | 3 / 199 | 1183 / 1335 | 3 / 1266 |
| Chromium (frequent) | 397 / 467 | 1720 / 1890 | 404 / 1854 |
| mixed | 25 / 1470 | 1269 / 1417 | 1284 / 1649 |
| file (rare) | 1487 / 2444 | 1399 / 1606 | 1509 / 1741 |

`file` is slow even untrimmed, because the kernel dropped its cache on its own; its numbers say little.

### 7.4 Criteria

| # | Result | Note |
|---|---|---|
| C1 p95 not worse | **Fail** | mixed and file worse, on 7 and 5 returns |
| C2 costly apps 20% better | **Fail** | Any remaining trim costs the same, so p95 barely moves; the typical (p50) return did improve for anon and Chromium |
| C3 keeps 80% of savings | **Fail** | 77% in run 1; run 2 unusable |
| C4 30% fewer quick returns | Pass | 52% fewer, but also 60% fewer trims |
| C5 overhead | **Fail** | B used less CPU than A (4.6% against 10.4%), but both exceed 0.5%. Times were 10× compressed and the figure includes the reclaim work done by the writing process (about 3 s of CPU per trim), so the limit was set without allowing for either. The live service measured 0.15-0.3% |
| C6 memory pressure | Not run | |
| C7 no errors | Pass | No controller errors; trims were restricted to benchmark groups |
| C8 reversals | Pass | Counted across both runs joined |
| C9 estimate tracks latency | **Fail** | Spearman −0.17 (n 77); −0.49 without interrupted episodes. Within an app, full trims cost nearly the same each time, so rank order mostly compares apps, where Chromium (estimate about 0.67 of measured) and the noisy `file` baseline invert it. For anon and mixed the estimate was within about 10% of measured |

### 7.5 What it showed

- Adaptive did what the algorithm says: thresholds of frequently visited apps rose until most visits found them untrimmed.
- It cannot make a single trimmed return cheaper, as the design warned.
- 8 of 30 adaptive and 6 of 56 fixed episodes had the user return during the trim (compressed times make this far more likely than in real use).
