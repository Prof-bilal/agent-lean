"""Measure what returning to a trimmed app costs, and learn each app's idle threshold from it.

Design: docs/adaptive-sleep-algorithm.md
"""
import json
import os
import statistics
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path("/sys/fs/cgroup")
STATE_DIR = Path.home() / ".local/state/app-sleep"
CONFIG = Path.home() / ".config/app-sleep/config.toml"

# Policy (seconds, milliseconds). HI and LO are provisional.
T0, TMAX, FLOOR = 300, 3600, 150
HI, LO, ALPHA = 500, 150, 0.3
RAISE, LOWER = 1.5, 30
QUICK_S, COOLDOWN_S, SUSPEND_S = 120, 3600, 24 * 3600
# Measurement
WINDOW_S, MIN_WINDOW_S, UNVISITED_S = 30, 5, 24 * 3600
SETTLE_PAGES = 768  # under 1 MiB/s over 3 s
NOISE_RECLAIM_PAGES, NOISE_FULL_SHARE = 2560, 0.05
LOG_LIMIT = 1 << 20

COUNTERS = ("pswpin", "workingset_refault_anon", "workingset_refault_file", "pgmajfault",
            "pgsteal_kswapd", "pgsteal_direct")


# --- configuration -----------------------------------------------------------------------------------------------

DEFAULTS = {"adaptive": False, "holdout_every": 5, "min_idle_s": 300, "apps": {},
            "chunk_mb": 0, "reclaim_fraction": 1.0}


def parse_config(text):
    """Validated settings; raises ValueError on anything unexpected, so a typo never silently unprotects an app."""
    data = tomllib.loads(text)
    unknown = set(data) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown setting: {', '.join(sorted(unknown))}")
    config = {**DEFAULTS, **data}

    def check(ok, what):
        if not ok:
            raise ValueError(f"invalid {what}")

    whole = lambda v, low, high: type(v) is int and low <= v <= high
    check(type(config["adaptive"]) is bool, "adaptive")
    check(whole(config["holdout_every"], 0, 1000), "holdout_every")
    check(whole(config["min_idle_s"], FLOOR, T0), "min_idle_s")
    check(whole(config["chunk_mb"], 0, 4096), "chunk_mb")
    fraction = config["reclaim_fraction"]
    check(type(fraction) in (int, float) and 0.1 <= fraction <= 1, "reclaim_fraction")
    check(isinstance(config["apps"], dict), "apps")
    for name, app in config["apps"].items():
        check(isinstance(app, dict) and not set(app) - {"never", "idle_s"}, f"apps.{name}")
        check(type(app.get("never", False)) is bool, f"apps.{name}.never")
        check("idle_s" not in app or whole(app["idle_s"], FLOOR, 7 * 24 * 3600), f"apps.{name}.idle_s")
    return config


def app_config(config, exe):
    return config["apps"].get(exe) or config["apps"].get(Path(exe).name) or {}


# --- measurement -------------------------------------------------------------------------------------------------

def psi_ms(path):
    """{'some': ms, 'full': ms} from a pressure file, or None where PSI is off."""
    try:
        return {line.split()[0]: int(line.rsplit("total=", 1)[1]) / 1000 for line in path.read_text().splitlines()}
    except (OSError, ValueError, IndexError):
        return None


def disk_swap_kb():
    rows = [line.split() for line in Path("/proc/swaps").read_text().splitlines()[1:]]
    return sum(int(r[3]) for r in rows if "zram" not in r[0])


def snapshot(groups):
    """Counters summed over an app's groups. Raises OSError or KeyError if they cannot all be read."""
    total = dict.fromkeys((*COUNTERS, "file", "shmem", "current", "swap"), 0)
    pressure = {}
    for group in groups:
        d = ROOT / group.lstrip("/")
        stat = dict(line.split() for line in (d / "memory.stat").read_text().splitlines())
        for key in (*COUNTERS, "file", "shmem"):
            total[key] += int(stat[key])
        total["current"] += int((d / "memory.current").read_text())
        total["swap"] += int((d / "memory.swap.current").read_text())
        pressure[group] = psi_ms(d / "memory.pressure")
    system = psi_ms(Path("/proc/pressure/memory"))
    return {**total, "psi": pressure, "system_full": system["full"] if system else None,
            "disk_swap_kb": disk_swap_kb()}


