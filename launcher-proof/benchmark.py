"""Run the isolated proof on Linux. Uses public Mwmbl queries and throwaway Chromium scopes."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "desktop"))
import probe

QUERIES = [
    "linux zram", "python list comprehension", "capital of Australia", "what is photosynthesis",
    "MDN Array map", "Arch Linux install guide", "GitHub login", "weather Lahore today",
    "Lahore to Karachi flights", "latest Linux kernel release",
]


def pss(pids):
    total = 0
    for pid in pids:
        try:
            for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
                if line.startswith("Pss:"):
                    total += int(line.split()[1])
        except (FileNotFoundError, ProcessLookupError):
            continue
    return round(total / 1024, 2)


def native(work):
    env = dict(os.environ, XDG_RUNTIME_DIR=str(work), QT_QPA_PLATFORM="offscreen",
               QT_QUICK_BACKEND="software", SEARCH_PROOF_LIVE="1")
    env.pop("WAYLAND_DISPLAY", None)
    base = ["quickshell", "-p", str(HERE / "shell.qml")]

    def ipc(*args):
        return sp.check_output(["quickshell", "ipc", *base[1:], "call", "search-proof", *args],
                               env=env, stderr=sp.DEVNULL, text=True, timeout=3).strip()

    with sp.Popen(base, env=env, stdout=sys.stderr) as shell:
        try:
            for _ in range(30):
                try:
                    ipc("hide")
                    break
                except sp.CalledProcessError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Quickshell IPC did not start")
            print(json.dumps({"native_idle_mib": pss([shell.pid])}), flush=True)
            for query in (QUERIES[:1] if "--smoke" in sys.argv else QUERIES):
                start = time.monotonic()
                ipc("lookup", query)
                peak = 0
                while True:
                    children = Path(f"/proc/{shell.pid}/task/{shell.pid}/children").read_text().split()
                    peak = max(peak, pss([shell.pid, *children]))
                    result = json.loads(ipc("result"))
                    if not result["pending"]:
                        break
                    if time.monotonic() - start > 6:
                        raise RuntimeError("Lookup failed to finish")
                    time.sleep(.04)
                print(json.dumps({"query": query, "seconds": round(time.monotonic() - start, 3),
                                  "sampled_peak_mib": max(peak, pss([shell.pid])), **result}), flush=True)
                time.sleep(1.05)
            assert "QtWebEngine" not in Path(f"/proc/{shell.pid}/maps").read_text()
        finally:
            shell.terminate()


def browser(work):
    query = urlencode({"q": QUERIES[0]})
    for run in range(3):
        start = time.monotonic()
        group, call, close = probe.launch_chromium(f"search-proof-{os.getpid()}-{run}", work)
        try:
            target = call("Target.createTarget", url=f"https://mwmbl.org/search?{query}")["targetId"]
            session = call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
            while time.monotonic() - start < 12:
                found = call("Runtime.evaluate", session, expression=
                             "Array.from(document.links).some(a => a.hostname && a.hostname !== location.hostname "
                             "&& /zram|swap/i.test(a.textContent))")["result"].get("value")
                if found:
                    break
                time.sleep(.1)
            pids = (Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.procs").read_text().split()
            print(json.dumps({"chromium_run": run + 1, "results_visible": bool(found),
                              "seconds": round(time.monotonic() - start, 3), "pss_mib": pss(pids)}), flush=True)
        finally:
            close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="search-proof-") as temp:
        work = Path(temp)
        if sys.argv[1:] != ["--browser-only"]:
            native(work)
        if "--smoke" not in sys.argv:
            browser(work)
