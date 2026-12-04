"""Paired live overlay / isolated Chromium benchmark for search and reading."""
import json
import os
from pathlib import Path
import re
import statistics as st
import subprocess as sp
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
import probe

PROC = Path("/proc")
PLUGIN = "agentlean.web-search"
URLS = {
    "search": "https://mwmbl.org/search?q=linux+zram",
    "read": "https://docs.kernel.org/admin-guide/blockdev/zram.html",
}


def pss(pids):
    result = 0
    for pid in pids:
        try:
            lines = (PROC / str(pid) / "smaps_rollup").read_text().splitlines()
            result += next(int(line.split()[1]) for line in lines if line.startswith("Pss:"))
        except (FileNotFoundError, ProcessLookupError):
            continue
    return round(result / 1024, 2)


def cmd(*argv, **options):
    return sp.check_output(argv, timeout=8, **options)


def native_meter():
    config = Path(os.environ["OMARCHY_PATH"]) / "shell"
    shell = set()
    for path in PROC.iterdir():
        if not path.name.isdecimal() or path.stat().st_uid != os.getuid():
            continue
        try:
            argv = (path / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        if argv and Path(os.fsdecode(argv[0])).name in {"qs", "quickshell", "omarchy-shell"} and any(
            os.fsencode(str(candidate)) in argv for candidate in (config, config / "shell.qml")
        ):
            shell.add(path.name)
    if len(shell) != 1:
        raise RuntimeError(f"Expected one current Omarchy shell, found {len(shell)}")
    pid = shell.pop()

    def measure():
        children = set()
        for task in (PROC / pid / "task").iterdir():
            try:
                children.update((task / "children").read_text().split())
            except (FileNotFoundError, ProcessLookupError):
                continue
        helpers = []
        for child in children:
            try:
                argv = (PROC / child / "cmdline").read_bytes().split(b"\0")
            except (FileNotFoundError, ProcessLookupError):
                continue
            if b"https://api.mwmbl.org/api/v2/search/" in argv or any(
                b"/agentlean-web-search/releases/" in value and value.endswith(b"/helper.py") for value in argv
            ):
                helpers.append(child)
        return pss([pid, *helpers])

    return measure


def samples(meter, count=3):
    out = []
    for _ in range(count):
        out.append(meter())
        time.sleep(.2)
    return out


def measure_action(meter, open_target, ready, baseline):
    observed, done = [], threading.Event()

    def sample():
        while not done.is_set():
            observed.append(meter())
            done.wait(.1)

    sampler = threading.Thread(target=sample)
    start = time.monotonic()
    sampler.start()
    try:
        open_target()
        while not ready():
            if time.monotonic() - start > 12:
                raise RuntimeError("Expected result did not appear")
            time.sleep(.15)
        visible_s = round(time.monotonic() - start, 3)
        steady = samples(meter)
    finally:
        done.set()
        sampler.join()
    return {"baseline": baseline, "steady": steady, "samples": observed,
            "incremental_mib": round(st.median(steady) - st.median(baseline), 2),
            "sampled_peak_incremental_mib": round(max(observed + steady) - st.median(baseline), 2),
            "visible_s": visible_s}


def overlay_present():
    return b'"agentlean-web-search"' in cmd("hyprctl", "layers", "-j")


def native(task, meter):
    if overlay_present():
        raise RuntimeError("Close any existing Web Search panel before benchmarking.")
    screen = next(monitor for monitor in json.loads(cmd("hyprctl", "monitors", "-j")) if monitor["focused"])
    width, height = [min(limit, int(screen[key] / screen["scale"]) - 32)
                     for key, limit in (("width", 760), ("height", 600))]
    x = screen["x"] + (int(screen["width"] / screen["scale"]) - width) // 2
    y = screen["y"] + (int(screen["height"] / screen["scale"]) - height) // 2

    def open_target():
        cmd("gtk-launch", "agentlean-web-search")
        for _ in range(30):
            if overlay_present():
                break
            time.sleep(.07)
        else:
            raise RuntimeError("Overlay did not open")
        time.sleep(.12)
        if task == "search":
            cmd("wtype", "linux zram", "-k", "Return")
        else:
            cmd("wtype", URLS[task], "-M", "alt", "-k", "r", "-m", "alt")

    def ready():
        if not overlay_present():
            return False
        shot = cmd("grim", "-g", f"{x},{y} {width}x{height}", "-")
        screen_text = cmd("tesseract", "stdin", "stdout", "--psm", "6", input=shot,
                          stderr=sp.DEVNULL, text=False).decode()
        if task == "search":
            return bool(re.search(r"debian wiki|block devices|phoronix|drop swap", screen_text, re.I))
        return "back to results" in screen_text.lower() and "zram" in screen_text.lower()

    baseline = samples(meter)
    try:
        return measure_action(meter, open_target, ready, baseline)
    finally:
        if overlay_present():
            cmd("omarchy-shell", "shell", "hide", PLUGIN)


def browser(task, work, rep, record):
    start = time.monotonic()
    group, call, close = probe.launch_chromium(f"web-v1-{os.getpid()}-{task}-{rep}", work)
    proc_file = Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.procs"
    meter = lambda: pss(proc_file.read_text().split())
    try:
        def navigate():
            nonlocal session, target
            target = call("Target.createTarget", url="about:blank")["targetId"]
            session = call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
            call("Network.enable", session)
            call("Network.setCacheDisabled", session, cacheDisabled=True)
            call("Page.navigate", session, url=URLS[task])

        def ready():
            expression = (
                "Array.from(document.links).some(a => a.hostname && a.hostname !== location.hostname "
                "&& /debian wiki|block devices|phoronix|drop swap/i.test(a.textContent))"
                if task == "search" else "/Compressed RAM-based block devices/i.test(document.title) "
                "&& document.body?.innerText.includes('Introduction')"
            )
            return call("Runtime.evaluate", session, expression=expression)["result"].get("value", False)

        session = target = None
        startup = time.monotonic() - start
        cold = measure_action(meter, navigate, ready, [0, 0, 0])
        cold["visible_s"] = round(cold["visible_s"] + startup, 3)
        record(task, rep, "cold", cold)
        # The initial blank plus two light pages make a controlled three-tab session.
        call("Target.closeTarget", targetId=target)
        for index in range(2):
            call("Target.createTarget", url=f"data:text/html,<title>Warm {index}</title><p>Background tab</p>")
        time.sleep(1)
        warm = measure_action(meter, navigate, ready, samples(meter))
        record(task, rep, "warm", warm)
    finally:
        close()


def main(destination, runs):
    if overlay_present():
        raise RuntimeError("Close the existing panel before starting the benchmark.")
    meter = native_meter()
    rows = {}
    with Path(destination).open("x") as output, tempfile.TemporaryDirectory(prefix="web-v1-bench-") as directory:
        def write(row):
            print(json.dumps(row), file=output, flush=True)

        write({"kernel": os.uname().release, "chromium": cmd("chromium", "--version", text=True).strip(),
               "quickshell": cmd("quickshell", "--version", text=True).strip(), "runs": runs})

        def record(task, rep, arm, outcome):
            data = {"task": task, "rep": rep, "arm": arm, **outcome}
            rows[task, rep, arm] = data
            write(data)
            print(task, rep + 1, arm, outcome["incremental_mib"], flush=True)

        for rep in range(runs):
            for task in URLS:
                arms = ("native", "browser") if rep % 2 == 0 else ("browser", "native")
                for arm in arms:
                    try:
                        if arm == "native":
                            record(task, rep, arm, native(task, meter))
                        else:
                            browser(task, Path(directory), rep, record)
                    except (RuntimeError, OSError, sp.SubprocessError) as error:
                        # Do not log an exception that might include screenshot bytes or other desktop output.
                        write({"task": task, "rep": rep, "arm": arm, "error": type(error).__name__})
                        print(task, rep + 1, arm, str(error) if isinstance(error, RuntimeError) else type(error).__name__, flush=True)
                time.sleep(1.1)

        noise = max([8, *(max(row["baseline"]) - min(row["baseline"]) for row in rows.values())])
        for task in URLS:
            for arm in ("cold", "warm"):
                pairs = [(rows[task, rep, arm], rows[task, rep, "native"]) for rep in range(runs)
                         if (task, rep, arm) in rows and (task, rep, "native") in rows]
                saved = [round(browser["incremental_mib"] - native["incremental_mib"], 2) for browser, native in pairs]
                summary = {"task": task, "compare": arm, "paired_savings_mib": saved, "noise_mib": round(noise, 2)}
                if saved:
                    summary.update(median_savings_mib=st.median(saved),
                                   chromium_median_mib=st.median(browser["incremental_mib"] for browser, _ in pairs),
                                   native_median_mib=st.median(native["incremental_mib"] for _, native in pairs))
                write(summary)
                print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5)