def refill(before, after):
    """(swap pages, file pages) brought back between two snapshots; None if a counter went backwards."""
    if any(after[k] < before[k] for k in COUNTERS):
        return None
    # The file refault counter misses most refills after a full trim (Phase 0), so cache regrowth counts too.
    regrown = (after["file"] - after["shmem"] - before["file"] + before["shmem"]) / 4096
    return (after["pswpin"] - before["pswpin"],
            round(max(after["workingset_refault_file"] - before["workingset_refault_file"], regrown, 0)))


def stall_ms(before, after):
    """Largest per-group stall (stalls in different groups overlap, so they are not added); None without PSI."""
    deltas = [after["psi"][g]["some"] - before["psi"][g]["some"]
              for g in after["psi"] if after["psi"][g] and before["psi"].get(g)]
    return max(deltas) if deltas else None


def settle_s(samples):
    """First second at which refilling over the previous 3 s was slow; None if it never was.

    samples: [(seconds since focus, pages brought back so far)]
    """
    for t, pages in samples:
        earlier = [p for u, p in samples if u <= t - 3]
        if t >= 3 and earlier and pages - earlier[-1] < SETTLE_PAGES:
            return round(t, 1)


def measure(episode, end, now, calibration):
    """The log row for a finished recovery window."""
    start = episode["t0"]
    back, away_pages = refill(start, end), refill(episode["after"], start)
    if back is None or away_pages is None:
        return None
    window = now - episode["focus_at"]
    stall = stall_ms(start, end)
    raw = None
    if calibration:
        estimate = back[0] * calibration["k_swap"] + back[1] * calibration["k_file"]
        raw = round(max(stall or 0, estimate), 1)
    flags = []
    if start["system_full"] is not None and end["system_full"] - start["system_full"] > NOISE_FULL_SHARE * window * 1000:
        flags.append("system_pressure")
    if (end["pgsteal_kswapd"] + end["pgsteal_direct"] - start["pgsteal_kswapd"] - start["pgsteal_direct"]
            > NOISE_RECLAIM_PAGES):
        flags.append("reclaimed_again")
    if end["disk_swap_kb"] != start["disk_swap_kb"]:
        flags.append("disk_swap")
    settled = settle_s(episode["samples"])
    return {"away_s": round(episode["focus_at"] - episode["opened"], 1), "window_s": round(window, 1),
            "psi_ms": None if stall is None else round(stall, 1), "pswpin": back[0], "file_pages": back[1],
            "background_pages": sum(away_pages), "raw_ms": raw, "flags": flags, "settle_s": settled,
            "censored": settled is None,
            "reclaimed_mb": max(0, episode["before"]["current"] - episode["after"]["current"]) >> 20}


