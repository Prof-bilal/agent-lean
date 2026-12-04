# Search-first Omarchy: concepts brief

## Problem

On an 8 GB Linux/Omarchy machine, a user wants to search quickly without paying the resident memory cost of a full browser until a real web page is needed. The working interpretation of “double usage” is more usable headroom and less swap pressure, not literal 8 GB becoming 16 GB.

Assumptions: the first search can be text-only; arbitrary JavaScript sites, logins, video, downloads, and rich web apps can wait for the browser; keyboard-first interaction is preferred; the user should choose the search provider; queries should not be logged by the launcher.

## Kill numbers

Drop the idea if any of these are true in a repeatable test on the target machine:

1. The search-first path adds more than 100 MiB PSS while idle, or more than 200 MiB peak PSS for a normal query.
2. Median query-to-results latency is over 1.5 s on a warm network, or the 95th percentile is over 4 s.
3. Fewer than 8 of 10 representative queries produce useful results/links without opening the browser.
4. It causes browser launch, focus, or privacy failures in more than 1 of 20 normal uses.

## Evidence ledger

| Claim | Evidence | Confidence |
|---|---|---|
| Chromium is deliberately multi-process: browser, renderer, GPU, network/storage and utility processes provide isolation and fault containment. | Chromium’s architecture documentation says separate processes protect against renderer bugs and enable sandboxing; it explicitly describes separate GPU, network and storage services. https://www.chromium.org/developers/design-documents/multi-process-architecture/ | High |
| A renderer is normally created per site/tab-ish unit, but sharing is possible. | Chromium says each new window or tab generally opens a new process, with strategies for sharing or limiting processes. Same source. | High |
| Removing the engine is the only certain way to avoid its rendering memory; embedding another webview does not remove the engine cost. | Qt WebEngine documents a Chromium-based multi-process model and says its process is executed for each `QWebEngineView`; its “single process” mode is for debugging. https://doc.qt.io/qt-6.10/qtwebengine-features.html | High |
| Browser memory can be reclaimed by discarding hidden tabs, but reload is the tradeoff. | Chrome’s official Memory Saver documentation says unused background tabs are discarded and reloaded when revisited. https://developer.chrome.com/blog/memory-and-energy-saver-mode | High |
| The local project already measured a large tab-sleeping opportunity, but not a browser-free search path. | `browser/README.md`: six real sites measured 756→751 MiB without sleeping and 764→328 MiB after sleeping. `desktop/RESULTS.md`: six synthetic headless tabs about 700 MiB. | High for this machine/run; not universal |
| Omarchy already has launcher-level web-search patterns, so this is an extension of an existing interaction rather than a new desktop primitive. | Omarchy/Walker research describes web-search fallback that opens results in the default browser; Omarchy’s plugin catalog lists a web-search overlay. https://github.com/omacom/omarchy/discussions/2835 and https://plugins.omarchy.org/plugin.html?id=oxhenri.search | Medium (version-sensitive) |

## Candidate concepts

### A. URL handoff only

Launcher builds a provider URL and opens it in the default browser. It is tiny and reliable, but it fails the core memory goal because the browser still launches. Keep only as a fallback.

### B. Text-first search broker (recommended finalist)

Launcher sends the query to a chosen provider/API, displays title, source, short text and URL, and opens the selected result in the normal browser. Keep the helper short-lived or on-demand; do not embed arbitrary web content. This is the only finalist that can plausibly meet the memory goal, but provider API limits, privacy, snippets, offline behavior and result quality must be tested.

### C. Resident lightweight webview

A WebKitGTK/QtWebEngine/CEF window stays available and renders results/pages. It may feel seamless, but it still carries a rendering engine, networking, graphics and security surface. A “single process” switch is not a safe optimization: comparable documentation labels it debugging-only or trades away isolation. Reject unless measurement proves a large win.

### D. Existing launcher unchanged

Zero implementation risk, but does not answer the new requirement. Use it as the baseline and reuse its hotkey, result rows and browser handoff.

## Surviving finalist

Use B, with A as the failure fallback and D as the baseline. The user journey is:

1. Press the existing Omarchy launcher hotkey.
2. Type a query. Local apps/files/calculator results remain first.
3. If the query is marked `web:` (or no local result wins), show text-only web results.
4. Arrow/Enter opens one chosen URL in the existing default browser; Esc closes without starting it.
5. On provider failure, offer “open in browser” or retry; never trap the user in a network-only launcher.

Do not promise a “tab with a lightweight engine” in the MVP. That reintroduces the cost and attack surface the idea is trying to avoid.

## Cheapest real test

Implement no new webview. Add a throwaway launcher mode that calls one selected provider or a test fixture, renders five text rows, and opens the chosen URL with the existing desktop handler. Measure on the actual 8 GB machine:

- baseline idle PSS with browser closed;
- launcher idle PSS;
- cold and warm query latency;
- launcher/helper peak PSS and CPU;
- browser PSS only after opening a result;
- 20-query usefulness, failure, keyboard-only and privacy checks.

