# browser-lean latest update video

`browser-lean-latest-update.mp4` is a 24-second, silent 16:9 cut for the latest browser-lean update (`0e056b9`).

`browser-lean-showcase-60s.mp4` is the 60-second product showcase. It covers `claude-lean`, `codex-lean`, browser-lean, and desktop app-sleep, with a locally generated Piper voiceover. The final three seconds are a quiet CTA hold.

The video uses only claims supported by `browser/README.md` and the latest commit. It does not modify source media.

Render again with:

```bash
bash marketing-video/render.sh
```

Render the narrated showcase with the temporary local Piper environment and voice model:

```bash
bash marketing-video/render-showcase.sh
```

## Claim ledger

| Claim | Evidence | Status |
|---|---|---|
| Protection can keep tabs with changed forms, live capture, WebRTC, uploads, or leave-site handlers awake | `browser/README.md`, “Protection with site access” | TRACED |
| “Keep this tab awake” is available in the popup | `browser/README.md`, feature list | TRACED |
| Sound counts as use and idle ages reset after restart, reload, or suspend | `browser/README.md`, feature list | TRACED |
| The extension rechecks a tab immediately before discarding it | `browser/background.js`, `check()` | TRACED |
| Protection reduces savings: about 41% on six measured sites versus 57% without protection | `browser/README.md`, results note | TRACED; different days, not a general benchmark |
| `claude-lean` and `codex-lean` start MCP servers only when a tool is called | root `README.md`, plugin READMEs | DOCUMENTED |
| `app-sleep` trims idle desktop apps without closing or freezing them | `desktop/README.md` | DOCUMENTED |
| The project is installed with one `npx agent-lean-cli` command | root `README.md` | DOCUMENTED |

The original 24-second cut has no voiceover or music. The narrated showcase uses only the local Piper voice described below; no cloud voice service or music dependency is introduced.

The showcase voice is generated offline with Piper `en_US-lessac-medium`; no cloud voice service is used.
