# Adaptive Sleep: architecture

Implemented in `app_sleep.py`, `adaptive.py`, `probe.py` and `adaptive_bench.py`; sections 1 and 2 describe what was found before that. Status per phase is in the [phases](adaptive-sleep-phases.md). Companions: [algorithm](adaptive-sleep-algorithm.md), [benchmarks](adaptive-sleep-benchmarks.md).

Evidence tags: **[S]** read in kernel source or docs, **[M]** observed on the development machine (2026-11-29), **[A]** assumption, to be tested in Phase 0.

## 1. Audit of the existing system

### 1.1 Flow (`app_sleep.py`, stdlib only)

Every `INTERVAL_S` = 30 s:

1. `find_apps` asks `hyprctl clients` and `activewindow`. `window_apps` maps each window's PID to its cgroup, keeps `app.slice` `*.scope` groups (`is_app_scope`) and keys them by `/proc/PID/exe`. `add_windowless` attaches scopes that have no window but whose oldest process (`group_leader`) is the same executable.
2. `sample` reads `cpu.stat`, per-process `/proc/PID/io`, `memory.current` and unpaused `pactl` streams (`audio_groups`). It keeps `HISTORY` = 10 rate samples per app. A change in an app's group set clears them.
3. `should_trim`: no audio, unfocused ≥ 300 s, 10 samples, CPU peak < 5%, IO peak < 512 KiB/s, size ≥ 200 MiB. One trim per unused period.
4. `safe_to_trim` rechecks focus and audio. `trim` writes the group's `memory.current` to `memory.reclaim` once.
5. A row goes to `trim.log` and the journal.

There is no wake or restore step: reclaimed pages fault back when the app touches them. The app is never frozen.

| Area | Today |
|---|---|
| Configuration | Constants in `app_sleep.py`; `--live`, `--once`, `--selftest` |
| Process management | `app-sleep.service` (user unit, `Restart=on-failure`, `Nice=10`); exits after 10 failed rounds |
| Persistent state | None |
| Logging | `trim.log` (append only, no rotation) and the journal |
| Tests | `selftest()` in `app_sleep.py`; `bench.mjs --selftest` |
| Benchmarks | `bench.mjs` (headless Chromium, idle and pressure), `native_bench.py` (`--heavy` for browsers and Electron apps); results in `RESULTS.md` and `README.md` |

### 1.2 Limitations

| # | Limitation | Where | Effect on adaptive sleep |
|---|---|---|---|
| L1 | Focus polled every 30 s | `run`, `find_apps` | Returns seen late or missed; recovery window cannot be timed |
| L2 | Nothing measured after a return | `run` | No cost signal at all |
| L3 | CPU/IO peaks include samples taken while focused; 10 samples required | `sample`, `should_trim` | A threshold below 300 s has no real effect unless the sample window shrinks with it |
| L4 | A trim blocks the loop (about 5-10 s in `RESULTS.md`) and a group's write cannot be stopped by the loop | `trim` | A user returning mid-trim is unseen and keeps being reclaimed |
| L5 | Key is the executable | `window_apps` | Apps on a shared binary (system Electron) merge; a terminal's windows and children are one app |
| L6 | Any failed round clears all state | `run` | Idle timers restart; harmless for safety, loses open episodes |
| L7 | Benchmark "use" is a few key presses | `native_bench.App.use` | Likely understates recovery cost **[A]** |
| L8 | `memory.current` drop is logged but is not the real gain (`RESULTS.md`, corrections) | `run` | Savings must be computed from resident plus compressed swap, or PSS |

### 1.3 Reuse, change, leave alone

- **Reuse:** `find_apps`, `window_apps`, `add_windowless`, `cgroup_of`, `exe_of`, `memory_mb`, `available_mb`, `audio_groups`, `safe_to_trim`, `trim`, `sample`'s state dictionary, `selftest`; for tests `native_bench.App`, `isolate`, `heavy_apps` and the memory hog in `bench.mjs`.
- **Change:** `should_trim` (threshold becomes a parameter, default 300); `run` (event-aware wait, episode handling).
- **Leave alone:** detection, the audio/CPU/IO/size guards, the reclaim mechanism, the service unit, the dry-run default.

### 1.4 Regression risks