class Recorder:
    """Episodes from a trim (or holdout) to the end of the recovery window after the next return."""

    def __init__(self, close, calibration=None, take=snapshot):
        self.episodes, self.close, self.calibration, self.take = {}, close, calibration, take

    def open(self, exe, groups, now, before, after, **facts):
        self.episodes[exe] = {"groups": set(groups), "opened": now, "before": before, "after": after,
                              "focus_at": None, **facts}

    def recovering(self):
        return any(e["focus_at"] is not None for e in self.episodes.values())

    def finish(self, exe, outcome, row=None):
        e = self.episodes.pop(exe)
        keep = {k: e[k] for k in ("holdout", "interrupted", "late_start", "idle_limit") if k in e}
        self.close(exe, {"app": exe, "outcome": outcome, **keep, **(row or {})})

    def observe(self, apps):
        """apps: {exe: groups} seen now. A changed or vanished app cannot be compared with its snapshot."""
        for exe, e in list(self.episodes.items()):
            if apps.get(exe) != e["groups"]:
                self.finish(exe, "discarded: app changed")

    def focus(self, used, now, late):
        """used: executables focused now."""
        for exe, e in list(self.episodes.items()):
            if exe in used and e["focus_at"] is None:
                try:
                    e.update(t0=self.take(e["groups"]), focus_at=now, late_start=late, samples=[(0.0, 0)])
                except (OSError, KeyError, ValueError):
                    self.finish(exe, "discarded: unreadable")
            elif exe not in used and e["focus_at"] is not None:
                self.sample(exe, now, end=True)

    def sample(self, exe, now, end=False):
        e = self.episodes[exe]
        try:
            latest = self.take(e["groups"])
        except (OSError, KeyError, ValueError):
            return self.finish(exe, "discarded: unreadable")
        pages = refill(e["t0"], latest)
        if pages is None:
            return self.finish(exe, "discarded: counter reset")
        e["samples"].append((now - e["focus_at"], sum(pages)))
        if end or now - e["focus_at"] >= WINDOW_S:
            row = measure(e, latest, now, self.calibration)
            self.finish(exe, "closed" if row else "discarded: counter reset", row)

    def tick(self, now):
        for exe, e in list(self.episodes.items()):
            if e["focus_at"] is not None:
                if now - e["samples"][-1][0] - e["focus_at"] >= 0.9:  # about once a second
                    self.sample(exe, now)
            elif now - e["opened"] > UNVISITED_S:
                self.finish(exe, "unvisited")

    def clear(self):
        for exe in list(self.episodes):
            self.finish(exe, "discarded: controller reset")


# --- policy ------------------------------------------------------------------------------------------------------

def new_app():
    return {"T": T0, "E": 0.0, "n": 0, "exp": 0, "cheap": 0, "at_max": 0, "eligible": 0, "baseline": [],
            "last_decrease": 0, "suspended_until": 0, "probe": False}


def update(st, ep, now, tmin=T0):
    """New state for one app after a closed episode. Pure; docs/adaptive-sleep-algorithm.md section 3."""
    st = {**st, "baseline": list(st["baseline"])}
    if ep.get("outcome") != "closed" or ep.get("raw_ms") is None:
        return st
    noisy = bool(ep.get("flags"))
    late = ep.get("interrupted") or ep.get("late_start")
    if ep.get("holdout"):
        if not noisy and not late:
            st["baseline"] = [*st["baseline"], ep["raw_ms"]][-5:]
        return st
    if late:
        return st
    cost = min(max(0, ep["raw_ms"] - statistics.median(st["baseline"] or [0])), 4 * HI)
    expensive = cost > HI or (ep["away_s"] < QUICK_S and cost > LO)
    cheap = not expensive and cost < LO
    if (noisy and not cheap) or (cheap and ep["window_s"] < MIN_WINDOW_S):
        return st

    st["E"] = cost if st["n"] == 0 else ALPHA * cost + (1 - ALPHA) * st["E"]
    st["n"] += 1
    if st["probe"]:  # first result after a suspension
        st["probe"] = False
        if expensive:
            st.update(suspended_until=now + SUSPEND_S, probe=True)
            return st
    if expensive:
        st["exp"] += 1
        st["cheap"] = 0
        if st["T"] >= TMAX:
            st["at_max"] += 1
            if st["at_max"] >= 3:
                st.update(suspended_until=now + SUSPEND_S, probe=True, at_max=0)
        elif st["exp"] >= 2 or st["E"] > HI:
            st["T"] = min(TMAX, int(st["T"] * RAISE))
    elif cheap:
        st.update(cheap=st["cheap"] + 1, exp=0, at_max=0)
        if (st["n"] >= 3 and st["cheap"] >= 3 and st["E"] < LO and st["T"] > tmin
                and now - st["last_decrease"] >= COOLDOWN_S):
            st.update(T=max(tmin, st["T"] - LOWER), cheap=0, last_decrease=now)
    else:
        st.update(exp=0, cheap=0, at_max=0)
    return st


# --- storage -----------------------------------------------------------------------------------------------------

