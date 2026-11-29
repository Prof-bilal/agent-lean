# Adaptive Sleep: measurement and algorithm

Implemented in `adaptive.py`. Numbers marked *provisional* are starting guesses that real use must confirm or replace; Phase 0 measured only the per-page costs. See [architecture](adaptive-sleep-architecture.md) for the evidence behind the metrics.

## 1. Measurement

### 1.1 Snapshots

| When | Per group | System |
|---|---|---|
| Before trim | `memory.current`, `memory.swap.current`, `memory.stat` counters, PSI totals | memory PSI, `vmstat` swap counters, `mm_stat`, disk-swap used |
| After trim | same | same |
| Each 30 s round while away | size, swap, counters | none |
| Focus (t0), then every 1 s | counters, PSI totals, size | memory, CPU, IO PSI; disk-swap used |

File refills are also read from cache regrowth because the refault counter misses most of them after a full trim ([results](adaptive-sleep-architecture.md)). Regrowth includes newly read files; the holdout baseline absorbs the usual amount.

Counters: `pswpin`, `workingset_refault_anon`, `workingset_refault_file`, `pgmajfault`, `pgsteal_kswapd`, `pgsteal_direct`. All values are used as differences.

### 1.2 Recovery window

Starts at focus, ends after 30 s or when focus leaves, whichever is first (*provisional*). Outside it, nothing extra is sampled. A window shorter than 5 s that looks cheap is discarded (too little was touched to prove anything); a short expensive one is kept.

**Settle time:** the first second at which the refill rate over the previous 3 s is below 1 MiB/s. If never reached, record 30 s and `censored=true`. Refill pages = `pswpin + file_pages`.

**Background refill:** the same difference from after-trim to t0. High values mean the app woke itself and the trim saved little. Logged and used in benchmarks, not in v1 policy.

## 2. Recovery cost

```
psi_ms    = max over groups of Δ memory.pressure some total / 1000
file_pages = max(Δworkingset_refault_file, Δ(file − shmem) / 4096, 0)
refill_ms = Δpswpin × k_swap + file_pages × k_file
raw_ms    = max(psi_ms, refill_ms)
cost_ms   = max(0, raw_ms − baseline_ms)
```

- `max`, not a sum: the PSI time and the per-page estimate cover overlapping work.
- `psi_ms` catches stalls the model misses; `refill_ms` covers the refills PSI does not count.
- `pswpin` rather than `refault_anon` for anonymous pages, because it counts pages actually read. Both are logged.
- `full` is recorded and used for diagnosis only.
- `k_swap`, `k_file` (ms per 4 KiB page) are measured once per machine in Phase 0 and stored as constants. File cost includes readahead effects, so it is an effective value. **Without a calibration the adaptive mode stays off.**

### 2.1 Baseline from holdouts

An app faults pages when you return to it even if never trimmed. Eligible occasions 1, 6, 11, … per app (`holdout_every = 5`) are *not* trimmed; the return is measured identically. `baseline_ms` = median `raw_ms` of the last 5 valid holdouts, 0 if none. Holdouts never change the threshold. They also provide an in-use A/B comparison.

### 2.2 Separating system-wide noise

| Flag | Condition (*provisional*) |
|---|---|
| `system_pressure` | system memory PSI `full` grew by more than 5% of the window |
| `reclaimed_again` | group `pgsteal_kswapd + pgsteal_direct` grew by more than 2560 pages (10 MiB) |
| `disk_swap` | disk-swap usage changed during the window |
| `interrupted` | focus arrived during the trim |
| `late_start` | return found by polling rather than an event |

`interrupted` and `late_start` are never learned from. Any other flag makes the episode *contaminated*: noise can only add stall, so a contaminated **cheap** result is kept as an upper bound, and a contaminated neutral or expensive result is discarded. Holdouts with any flag are not added to the baseline.

This filtering is heuristic. It cannot prove that a stall belongs to the app.

## 3. Threshold policy

### 3.1 Parameters

| Name | v1 value | Note |
|---|---|---|
| `T0` initial | 300 s | today's rule |
| `Tmin` | 300 s | 150 s only after the sample window follows the threshold (below) |
| `Tmax` | 3600 s | |
| `HI` / `LO` | 500 / 150 ms | *provisional*; the gap is the hysteresis band |
| `alpha` | 0.3 | EWMA weight of the newest cost |
| Spike cap | 4 × `HI` | limits how long one outlier dominates |
| Raise factor | × 1.5 | fast to protect the user |
| Lower step | − 30 s, at most hourly | slow to reclaim savings |
| Quick return | < 120 s after trim | |
| Suspend | 3 expensive in a row at `Tmax` → 24 h | then one probe |
| Minimum history | 3 valid episodes before lowering | raising is always allowed |

