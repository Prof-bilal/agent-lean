"""Sample a desktop workload from a terminal. Press Enter to stop."""
import json
from pathlib import Path
import selectors
import statistics
import sys
import time

PROC = Path("/proc")


def workload_kib():
    total = 0
    for pid in PROC.iterdir():
        if not pid.name.isdecimal():
            continue
        try:
            name = (pid / "comm").read_text().strip()
            argv = (pid / "cmdline").read_bytes().split(b"\0")
            shell = any(arg.endswith((b"/shell", b"/shell/shell.qml")) for arg in argv)
            helper = any(b"/agentlean-web-search/" in arg and arg.endswith(b"/helper.py") for arg in argv)
            search = name == "curl" and b"https://api.mwmbl.org/api/v2/search/" in argv
            if (name in {"chromium", "mpv", "evince", "evinced"} or search
                    or (name.startswith(("quickshell", "omarchy-shell")) and shell) or helper):
                stat = (pid / "smaps_rollup").read_text()
                total += next(int(line.split()[1]) for line in stat.splitlines() if line.startswith("Pss:"))
        except (OSError, StopIteration):
            continue
    return total


def full_stall_us():
    return next(int(row.rsplit("=", 1)[1]) for row in (PROC / "pressure/memory").read_text().splitlines()
                if row.startswith("full "))


def main(label):
    start = time.monotonic()
    pressure = full_stall_us()
    samples = []
    print("Recording search, browser, reader, and media processes. Press Enter to stop.", file=sys.stderr)
    with selectors.DefaultSelector() as selector:
        selector.register(sys.stdin, selectors.EVENT_READ)
        while True:
            samples.append(workload_kib())
            if selector.select(timeout=0.5):
                sys.stdin.readline()
                break
    print(json.dumps({"label": label, "samples": len(samples),
                      "seconds": round(time.monotonic() - start, 2),
                      "mean_pss_mib": round(statistics.mean(samples) / 1024, 2),
                      "peak_pss_mib": round(max(samples) / 1024, 2),
                      "full_memory_stall_ms": round((full_stall_us() - pressure) / 1000, 2)}))


if __name__ == "__main__":
    main(sys.argv[1])
