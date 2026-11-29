# browser-lean

A small Chromium extension that puts unused tabs to sleep (Chrome's own tab discard) to free memory. Early version.

- A tab sleeps after 30 minutes unused (you choose).
- When less than 15% of memory is free, tabs unused for 5 minutes sleep early, at most 3 per minute.
- Visible, playing and pinned tabs, tabs Chrome marks as not discardable, and sites you list never sleep automatically or by the button.
- "Sleep other tabs" does it at once.

A sleeping tab reloads when you open it. **Text you typed but did not send can be lost**: the extension cannot see forms without access to every site, which it does not ask for.

## Results

Headless Chromium 158 with six real sites (YouTube, GitHub, Hacker News, Wikipedia, BBC, MDN) on one 7.2 GiB Linux laptop, 5 runs each, 2026-11-29. Memory is the whole browser (PSS plus swapped pages at their compressed size). Raw rows: `desktop/browser-results.jsonl`.

| | Nothing done | "Sleep other tabs" (6 tabs) |
|---|---|---|
| Browser memory, median | 756 → 751 MiB | 764 → 328 MiB |
| Saved (range over runs) | 1% | **57%** (56–59%) |
| Return to YouTube / GitHub / Hacker News, median | 11–12 ms | 2.9 s / 1.5 s / 0.12 s (the page reloads) |

This measures putting every other tab to sleep at once, not a day of use. The timer was checked to work (`--verify`) but not timed or measured; the low-memory rule is covered only by unit tests.

## Install

Open `chrome://extensions`, switch on Developer mode, choose "Load unpacked" and pick this folder. Needs Chromium 121 or newer.

## Permissions

| Permission | Why |
|---|---|
| `alarms` | check once a minute |
| `storage` | your settings |
| `system.memory` | how much memory is free |
| `tabs` (asked only if you list sites) | read tab addresses to match your list |

No access to page content, no `debugger`, no remote code, nothing sent anywhere.

## What it does not do

- It cannot free the memory of the tab you are looking at: extensions are not allowed to.
- Chrome and Edge have built-in tab sleeping. This was not compared against it.

## Test

From the repository root:

```bash
npm test
```

In a throwaway headless Chromium with real websites (needs internet, Linux, systemd):

```bash
python3 desktop/browser_bench.py --verify
```

```bash
python3 desktop/browser_bench.py --runs=5
```
