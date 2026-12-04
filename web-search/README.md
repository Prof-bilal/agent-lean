# Omarchy Web Search

Search, read public articles, open PDFs and play compatible media from Omarchy 4.5.

Install from a checked-out release with `bash web-search/install.sh`. The installer needs Omarchy, curl, jq, uv, system Python 3.12 or later, and xdg-open. Install Evince for PDFs and mpv for media. The Python packages come from the checked-in lockfile.

1. Click the magnifying glass in the top bar, or select **Web Search** in the Omarchy app launcher.
2. Type a query and press Enter for Mwmbl results, or paste a public HTTPS URL.
3. Use ↑ and ↓ to select a result. **Alt+R** reads it here, **Alt+D** opens a direct PDF in Evince, and **Alt+P** plays a supported direct media URL. Enter opens the selected page in your default browser. Escape returns from reading to the results or dismisses the panel.

Reading supports public HTML and plain text. Pages that rely on scripts, sign-in, or bot challenges may require **Open in browser**. Media supports direct MP3, Ogg, WebM and streamable MP4. Seek-dependent files, playlists, protected streams and site player pages belong in your browser. Media keeps playing after you close the overlay. Close the mpv window to stop playback.

The panel sends search terms to Mwmbl on submission. Direct URL actions send requests to the destination and any validated public HTTPS redirects. The helper uses its own connections, with no browser cookies, page scripts, or automatic document subresources. PDF copies live in your private runtime directory, with a 50 MiB limit per file and 100 MiB total. A later PDF fetch prunes files older than 24 hours.

## Updates and rollback

Run the installer from the next release. It prints a backup path containing the previous plugin and launcher entry. Run `bash web-search/install.sh rollback BACKUP` with that exact path to restore the prior setup. Rolling back a fresh install disables and removes the launcher and active plugin files while retaining the release data. Use `bash web-search/install.sh disable` to turn off the plugin temporarily.

## Release checks

Run `uv run --project web-search --locked python -B -m unittest discover -s web-search/tests` and the offscreen Qt tests in `launcher-proof/tests`. Validate the plugin and desktop entry with `omarchy plugin validate web-search` and `desktop-file-validate web-search/agentlean-web-search.desktop`.

### Acceptance workload

Record the first result that completes each task, any browser fallback, and elapsed time. Use throwaway browser profiles. Finish at least 13 of the 15 supported tasks inside the panel or a dedicated app, with no Chromium launch. The five fallback cases must leave a clear way to open the original when the URL is eligible for browser handoff.

| Group | Checks |
|---|---|
| 5 searches | Explain Linux zram, identify Australia's capital, define photosynthesis, explain JavaScript Array.map, identify who created Python. Score only answers available from the visible snippets. |
| 6 reading tasks | Open the public kernel zram manual, MDN Array.map, Python's tutorial on data structures, the Wikipedia article on photosynthesis, the Python release calendar in PEP 602, and RFC 9110 on rfc-editor.org. Find a heading or code sample for each and return to the selected result. |
| 2 PDFs | Render the W3C dummy PDF and the IRS blank Form W-4 PDF in Evince. Verify the first page without entering any personal data. |
| 2 media tasks | Play the MDN CC0 flower WebM and T. rex MP3. Close the overlay while playing and confirm the helper exits after playback or player close. |
| 5 edge cases | Try a 404, a page behind a bot challenge, an HTML media-player link, a URL with credentials, and a private IP. Confirm that errors preserve the results, disallowed URLs never reach the fetcher, and the browser remains an explicit choice. |

### Memory measurement

Run `python3 -B web-search/measure.py LABEL` in a terminal for each session. Press Enter when the workload finishes. Run the same task order and idle pauses five times per arm, alternating **browser-first** and **plugin-first** sessions. Repeat with Chromium initially closed and with the same existing Chromium tabs and Memory Saver enabled. Keep machine, Chromium version, profiles, network, and other workloads comparable. The browser-first arm uses normal browser workflows, retaining tabs like the plugin-first arm retains any opened browser tabs. Report median mean and sampled peak PSS, elapsed time, memory stall delta, and the recorded browser launch and completion counts. Only report a v1 memory improvement after this installed comparison.

The local v1 smoke check showed the zram manual inside the installed overlay and extracted all six public reader sources through the installed helper. The desktop checks exercised both PDFs, both media formats, the MDN browser handoff, and upgrade and rollback from v0.1. Four of the five search answers appeared in snippets. The remaining answer was truncated. The helper rejected a 404, a private IP, a credentialed URL, and an HTML player page. ArchWiki served its installation guide to the live helper, so that probe did not exercise a bot challenge. The sampler ran with a browser already open. The repeated workload comparison is still required before reporting savings or tagging a public release.

### Installed search and reader benchmark

The [benchmark plan](BENCH_PLAN.md) covers one Mwmbl search and one kernel documentation page. [Raw measurements](benchmark-results.jsonl) include five search pairs and four complete reader pairs. The fifth native reader trial did not show the expected content before the readiness deadline.

| Task | Native panel added | Fresh Chromium added | One new tab in warm Chromium | Paired median saving vs. fresh / warm |
|---|---:|---:|---:|---:|
| Search for Linux zram | 2.0 MiB | 287.2 MiB | 32.5 MiB | 283.3 / 28.7 MiB |
| Read the kernel zram manual | 3.3 MiB | 296.5 MiB | 29.0 MiB | 293.8 / 26.4 MiB |

Numbers are median incremental PSS after content became visible. Paired savings are the median of within-pair differences. All four median savings exceeded the 8 MiB noise floor. During loading, the reader's median sampled peak was 54.4 MiB versus 29.0 MiB for the warm Chromium tab. The reader therefore used less memory while displaying this document, but more during extraction than the warm-browser route used during loading. The Chromium baseline was headless and isolated. These runs do not measure saved system RAM, PDF or media memory, or the full mixed release workload.
