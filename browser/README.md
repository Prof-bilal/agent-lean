# browser-lean

A small Chromium extension that puts unused tabs to sleep (Chrome's own tab discard) to free memory. Early version.

- A tab sleeps after 30 minutes unused (you choose).
- When less than 15% of memory is free, tabs unused for 5 minutes sleep early, at most 3 per minute.
- A tab that played sound counts as used (checked once a minute). After a browser restart, extension reload or suspend, every tab's idle time starts over.
- With site access (optional, popup button "Protect forms, calls and uploads"), tabs with work to lose are left awake. See below.
- "Keep this tab awake" in the popup protects the current tab.
- Visible, playing and pinned tabs, tabs Chrome marks as not discardable, and sites you list never sleep automatically or by the button.
- "Sleep other tabs" does it at once.

A sleeping tab reloads when you open it. **Without site access, sleeping can destroy work in progress, automatically or by the button**: silent calls, screen sharing, WebRTC connections, uploads made by a page, and unsaved or unsent text. Chrome's own safety checks do not apply to extension discards. Pin such tabs, keep them awake, or list their sites.

## Protection with site access

Before discarding, the extension asks the page whether it has changed form fields, text you typed, live camera, microphone or screen capture, an open WebRTC connection, a file upload in progress, or a "leave site?" handler (`onbeforeunload`, or a listener whose code mentions `preventDefault` or `returnValue`). If so, or if the page does not answer, the tab stays awake. Frames that cannot run scripts are ignored.

Limits:

- Tabs opened before you allowed access are only checked for changed fields, live video or audio elements and `onbeforeunload`, until reloaded.
- Not detected: work inside web workers, WebSocket transfers, uploads given to `fetch` as a ready-made `Request`, canvas drawings, and app state held only in memory, and a "leave site?" listener that hands the event to another function.
- Some pages stay awake without real need (an `onbeforeunload` handler, a filled form), so less memory is freed. With the six sites below, BBC stayed awake for this reason: 5 tabs slept and browser memory fell by about 41% (5 runs, 2026-11-30), against 57% without protection. The two were measured on different days.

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
| `scripting` | run the page check, only with site access |
| all sites (optional, asked by the popup button) | look for work that a discard would destroy |

Without the optional access the extension cannot read pages. No `debugger`, no remote code, nothing sent anywhere.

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