def load_state():
    path = STATE_DIR / "state.json"
    try:
        data = json.loads(path.read_text())
        assert data["version"] == 1
        return {exe: {**new_app(), **app} for exe, app in data["apps"].items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, AssertionError) as error:
        print(f"unusable {path} ({error!r}); starting fresh", file=sys.stderr, flush=True)
        try:
            path.replace(path.with_suffix(".bad"))
        except OSError:
            pass
        return {}


def save_state(apps):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    temp = STATE_DIR / "state.tmp"
    temp.write_text(json.dumps({"version": 1, "apps": apps}, indent=1))
    os.replace(temp, STATE_DIR / "state.json")


def log_episode(row):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = STATE_DIR / "episodes.jsonl"
    if path.exists() and path.stat().st_size > LOG_LIMIT:
        os.replace(path, path.with_suffix(".jsonl.1"))
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")


def load_calibration():
    try:
        data = json.loads((STATE_DIR / "calibration.json").read_text())
        assert data["gate"] == "pass" and data["k_swap"] > 0 and data["k_file"] > 0
        return data
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        return None


# --- controller --------------------------------------------------------------------------------------------------

class Controller:
    """Ties config, learned state and the recorder to the trim loop.

    Without `adaptive` or --shadow it only observes: thresholds and trims are the fixed rule's.
    """

    def __init__(self, shadow=False):
        self.shadow, self.config, self.mtime, self.broken = shadow, dict(DEFAULTS), None, False
        self.calibration = load_calibration()
        self.apps, self.warned = load_state(), False
        self.recorder = Recorder(self.closed, self.calibration)
        self.reload()

    def reload(self):
        try:
            mtime = CONFIG.stat().st_mtime_ns
        except FileNotFoundError:
            self.config, self.mtime, self.broken = dict(DEFAULTS), None, False
            return
        except OSError:
            return
        if mtime == self.mtime:
            return
        first, self.mtime = self.mtime is None, mtime
        try:
            self.config, self.broken = parse_config(CONFIG.read_text()), False
        except (OSError, ValueError) as error:
            # Keep the last good settings; with none to keep, trim nothing rather than a protected app.
            self.broken = first or self.broken
            print(f"config ignored: {error}" + ("; running dry until it is fixed" if self.broken else ""),
                  file=sys.stderr, flush=True)

    def learning(self):
        wanted = self.shadow or self.config["adaptive"]
        if wanted and not self.calibration and not self.warned:
            print("no calibration (run probe.py --calibrate); using the fixed threshold", file=sys.stderr, flush=True)
            self.warned = True
        return bool(wanted and self.calibration)

    def state(self, exe):
        return self.apps.setdefault(exe, new_app())

    def threshold(self, exe, now=None):
        """Idle seconds needed before trimming this app, or None for "do not trim"."""
        own = app_config(self.config, exe)
        if own.get("never"):
            return None
        if "idle_s" in own:
            return own["idle_s"]
        if not (self.config["adaptive"] and self.learning()):
            return T0
        st = self.apps.get(exe) or new_app()
        if st["suspended_until"] > (now or time.time()):
            return None
        return max(self.config["min_idle_s"], min(TMAX, st["T"]))

    def holdout(self, exe):
        """Should this eligible occasion be left untrimmed to measure the app's baseline?"""
        every = self.config["holdout_every"]
        if not every or not self.learning() or "idle_s" in app_config(self.config, exe):
            return False
        st = self.state(exe)
        st["eligible"] += 1
        return (st["eligible"] - 1) % every == 0

    def closed(self, exe, row):
        row = {"time": time.strftime("%F %T"), **row}
        try:
            if self.learning() and "idle_s" not in app_config(self.config, exe):
                old = self.state(exe)
                new = update(old, row, time.time(), self.config["min_idle_s"])
                row.update(T_before=old["T"], T_after=new["T"], E=round(new["E"], 1),
                           applied=self.config["adaptive"],
                           suspended=new["suspended_until"] > time.time())
                self.apps[exe] = new
                save_state(self.apps)
            log_episode(row)
        except OSError as error:
            print(f"could not save episode: {error}", file=sys.stderr, flush=True)
        print(json.dumps(row), flush=True)