Compare against the current launcher fallback and against a normal browser search. If the provider cannot be used without credentials/terms problems, use a local fixture first and treat real-provider results as a separate gate.

## Biggest objections

1. Search snippets require a provider and can leak sensitive queries or incur quotas/cost; this is a product/privacy decision, not just UI work.
2. Text results are not equivalent to a web page. News, login-required sites, JavaScript-heavy apps and rich answers will still need the browser.
3. A resident webview is likely a false economy. Chromium’s process model exists for security and stability; use on-demand rendering plus browser tab discard instead.

## Rejected or deferred

- Replacing Chromium with QtWebEngine, CEF or WebKitGTK for the launcher: still an engine; memory and sandbox need proof.
- `--single-process`: documented as a debugging mode in comparable Chromium embeddings; unsafe as a product default.
- Always-on browser tab: defeats the memory objective.
- Full local search index in MVP: useful later, but adds background memory/disk work and is not needed to validate web search.

## Assumptions ranked by risk

1. A usable provider/API exists without unacceptable cost, rate limits or query retention.
2. Text-only results are useful for the user’s common queries.
3. Omarchy’s current launcher can host or hand off these result rows without a resident browser.
4. Opening a result is infrequent enough that deferred browser cost matters.

## Independent review status

- UX/user reviewer: completed; found A/D fail the requirement, B viable but unvalidated, C likely risky.
- Systems/security reviewer: completed; confirmed C is a browser/security/update stack, and B needs strict provider, URL, response-size and privacy controls.

## Chunked-engine research

### Hypothesis

We can make the common path cheap by loading only a capability needed for the current task: native app/search UI first, text/JSON results next, and a full browser only for arbitrary modern pages. We should not claim that a general web engine can be split into independent safe chunks without losing compatibility; layout, DOM, JavaScript, networking, storage, graphics, and sandboxing are coupled once a page is interactive.

### Kill numbers

Drop a custom restricted engine if it exceeds 200 MiB idle PSS, 300 MiB peak PSS for a simple page, or successfully handles fewer than 8 of 10 representative static pages. Drop a secondary full engine if its cold start plus idle cost is not at least 30% below Chromium on the same workload.

### Evidence

- Linux already uses demand paging: executable and mapped pages become resident when touched, so a large binary does not mean every code page is physically resident. This helps cold idle memory but does not remove process, heap, shared libraries, renderer, GPU, or page-data costs. https://cdn.kernel.org/doc/html/latest/admin-guide/mm/concepts.html
- Chromium's component build splits code into shared libraries mainly to improve build iteration. Chromium warns that many small components increase load time, binary size and complexity; it is not a runtime guarantee that unused browser subsystems cost zero. https://chromium.googlesource.com/chromium/src/+/main/docs/component_build.md
- Chromium exposes an embeddable Content API/WebContents, but its normal value is embedding the existing multiprocess renderer, not removing the web engine. https://www.chromium.org/developers/content-module/content-api/
- Servo is explicitly aiming to be embeddable and modular, but its own documentation says its embedding API is still work in progress and its recommended browser path is currently servoshell. https://doc.servo.org/
- WebKitGTK and Servo are alternative engines, not partial Chromium. They still have their own rendering, scripting, networking and security costs, and compatibility differs.

### Finalists

1. **Native launcher + browser handoff (best):** app/file search and JSON web results run inside the existing Omarchy shell. Chromium appears only after the user selects a page.
2. **Restricted document viewer:** a new small process supports a deliberately narrow contract: fetched text, safe links, basic headings/lists/images, no JavaScript, cookies, forms, downloads, WebSockets or arbitrary navigation. It is a document viewer, not a browser.
3. **On-demand Servo/WebKitGTK:** start a separate engine only for a lightweight page-viewing mode, then close it after inactivity. Benchmark before committing; do not keep it resident.
4. **Chromium process/lifecycle tuning:** keep Chromium's security boundaries, use built-in background discard/freeze, disable unused extensions, and let Linux page unused code naturally.

### Cheapest test

Build no engine first. Add a launcher plugin that fetches JSON search results, renders five native rows, and opens selected URLs in Chromium. Then make a throwaway restricted viewer using plain text/Markdown or a fixed local HTML fixture. Measure cold start, idle PSS, peak PSS, CPU, and correctness on ten fixtures. Only if the restricted viewer wins should Servo/WebKitGTK be tested.

### Objections

1. “Chunked Chromium” mostly duplicates what Linux demand paging and Chromium's own lifecycle already do; hand-splitting it risks broken initialization and security invariants.
2. A custom engine becomes a browser-security project. The moment it adds JavaScript, cookies, forms, downloads or arbitrary sites, its scope expands sharply.
3. An alternate engine may be smaller but will fail modern sites. The right fallback is Chromium, not pretending the lightweight engine is universal.

