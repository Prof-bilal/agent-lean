# Adaptive Sleep: implementation roadmap

Each phase ships on its own and leaves default behaviour unchanged until Phase 4 passes. Design references: [architecture](adaptive-sleep-architecture.md), [algorithm](adaptive-sleep-algorithm.md), [benchmarks](adaptive-sleep-benchmarks.md).

## Status, 2026-11-29

| Phase | State | Not done |
|---|---|---|
| 0 Verify | Done, gate passed ([results](adaptive-sleep-architecture.md)); calibration saved on this machine | |
| 1 Observe | Implemented, self-tested, exercised by the benchmark | A week of real use |
| 2 Shadow | Implemented, self-tested | Two weeks of data, reversal and discard rates |
| 3 Live | 3.1-3.3 implemented; opt-in | A week of daily use. 3.3 is available through `min_idle_s` but has no real-use evidence, so the default stays 300 |
| 4 Benchmark | Reduced run done; **did not pass**, default stays off ([results](adaptive-sleep-benchmarks.md)) | Full run counts, other apps, pressure, 4 GB |
| 5 Reduce cost | Interruptible and partial reclaim built, off by default; see the decisions below | Learned partial fraction, swappiness, pressure awareness |

The controller lives in `adaptive.py` (the one-file limit of the design was exceeded).

## Overview

| Phase | Result | Trims differently? |
|---|---|---|
| 0 Verify | Facts and calibration | No |
| 1 Observe | Measured episodes (smallest working version) | Same rules; short visits now seen, a trim may wait up to 30 s |
| 2 Shadow | Proposed thresholds in the log | Only skips holdouts, with `--shadow` |
| 3 Live | Adaptive thresholds, opt-in | Only with `adaptive = true` |
| 4 Benchmark | Decision on the default | No |
| 5 Reduce cost | Gentler reclaim | Opt-in |

Standing rule for every task: `python3 app_sleep.py --selftest` passes, no new runtime dependency.

## Phase 0: verify assumptions

### 0.1 Probe

