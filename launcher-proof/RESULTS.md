# Browser-free search decision

**Build a scoped quick-lookup mode. Keep web apps and general browsing in the browser.**

The isolated Omarchy Quickshell proof used Mwmbl's documented public JSON endpoint on the 7.2 GiB machine. It displayed at most five text results per query. Queries went out on explicit submission. Chromium comparisons used three fresh headless Chromium 158 profiles and the Mwmbl website for the same zram query.

- Native host at startup measured 55.63 MiB PSS. Panel and short-lived lookup helper sampled 68.56–70.78 MiB PSS across ten queries. The process maps contained no QtWebEngine.
- Chromium measured 237.92, 238.64 and 240.31 MiB PSS across each browser scope once results were visible. For the zram query, 68.56 MiB native sampled peak versus 238.64 MiB Chromium median is a 170.08 MiB difference. Neither number is a system-wide available-RAM measurement. Chromium's value is a snapshot, not a peak.
- Native latency, including test IPC, had a 0.748 s median and a 0.613–1.345 s range. Chromium cold-start finished in 1.142–1.509 s for the zram query. This is one machine and one provider.

Manual scoring uses the displayed five results. “Answered” means the rows were sufficient without opening a page. “Useful link” means an appropriate destination appeared but still needed the browser.

| Query | Time (s) | Outcome |
|---|---:|---|
| Linux zram | 0.778 | Answered |
| Python list comprehension | 0.839 | Useful general article, weak snippets |
| Capital of Australia | 0.847 | Answered |
| What is photosynthesis | 0.719 | Answered |
| MDN Array map | 0.644 | Answered |
| Arch Linux install guide | 0.757 | Missed the official guide |
| GitHub login | 0.616 | Missed the sign-in page |
| Weather Lahore today | 0.613 | Useful forecast link, no dated answer |
| Lahore to Karachi flights | 1.345 | Missed the exact route |
| Latest Linux kernel release | 0.739 | Useful kernel.org link, no release number |

Four of ten tasks finished in the panel. Three more had a useful link. Some outcomes depend on the provider; sign-in and booking also inherently need an interactive destination.

Run with `python -B launcher-proof/benchmark.py`. It requires Quickshell, Chromium, curl, a Linux systemd user session, and network access. The panel can also be opened with `SEARCH_PROOF_LIVE=1 quickshell -p launcher-proof/shell.qml` followed by `quickshell ipc -p launcher-proof/shell.qml call search-proof show`.

The focused Qt tests covered explicit submission, no duplicate in-flight lookup, no stale selection, and selected-URL handoff signaling. Live default-browser dispatch and integration into the existing Omarchy menu were not exercised. The broader agent suite timed out in its unrelated gateway tests.