def status():
    apps, now = load_state(), time.time()
    print("calibration:", "ok" if load_calibration() else "missing")
    for exe, st in sorted(apps.items()):
        paused = f" suspended {(st['suspended_until'] - now) / 3600:.1f} h" if st["suspended_until"] > now else ""
        print(f"{Path(exe).name:24} idle {st['T']:>5} s  cost {st['E']:>7.1f} ms  episodes {st['n']}{paused}")


def replay(path):
    """Run the policy over a recorded episodes file and print each threshold change."""
    apps = {}
    for line in Path(path).read_text().splitlines():
        row = json.loads(line)
        old = apps.get(row["app"]) or new_app()
        at = time.mktime(time.strptime(row["time"], "%Y-%m-%d %H:%M:%S"))
        apps[row["app"]] = new = update(old, row, at)
        if new["T"] != old["T"] or new["suspended_until"] != old["suspended_until"]:
            print(row["time"], Path(row["app"]).name, old["T"], "->", new["T"],
                  "suspended" if new["suspended_until"] > at else "")
    return apps


# --- self-test ---------------------------------------------------------------------------------------------------

def selftest():
    import tempfile
    global STATE_DIR, CONFIG
    row = lambda raw, **kw: {"outcome": "closed", "raw_ms": raw, "away_s": 600, "window_s": 30, "flags": [], **kw}

    # Worked example A of the algorithm document.
    st, path = new_app(), []
    for i, cost in enumerate([900, 800, 100, 80, 60, 50, 50, 50, 50]):
        st = update(st, row(cost), 10_000 + i)
        path.append(st["T"])
    assert path == [450, 675, 675, 675, 675, 675, 675, 675, 645], path
    # Example B: always expensive ends suspended, and an expensive probe suspends again.
    st, path = new_app(), []
    for i in range(10):
        st = update(st, row(900), i)
        path.append(st["T"])
    assert path == [450, 675, 1012, 1518, 2277, 3415, 3600, 3600, 3600, 3600], path
    assert st["suspended_until"] == 9 + SUSPEND_S and st["probe"]
    again = update(st, row(900), 100_000)
    assert again["suspended_until"] == 100_000 + SUSPEND_S
    assert not update(st, row(10), 100_000)["probe"]
    # Hourly limit on decreases, never below the minimum.
    st = {**new_app(), "T": 360}
    for t in range(10_000, 10_010):
        st = update(st, row(10), t)
    assert st["T"] == 330, st
    assert update(st, row(10), 20_000)["T"] == 300
    assert update({**st, "T": 300}, row(10), 30_000)["T"] == 300
    # Examples C and D: noise, baseline, and results that must not teach anything.
    fresh = new_app()
    assert update(fresh, row(2000, flags=["system_pressure"]), 1) == fresh
    assert update(fresh, row(60, flags=["system_pressure"]), 1)["cheap"] == 1
    for bad in (row(900, interrupted=True), row(900, late_start=True), row(None), row(10, window_s=2),
                {**row(900), "outcome": "discarded: app changed"}):
        assert update(fresh, bad, 1) == fresh, bad
    st = fresh
    for raw in (70, 90, 80):
        st = update(st, row(raw, holdout=True), 1)
    assert update(st, row(600), 1)["E"] == 520
    assert update(fresh, row(99_999), 1)["E"] == 4 * HI, "spikes are capped"
    assert update(fresh, row(200, away_s=60), 1)["exp"] == 1, "a quick return counts as expensive"

    # Configuration.
    good = parse_config('adaptive = true\n[apps."code"]\nidle_s = 900\n[apps."firefox"]\nnever = true')
    assert app_config(good, "/usr/bin/firefox")["never"] and app_config(good, "/opt/x/code")["idle_s"] == 900
    for text in ("adaptiv = true", "adaptive = 1", '[apps.x]\nnevr = true', "[apps.x]\nidle_s = 5",
                 "reclaim_fraction = 0", "min_idle_s = 10", "apps = 3", "= broken"):
        try:
            parse_config(text)
        except ValueError:
            continue
        raise AssertionError(f"accepted: {text}")

    # Recorder with fake snapshots.
    def snap(pswpin=0, some=0.0, file=0, psi=True):
        return {**dict.fromkeys(COUNTERS, 0), "pswpin": pswpin, "file": file, "shmem": 0, "current": 1 << 30,
                "swap": 0, "psi": {"g": {"some": some, "full": 0.0} if psi else None}, "system_full": 0.0,
                "disk_swap_kb": 0}

    rows, queue = [], []
    cal = {"k_swap": 0.01, "k_file": 0.02}
    rec = Recorder(lambda exe, r: rows.append(r), cal, take=lambda groups: queue.pop(0))
    rec.open("a", {"g"}, 0, snap(), snap(), holdout=False)
    queue += [snap(), snap(pswpin=1000, some=4, file=500 * 4096)]
    rec.focus({"a"}, 100, False)
    rec.focus(set(), 110, False)
    assert rows[-1]["outcome"] == "closed" and rows[-1]["raw_ms"] == 20 and rows[-1]["file_pages"] == 500, rows
    assert rows[-1]["away_s"] == 100 and rows[-1]["window_s"] == 10
    for second, outcome in ((snap(), "discarded: counter reset"), (snap(psi=False, pswpin=200), "closed")):
        rec.open("a", {"g"}, 0, snap(), snap(), holdout=False)
        queue += [snap(pswpin=100), second]
        rec.focus({"a"}, 1, False)
        rec.focus(set(), 9, False)
        assert rows[-1]["outcome"] == outcome, rows[-1]
    assert rows[-1]["psi_ms"] is None
    rec.open("a", {"g"}, 0, snap(), snap(), holdout=False)
    rec.observe({"a": {"other"}})
    assert rows[-1]["outcome"] == "discarded: app changed" and not rec.episodes
    rec.open("a", {"g"}, 0, snap(), snap(), holdout=False)
    rec.tick(UNVISITED_S + 1)
    assert rows[-1]["outcome"] == "unvisited"
    rec.open("a", {"g"}, 0, snap(), snap(), holdout=False)
    queue += [snap()] * (WINDOW_S + 1)
    rec.focus({"a"}, 1000, False)
    for second in range(1, WINDOW_S + 1):
        rec.tick(1000 + second)
    assert rows[-1]["window_s"] == WINDOW_S and rows[-1]["settle_s"] == 3 and not rec.episodes, rows[-1]
    assert settle_s([(0, 0), (1, 9000), (2, 18000), (3, 27000)]) is None

    # Storage and precedence.
    saved = STATE_DIR, CONFIG
    with tempfile.TemporaryDirectory() as tmp:
        STATE_DIR, CONFIG = Path(tmp), Path(tmp) / "config.toml"
        try:
            ctl = Controller()
            assert ctl.threshold("/x/a") == T0 and not ctl.holdout("/x/a")
            (STATE_DIR / "calibration.json").write_text(json.dumps({"gate": "pass", "k_swap": 1, "k_file": 1}))
            save_state({"/x/a": {**new_app(), "T": 900}})
            assert Controller().threshold("/x/a") == T0, "learned values need adaptive = true"
            assert Controller(shadow=True).holdout("/x/a")
            CONFIG.write_text("adaptive = true")
            ctl = Controller()
            assert ctl.threshold("/x/a") == 900
            assert [ctl.holdout("/x/b") for _ in range(6)] == [True, False, False, False, False, True]
            CONFIG.write_text('adaptive = true\n[apps.a]\nnever = true\nidle_s = 600')
            ctl.mtime = 0
            ctl.reload()
            assert ctl.threshold("/x/a") is None
            CONFIG.write_text("nonsense =")
            ctl.mtime = 0
            ctl.reload()
            assert not ctl.broken and ctl.threshold("/x/a") is None, "keeps the last good config"
            assert Controller().broken
            (STATE_DIR / "state.json").write_text("{")
            assert load_state() == {} and (STATE_DIR / "state.bad").exists()
        finally:
            STATE_DIR, CONFIG = saved