| Risk | Guard |
|---|---|
| Adaptive logic changes who gets trimmed | `adaptive = false` by default; self-test asserts default decisions are unchanged |
| `native_bench.py` imports `ROOT`, `available_mb`, `trim` | Keep names and signatures |
| Event socket failure stops the loop | Fall back to today's `time.sleep` polling |
| Lower threshold trims apps still settling | Keep minimum 300 s in v1 |
| Holdouts reduce savings | Counted in the benchmark; rate configurable |
| `ProtectHome`-style hardening added later blocks the state directory | State lives under `~/.local/state`; document it |

## 2. Linux facts the design rests on

### 2.1 This machine **[M]**

Kernel 7.2.15, systemd 262, Hyprland 0.57.2, 7.2 GiB RAM. `CONFIG_PSI=y` (not default-disabled), MGLRU enabled (`0x0007`), zswap built in but disabled at runtime, `vm.swappiness=150`, `vm.page-cluster=0`. Swap: zram (zstd, priority 100) and a 7.2 GiB disk swapfile (priority 0). `user@.service` delegates `cpu memory pids`, not `io`. `pactl` and `hyprctl` are what the tool already needs.

### 2.2 Metrics

All per-group files below are readable by the owning user without root **[M]**.

| Metric | Meaning | Reliability |
|---|---|---|
| `memory.pressure` `some`/`full` `total` | Microseconds stalled on memory; `some`: at least one task, `full`: all non-idle tasks **[S]** [PSI](https://docs.kernel.org/accounting/psi.html) | Undercounts refill (2.3). Includes reclaim stalls from system pressure |
| `memory.stat` `pswpin` | Pages swapped in for this group | Counted at submission for block-device swap, on completion for swap files; zero-filled and zswap hits excluded **[S]** [page_io.c](https://github.com/torvalds/linux/blob/v7.2/mm/page_io.c). Does not say zram or disk |
| `memory.stat` `workingset_refault_anon`/`_file` | Evicted pages brought back | Counted when a shadow entry is found **[S]** [workingset.c](https://github.com/torvalds/linux/blob/v7.2/mm/workingset.c). The file counter misses refills after a full trim (2.6). Count, not time |
| `memory.stat` `pgmajfault` | Major faults; a swap-in that reads a folio counts, a swap-cache hit does not **[S]** [memory.c](https://github.com/torvalds/linux/blob/v7.2/mm/memory.c) | Faults, not pages or time |
| `memory.stat` `pgsteal_kswapd`/`_direct`/`_proactive` | Pages reclaimed, by cause | Separates our reclaim from system pressure |
| `memory.current`, `memory.swap.current` | Group size and swap **[S]** | Exact, but `current` drop is not net gain (L8) |
| `memory.events` | `high`, `max`, `oom`, `oom_kill` counts **[M]** | Detects limits and kills; not a cost signal |
| `/proc/pressure/{memory,cpu,io}`, `/proc/vmstat` | System-wide stall and swap | Context for contamination only |
| `/sys/block/zram0/mm_stat` | `orig_data_size compr_data_size mem_used_total …` **[S]** [zram](https://docs.kernel.org/admin-guide/blockdev/zram.html) | System-wide; not attributable to an app |
| `/proc/PID/smaps_rollup` | PSS and swapped PSS | Accurate but costly and sometimes unreadable; benchmarks only |

Not usable without extra privilege: DAMON and eBPF tracing need root. Per-cgroup `io.stat` needs the `io` controller, which is not delegated here **[M]**.

### 2.3 Why PSI alone is not the cost

- A swap-in is counted as a memory stall only if the folio carries the *workingset* flag: `swap_read_folio` calls `psi_memstall_enter` under `folio_test_workingset` **[S]** [page_io.c](https://github.com/torvalds/linux/blob/v7.2/mm/page_io.c).
- File page waits likewise require the folio to be not up to date and workingset: `folio_wait_bit_common` **[S]** [filemap.c](https://github.com/torvalds/linux/blob/v7.2/mm/filemap.c).
- A refaulted folio regains the flag only if it had it when evicted (`workingset_refault`, `lru_gen_refault`) **[S]** [workingset.c](https://github.com/torvalds/linux/blob/v7.2/mm/workingset.c).
- Idle pages that proactive reclaim takes often never had it **[A]**. Existing runs with 0 ms return stall beside lost savings are consistent with this **[M]**, but do not prove it.

So PSI is a lower bound on recovery stall. The counters give volume; Phase 0 calibrates time per page.

### 2.6 Phase 0 results (2026-11-29, `probe.py`, 105 trials, raw rows in `probe-results.jsonl`) **[M]**

Throwaway synthetic apps (384 MiB anonymous, file, or mixed) and headless Chromium, trimmed 0, 50 or 100%, then every page read again. "Extra" is return time beyond the untrimmed control. No trial moved disk swap.

| Question | Answer |
|---|---|
| Does `pswpin` count zram swap-ins? | Yes: 0.98 of the swapped pages for the anonymous app, 0.94 mixed. Chromium 0.49 (its test did not reread everything swapped) |
| How much of the extra delay does PSI record? | Median 11% (anonymous, file), 9% (mixed), 1% (Chromium); under 1 ms in 19 of 70 trimmed returns |
| Do repeatedly used ("hot") pages change that? | No clear difference |
| Does `workingset_refault_file` count file refills? | After a 50% trim yes; after a full trim only 8 192 of 98 304 pages. Cause not confirmed (shadow entries probably reclaimed with the rest). Cache regrowth is used as well |
| PSI during our reclaim? | None for the controller's group; at most 7 ms in the Chromium group |
| Does `pgsteal_proactive` move without our write? | No (0 in every control) |
| Cost per page | swap 0.0125 ms, file 0.0141 ms; split halves agree within 4% and 11% |
| Gate (predicted / measured within 2×) | Pass: mixed 1.16, Chromium 0.73 |
| Delay of a full trim | about 1.2 to 1.5 s extra; half trim about 0.5 to 0.8 s |

### 2.4 Reclaim behaviour

- `memory.reclaim` runs `user_proactive_reclaim` → `try_to_free_mem_cgroup_pages` with `MEMCG_RECLAIM_PROACTIVE`. It may over- or under-reclaim; `-EAGAIN` means less than requested; a pending signal ends the loop; `swappiness=0-200|max` is accepted **[S]** [vmscan.c](https://github.com/torvalds/linux/blob/v7.2/mm/vmscan.c), [cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html).
- Neither the `memory_reclaim` handler nor those two functions calls `psi_memstall_enter` **[S]**. Whether any deeper function records a stall is **[A]**.
- Swap-in on a synchronous device takes `swapin_sync` (no readahead) in `do_swap_page`, and zram sets `BLK_FEAT_SYNCHRONOUS` **[S]** [zram_drv.c](https://github.com/torvalds/linux/blob/v7.2/drivers/block/zram/zram_drv.c).
- `memory.high` is a throttle on the running app **[S]**, so it is not used.

Source citations were rechecked against the `v7.2` tag (`do_swap_page`, the zram flag and the reclaim functions only through a fetched summary); the documentation pages are the current ones.

### 2.5 Compatibility

Required: cgroup v2 with the memory controller delegated, `memory.reclaim`, apps in their own `app.slice` scopes (Omarchy launches them so **[M]**; terminals' children share the terminal's scope). Adaptive mode further needs `pswpin` and the refault keys in `memory.stat`; PSI is optional (`cgroup.pressure=0` or no `CONFIG_PSI` removes it). Each is probed at runtime, never inferred from the kernel version.

## 3. Target architecture

One process, stdlib only, in `app_sleep.py`. Split into a second module only if the file becomes hard to follow.

```
Hyprland .socket2.sock ──activewindowv2──┐
                                         ▼
 30 s timer ──► sample ──► should_trim(app, T[app]) ──► safe_to_trim ──► holdout?
                  ▲                    ▲                                  │ no: trim
                  │                    │                         snapshot before/after
        config.toml, state.json        │                                  │
                                       │                                  ▼
                              update(app state, cost) ◄── close ◄── open episode
                                       ▲                                  │ focus returns
                                  attribution ◄── 1 Hz window, ≤ 30 s ◄───┘
                                       │
                         state.json (atomic) + episodes.jsonl
```

### 3.1 Components

| Component | Responsibility |
|---|---|
| Focus events | `select` on `$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock` with the time to the next round as timeout, replacing `time.sleep`. An `activewindowv2` line only triggers a lookup of the focused address; unknown addresses force a `find_apps`. The socket exists **[M]**; event name and address format ([Hyprland IPC](https://wiki.hypr.land/IPC/)) are **[A]** |
| Snapshot | `snapshot(groups)`: group counters summed; PSI `total` taken as the maximum across groups (stalls overlap, so no sum); system context |
| Episode | From trim (or holdout) to the end of the recovery window |
| Attribution | Cost, baseline subtraction, contamination flags |
| Policy | Pure function `update(state, episode, now)` returning new state; testable like `should_trim` |
| Store | Config and state |

### 3.2 Episode lifecycle

`eligible → trimmed | holdout → away → recovering → closed(valid | contaminated | discarded)`

Discard when: the group set changes (crash, restart, new scope), the app exits, the controller restarts or clears state, focus arrives during the trim itself (flag `interrupted`, logged, not learned from), or required counters are unreadable. An episode with no return in 24 h closes unvisited and counts only toward savings.

Association with the app is by executable key plus the exact group set captured at trim. Counters are cumulative per group, so a reused scope name cannot silently continue an episode: a counter that goes backwards discards it.

The controller does not start a new trim while a recovery window is open, so its own reclaim cannot pollute a measurement.

### 3.3 Storage

- `~/.local/state/app-sleep/state.json`: `{"version":1,"apps":{exe:{T,E,n,exp,cheap,at_max,eligible,baseline[≤5],last_decrease,suspended_until,probe}}}`. Written only when an episode closes: temp file, then `os.replace`. Times are wall clock, since monotonic time resets at boot.
- `episodes.jsonl` beside it: one row per closed episode; at 1 MiB rename to `.1`. A busy day is a few hundred rows.
- Per-second window samples stay in memory.

### 3.4 Configuration and override

`~/.config/app-sleep/config.toml`, read with `tomllib`, reread when its mtime changes:

```toml
adaptive = false        # false: today's behaviour exactly
holdout_every = 5       # 0 turns holdouts off

[apps."code"]           # executable name or full path
idle_s = 900            # fixed threshold, never adapted

[apps."firefox"]
never = true
```

Disable everything: `systemctl --user disable --now app-sleep.service`. Reset learning: delete `state.json`.

### 3.5 Failure handling

| Condition | Behaviour |
|---|---|
| No config | Defaults |
| Invalid config | Report once, keep last good config; at start-up, run dry |
| Corrupt or unknown-version state | Rename aside, start fresh |
| Cannot write state | Log once, continue in memory |
| No event socket, or it closes | Poll as today; recovery windows are marked `late_start` and not learned from |
| No PSI | Cost from counters only |
| Missing swap or refault keys | Adaptive off, fixed behaviour |
| No `memory.reclaim` | Existing error path |
| App crash or restart | Episode discarded; learned state kept per executable |
| Compositor restart | Existing exit after `MAX_FAILURES`; systemd restarts |

### 3.6 Overhead

Today: about 0.15-0.3% of one core and 15-21 MB peak memory **[M]** (service journal). Added: event reads on focus changes, a few small file reads per second for at most 30 s per return, one state write per episode. No `smaps_rollup`, no continuous high-rate polling. The budget is enforced in the [benchmarks](adaptive-sleep-benchmarks.md).

## 4. Technical limitations and alternatives

- No kernel metric gives "delay this app's user felt". Cost is an estimate.
- Zram and disk swap-ins are indistinguishable per group; system disk-swap movement is only a flag.
- Refills can happen long after the 30 s window, when the user reaches another tab or file.
- Idle time changes how often a trim precedes a return far more than how much one return costs.

| Alternative | Why not first |
|---|---|
| PSI only | Undercounts (2.3) |
| `delayacct`/taskstats per task | Needs extra privilege and per-thread collection **[A]** |
| eBPF, DAMON | Root, more code and dependencies |
| `memory.high` | Throttles the running app |
| Partial reclaim, `swappiness=` | Real lever on per-return cost; Phase 5, after measurements exist |
| PSI triggers (windows a multiple of 2 s when unprivileged **[S]**) | Useful to react to pressure; not needed to measure a known window |