- **Objective:** learn which signals track real return delay.
- **Existing:** import `App`, `isolate`, `heavy_apps` (`native_bench.py`), `trim` (`app_sleep.py`).
- **New:** `probe.py`.
- **Implementation:** for throwaway apps only, trim 0 / 50 / 100%, then touch a known amount of memory (a synthetic allocator with anonymous and file parts, then Chromium via DevTools as in `bench.mjs`). Record elapsed time, all counters, PSI of the app and of the probe's own group during reclaim.
- **Depends on:** nothing.
- **Tests:** `--smoke` run; assert counters rise with touched bytes.
- **Risks:** reclaim of the wrong group (reuse `App`'s unit-name check); desktop noise (rotate order, repeat ≥ 5).
- **Done:** a table answering: does `pswpin` count zram swap-ins; share of refills PSI records; which group, if any, gets PSI during `memory.reclaim`; whether `pgsteal_proactive` rises only from our write; citations rechecked on `v7.2`.

### 0.2 Calibrate

- **Objective:** `k_swap`, `k_file`, and first `HI`/`LO`.
- **New:** `--calibrate` in `probe.py`, writing `~/.local/state/app-sleep/calibration.json`.
- **Implementation:** per-page cost = slope of extra time over refilled pages, anonymous and file separately.
- **Depends on:** 0.1.
- **Tests:** self-check of the slope fit on fixed data; two runs agree within 30%.
- **Risks:** zram speed varies with CPU frequency and data compressibility; disk swap differs greatly.
- **Done (gate):** predicted refill time is within a factor of 2 of measured across the apps. If not, stop and reconsider the cost model.

## Phase 1: observe only

### 1.1 Focus events

- **Objective:** see returns within about a second.
- **Existing:** `run` in `app_sleep.py`.
- **New:** none.
- **Implementation:** replace `time.sleep` with `select` on Hyprland's `.socket2.sock` until the next round; buffer partial lines; fall back to sleep on any socket error and retry next round. Idle-time sampling stays at 30 s.
- **Depends on:** nothing.
- **Tests:** self-test of the line parser with split and unknown events; manual: log latency of focus changes.
- **Risks:** event storms (coalesce); short focus visits now reset idle timers, which is intended but changes trim timing slightly, so it is called out in the commit.
- **Done:** a focus change is logged in under 1 s; with the socket removed, behaviour matches today.

### 1.2 Snapshots and episodes

- **Objective:** record trim-to-return episodes.
- **Existing:** `run`, `trim`, `sample`.
- **New:** `episodes.jsonl` under `~/.local/state/app-sleep/`.
- **Implementation:** `snapshot(groups)`; episode dictionary in `state[exe]`; 1 Hz window; discard rules; rotation at 1 MiB; no trim while a window is open (this one delays trims by at most 30 s).
- **Depends on:** 1.1.
- **Tests:** self-test with fake snapshots: normal close, group change, counter going backwards, short window, missing PSI.
- **Risks:** read errors must not reach the existing failure counter and clear all state; wrap them per episode.
- **Done:** a week of real use gives valid episodes for the apps used; service CPU and memory within budget.

### 1.3 Interruption flag

- **Objective:** know when a return hit a running trim.
- **Existing:** `run`.
- **Implementation:** after each `trim`, drain pending events; mark `interrupted`.
- **Depends on:** 1.1, 1.2.
- **Tests:** fake event queue.
- **Risks:** none beyond parsing.
- **Done:** rate of interrupted trims is known (input to Phase 5).

## Phase 2: shadow policy

### 2.1 Cost and attribution

- **Objective:** `raw_ms`, baseline, flags.
- **Existing:** episode close.
- **Implementation:** pure `cost(episode, calibration)`; holdout selection active only with `adaptive = true` or the `--shadow` flag, since it skips trims.
- **Depends on:** 0.2, 1.2.
- **Tests:** examples C to E of the algorithm document.
- **Risks:** missing calibration (policy stays off).
- **Done:** every closed episode carries a cost or a discard reason.

### 2.2 Policy and state

- **Objective:** compute thresholds without applying them.
- **Existing:** `selftest`.
- **New:** `state.json`.
- **Implementation:** pure `update(st, ep, now)`; atomic write; log `would_be_T`; a `--replay episodes.jsonl` option.
- **Depends on:** 2.1.
- **Tests:** examples A and B; hourly decrease limit; spike cap; suspension and probe; corrupt state.
- **Risks:** holdouts without applied thresholds cost some savings; set `holdout_every = 0` to opt out.
- **Done:** two weeks of data; no app's proposed `T` reverses direction more than twice a day; share of discarded episodes reported (if over half, revisit the flags).

## Phase 3: live adaptive mode

### 3.1 Configuration and override

- **Objective:** opt-in, per-app control.
- **Existing:** `should_trim`, `run`, `README.md`.
- **New:** optional `config.toml` (read with `tomllib`).
- **Implementation:** `should_trim(app, idle_limit=300)`; `never` and fixed `idle_s`; reload on mtime; validate types and ranges.
- **Depends on:** 2.2.
- **Tests:** default call gives today's results; invalid file; `never` wins over everything.
- **Risks:** a typo silently trimming a protected app: unknown keys are errors.
- **Done:** documented in the README.

### 3.2 Apply thresholds

- **Objective:** learned `T` drives trimming.
- **Existing:** `run`.
- **Implementation:** `eligible()` as in the algorithm; log each change with its cause; a `--status` view of per-app `T`, `E`, suspension.
- **Depends on:** 3.1.
- **Tests:** self-test of the precedence order; fallback when counters are missing.
- **Risks:** bad calibration raises everything to `Tmax` (visible in status; `adaptive = false` reverts at once).
- **Done:** one week of daily use without a regression; reverting restores today's decisions.

### 3.3 Thresholds below 300 s (only if data supports it)

- **Objective:** earlier trimming of cheap apps.
- **Existing:** `sample`, `should_trim`.
- **Implementation:** sample requirement and peak window follow `T`; `Tmin` = 150.
- **Depends on:** 3.2 and evidence that cheap apps return rarely within 150 to 300 s.
- **Tests:** an app busy within the shorter window is not trimmed.
- **Risks:** shorter quiet window catches pausing work.
- **Done:** quick-return rate does not rise in Phase 4.

## Phase 4: A/B benchmark

- **Objective:** decide whether adaptive becomes the default.
- **Existing:** `native_bench.py`, hog from `bench.mjs`.
- **New:** `adaptive_bench.py`, results file.
- **Implementation:** per the benchmark document; needs an injectable focus source and scaled timing constants in `app_sleep.py`, restricted to the benchmark's own units.
- **Depends on:** 3.2.
- **Tests:** `--smoke`; assert no group outside the benchmark prefix can be trimmed.
- **Risks:** compressed time distorts behaviour; pressure runs can stall the desktop (keep the `bench.mjs` abort).
- **Done:** every success criterion reported pass or fail. Default flips only if all pass.

## Phase 5: reduce cost per return (optional, separate decisions)

Objective of each: less delay per return. All depend on Phase 4 results; none adds new files.

| Task | Implementation | Files | Tests | Risk | Done when |
|---|---|---|---|---|---|
| Interruptible reclaim | Write in 128 MiB chunks, check events and `safe_to_trim` between chunks, stop on no progress | `trim`, `run` | fake writer; stop on focus | more writes; `trim` signature used by benchmarks | reclaim stops within one chunk of focus |
| Partial reclaim | Per-app fraction, lowered after expensive returns, before raising `T` | `trim`, policy | policy examples | two controls can interact; change one per episode | lower p95 return delay at ≥ 80% savings |
| Swappiness | Try `swappiness=` values per app type | `trim` | probe matrix | file refaults may cost more than zram | measured benefit, else dropped |
| Pressure awareness | PSI trigger (2 s window multiple) to allow earlier trims when memory is short | `run` | synthetic pressure | thrash if aggressive | faster allocation without more quick returns |

### Decisions, 2026-11-29

Chunked reclaim on throwaway apps, 5 runs each, medians:

| App | Mode | Trim, s | Longest step, s | Reclaimed, MiB |
|---|---|---|---|---|
| Chromium | one write | 5.99 | 5.99 | 704 |
| Chromium | 64 MiB steps | 6.04 | 0.88 | 691 |
| Chromium | 128 MiB steps | 5.86 | 1.38 | 683 |
| Chromium | stop at first check | 0.29 | | 64 |
| mixed | one write | 1.47 | 1.47 | 394 |
| mixed | 64 MiB steps | 1.63 | 0.42 | 394 |

| Task | Decision |
|---|---|
| Interruptible reclaim | **Works.** `chunk_mb = 64` cuts the longest uninterruptible step by 70-85% for at most 3% less reclaimed. Left off by default until used for real; the focus check between steps was not timed on the live desktop |
| Partial reclaim | `reclaim_fraction` built. In Phase 0 a half trim cost about half the delay **and saved about half**, short of the 80% target, so the learned fraction was not built. Test apps reread everything; real apps may differ |
| Swappiness | **Dropped.** Per-page cost of swap and file refills was nearly equal (0.0125 and 0.0141 ms) and nothing showed a benefit |
| Pressure awareness | **Not built.** Its done criterion needs pressure runs that Phase 4 did not do, and early trimming under pressure risks thrashing |
