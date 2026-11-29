#!/usr/bin/env python3
"""Check and benchmark ../browser (browser-lean) in a throwaway headless Chromium with real websites.

usage: browser_bench.py --verify          the idle rule really discards, and pinned tabs stay
       browser_bench.py [--runs=5]        memory and return time, "sleep other tabs" against doing nothing
Needs internet. Uses an empty profile; your browser is never touched.
"""
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

import adaptive_bench
import probe

HERE = Path(__file__).resolve().parent
EXTENSION = HERE.parent / "browser"
OUT = HERE / "browser-results.jsonl"
SITES = ["https://www.youtube.com", "https://github.com/Prof-bilal/agent-lean", "https://news.ycombinator.com",
         "https://en.wikipedia.org/wiki/Linux", "https://www.bbc.com", "https://developer.mozilla.org"]
LOAD_S = 30


class Browser:
    def __init__(self, unit, work):
        flags = [f"--load-extension={EXTENSION}", f"--disable-extensions-except={EXTENSION}"]
        self.group, self.call, self.close = probe.launch_chromium(unit, work, flags)
        try:
            for _ in range(100):
                if self.find_worker():
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("the extension did not start")
            self.js("chrome.storage.local.set({paused: true})")
        except BaseException:
            self.close()
            raise

    def find_worker(self):
        """Attach to this extension's service worker (Chromium has built-in ones with the same file name)."""
        for target in self.call("Target.getTargets", filter=[{}])["targetInfos"]:
            if target["type"] != "service_worker" or not target["url"].endswith("/background.js"):
                continue
            self.worker = self.call("Target.attachToTarget", targetId=target["targetId"], flatten=True)["sessionId"]
            if self.js("globalThis.chrome?.runtime?.getManifest?.().name") == "browser-lean" and self.js("typeof run") == "function":
                return True
        return False

    def js(self, expression):
        """Run in the extension's service worker and return the value."""
        reply = self.call("Runtime.evaluate", self.worker, expression=expression, awaitPromise=True,
                          returnByValue=True)
        if "exceptionDetails" in reply:
            raise RuntimeError(reply["exceptionDetails"]["exception"].get("description", "script failed"))
        return reply["result"].get("value")

    def open_sites(self):
        for url in SITES:
            self.js(f"chrome.tabs.create({{url: {json.dumps(url)}, active: true}}).then(t => t.id)")
            time.sleep(4)  # each page gets painted at least once
        time.sleep(LOAD_S)
        self.js("chrome.tabs.query({}).then(t => chrome.tabs.update(t[0].id, {active: true})).then(() => 1)")
        return self.tabs()

    def tabs(self):
        return self.js("chrome.tabs.query({}).then(t => t.map(x => ({id: x.id, windowId: x.windowId, "
                       "active: x.active, discarded: x.discarded, pinned: x.pinned, status: x.status})))")

    def return_ms(self, tab):
        """Switch to a tab and wait until it has finished loading."""
        return self.js(f"""(async () => {{
            const start = performance.now();
            await chrome.tabs.update({tab}, {{active: true}});
            for (;;) {{
                const t = await chrome.tabs.get({tab});
                if (!t.discarded && t.status === 'complete') return performance.now() - start;
                if (performance.now() - start > 60000) return 60000;
                await new Promise(r => setTimeout(r, 50));
            }}
        }})()""")


def verify(work):
    browser = Browser(f"abench-app-browser-{os.getpid()}-verify", work)
    try:
        tabs = browser.open_sites()
        assert len(tabs) == len(SITES) + 1 and len({t["windowId"] for t in tabs}) == 1, tabs
        pinned = tabs[1]["id"]
        browser.js(f"chrome.tabs.update({pinned}, {{pinned: true}}).then(() => 1)")
        browser.js("chrome.storage.local.set({paused: false, idleMinutes: 1})")
        time.sleep(150)  # past the idle limit and at least one alarm
        after = browser.tabs()
        print(json.dumps(after))
        for tab in after:
            expected = not tab["active"] and not tab["pinned"]
            assert tab["discarded"] == expected, (tab, "expected discarded" if expected else "expected awake")
        print("verified: the timer discarded every idle tab; the pinned and visible tabs stayed")
    finally:
        browser.close()


def trial(arm, run, work):
    browser = Browser(f"abench-app-browser-{os.getpid()}-{arm}-{run}", work)
    try:
        tabs = browser.open_sites()
        ram = lambda: adaptive_bench.memory(browser.group, adaptive_bench.zram_ratio())
        before = ram()
        count = browser.js("run(true)") if arm == "sleep" else 0
        time.sleep(15)
        after = ram()
        # Discarding gives a tab a new id, so ask again; the order is unchanged.
        asleep = browser.tabs()
        assert sum(t["discarded"] for t in asleep) == count, asleep
        returns = [browser.return_ms(t["id"]) for t in asleep[1:4]]
        row = {"arm": arm, "run": run, "tabs": len(tabs), "discarded": count, "before_mb": round(before, 1),
               "after_mb": round(after, 1), "return_ms": [round(ms) for ms in returns]}
        with OUT.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
    finally:
        browser.close()


def report():
    rows = [json.loads(line) for line in OUT.read_text().splitlines()]
    for arm in ("nothing", "sleep"):
        g = [r for r in rows if r["arm"] == arm]
        if g:
            med = statistics.median
            returns = sorted(ms for r in g for ms in r["return_ms"])
            print(f"{arm:8} runs {len(g)}  discarded {med(r['discarded'] for r in g)}  "
                  f"before {med(r['before_mb'] for r in g):.0f} MiB  after {med(r['after_mb'] for r in g):.0f} MiB  "
                  f"saved {med(r['before_mb'] - r['after_mb'] for r in g):.0f} MiB "
                  f"({min(r['before_mb'] - r['after_mb'] for r in g):.0f}..{max(r['before_mb'] - r['after_mb'] for r in g):.0f})  "
                  f"return p50 {med(returns):.0f} ms, max {returns[-1]} ms")


def main():
    with tempfile.TemporaryDirectory(prefix="browser-bench-", dir=Path.home() / ".cache",
                                     ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        if "--verify" in sys.argv:
            return verify(work)
        runs = int(next((a.split("=")[1] for a in sys.argv if a.startswith("--runs=")), 5))
        OUT.write_text("")
        for run in range(runs):
            for arm in (("nothing", "sleep") if run % 2 == 0 else ("sleep", "nothing")):
                try:
                    trial(arm, run, work)
                except (OSError, ValueError, RuntimeError) as error:
                    print(arm, run, "FAILED", error, flush=True)
        report()


if __name__ == "__main__":
    report() if "--report" in sys.argv else main()