To go below 300 s: `need = min(HISTORY, T // INTERVAL_S)`; `should_trim` requires `samples >= need` and takes peaks over the last `need` samples. At 150 s that is 5 samples.

### 3.2 Pseudocode

```
eligible(app, st, now):
    if config[app].never:                     return NO
    if config[app].idle_s:                    T = config[app].idle_s
    elif not adaptive:                        T = 300
    else:
        if st.suspended_until > now:          return NO
        T = st.T
    return should_trim(app, T)                # all existing guards still apply

on_eligible(app, st):                         # after safe_to_trim
    if adaptive and holdout_every and st.eligible % holdout_every == 0:
        open episode(holdout)
    else:
        trim; open episode(trimmed)
    st.eligible += 1

update(st, ep, now):                          # pure; config overrides skip it
    if ep.holdout:
        if no flags: push ep.raw_ms to st.baseline (keep 5)
        return
    if ep.interrupted or ep.late_start:       return
    c = min(max(0, ep.raw_ms - median(st.baseline or [0])), 4*HI)
    expensive = c > HI or (ep.away_s < 120 and c > LO)
    cheap     = not expensive and c < LO
    if ep.flags and not cheap:                return
    if ep.window_s < 5 and cheap:             return

    st.n += 1
    st.E = c if st.n == 1 else alpha*c + (1-alpha)*st.E

    if st.probe:                              # first result after a suspension
        st.probe = false
        if expensive: st.suspended_until = now + 24h; st.probe = true; return

    if expensive:
        st.exp += 1; st.cheap = 0
        if st.T == Tmax:
            st.at_max += 1
            if st.at_max >= 3:
                st.suspended_until = now + 24h; st.probe = true; st.at_max = 0
        elif st.exp >= 2 or st.E > HI:
            st.T = min(Tmax, int(st.T * 1.5))
    elif cheap:
        st.cheap += 1; st.exp = 0; st.at_max = 0
        if st.n >= 3 and st.cheap >= 3 and st.E < LO and now - st.last_decrease >= 1h:
            st.T = max(Tmin, st.T - 30); st.cheap = 0; st.last_decrease = now
    else:
        st.exp = 0; st.cheap = 0; st.at_max = 0
```

A threshold changes at most once per episode. The existing one-trim-per-unused-period rule stays and also applies to holdouts.

### 3.3 Why this does not oscillate

Raising needs evidence above `HI`; lowering needs three results below `LO`, an average below `LO` and an hour since the last decrease; the band between does nothing. Raises are multiplicative, decreases small and additive.

## 4. Worked examples

Costs are invented to show the arithmetic.

**A. An expensive app that becomes cheap** (start `T`=300)

| # | cost | E | streak | T after | reason |
|---|---|---|---|---|---|
| 1 | 900 | 900 | exp 1 | 450 | `E > HI` |
| 2 | 800 | 870 | exp 2 | 675 | two in a row |
| 3 | 100 | 639 | cheap 1 | 675 | |
| 4 | 80 | 471 | cheap 2 | 675 | |
| 5 | 60 | 348 | cheap 3 | 675 | `E` still ≥ `LO` |
| 6 | 50 | 259 | cheap 4 | 675 | |
| 7 | 50 | 196 | cheap 5 | 675 | |
| 8 | 50 | 152 | cheap 6 | 675 | |
| 9 | 50 | 122 | cheap 7 | 645 | all conditions met |

**B. Always expensive:** `T` goes 300 → 450 → 675 → 1012 → 1518 → 2277 → 3415 → 3600. Three more expensive returns at 3600 suspend the app for 24 h; one probe follows.

**C. Noise:** raw 2000 ms with `system_pressure`: discarded, nothing changes. Raw 60 ms with the same flag: kept as cheap.

**D. Baseline:** holdouts read 70, 90, 80 ms, so baseline is 80. A trimmed return of 600 ms costs 520: expensive.

**E. Estimate:** with an illustrative `k_swap` = 0.005 ms, `k_file` = 0.05 ms, refilling 60 000 swap pages (234 MiB) and 2 000 file pages gives 300 + 100 = 400 ms; PSI shows 40 ms; `raw_ms` = 400.

## 5. Known weaknesses

- Cost per return depends little on `T`. `T` mainly reduces how many trims are followed by a return; for an app whose every return is expensive, the end state is suspension. Reducing cost per return needs partial reclaim (Phase 5).
- Expensive episodes are rare to observe for apps visited seldom; they stay at `T0`.
- Refills after the window are not charged.
- One threshold per executable, no time-of-day model.

**No machine learning:** a handful of noisy samples per app per day, one output variable, and a need to explain every decision. The rule above can be replayed from `episodes.jsonl`; revisit only if replay shows it making systematically wrong choices that no parameter fixes.
