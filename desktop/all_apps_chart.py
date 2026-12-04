#!/usr/bin/env python3
"""Draw all-apps-benchmark.png from all-apps-results-summary.json. Needs rsvg-convert."""
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
S = json.loads((HERE / "all-apps-results-summary.json").read_text())
APPS = S["apps"]
TOTAL = S["totals"]["trim"]
NAMES = {"firefox": "Firefox*", "vscode": "VS Code", "chromium": "Chromium*", "antigravity": "Antigravity",
         "t3code": "T3 Code", "copilot-cli": "Copilot CLI", "claude-desktop": "Claude Desktop", "cline": "Cline",
         "libreoffice": "LibreOffice", "opencode": "OpenCode", "claude-code": "Claude Code", "nautilus": "Files",
         "papers": "Papers", "crush": "Crush", "omawrite": "Omawrite", "codex": "Codex"}
BLUE, GREEN, INK, MUTED, BG = "#2a78d6", "#1baf7a", "#0b0b0b", "#52514e", "#fcfcfb"

rows = sorted(((NAMES[k], v["untrimmed_mb"], v["trim"]["after_mb"]) for k, v in APPS.items()),
              key=lambda r: -(r[1] - r[2]) / r[1])
base = sum(r[1] for r in rows)
after = sum(r[2] for r in rows)
pct = round(100 * (1 - after / base))
assert (base, pct) == (TOTAL["untrimmed_mb"], round(TOTAL["saved_after_pct"])), (base, pct)

out = []


def text(x, y, s, size=20, fill=INK, weight=400, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" '
               f'text-anchor="{anchor}">{s}</text>')


def bar(x, y, w, color):
    w = max(w, 4)
    out.append(f'<path d="M{x},{y}h{w - 4:.1f}q4,0 4,4v16q0,4 -4,4h-{w - 4:.1f}z" fill="{color}"/>')


text(60, 62, f"Trimming idle apps freed {pct}% of their RAM", 38, weight=700)
text(60, 98, "16 desktop apps and AI agents · RAM in MiB, lower is better · 2 runs each · "
     "trimmed right after going idle", 18, MUTED)
for x, label, color in ((60, "Untrimmed", BLUE), (240, "Trimmed", GREEN)):
    out.append(f'<rect x="{x}" y="118" width="18" height="18" rx="4" fill="{color}"/>')
    text(x + 28, 133, label, 18, MUTED)

X0, SCALE, y = 240, 0.5, 162
for name, b, a in rows:
    saved = round(100 * (1 - a / b))
    text(X0 - 14, y + 26, name, 17, anchor="end")
    bar(X0, y, b * SCALE, BLUE)
    text(X0 + b * SCALE + 8, y + 14, f"{b:.0f}", 14, MUTED)
    bar(X0, y + 20, a * SCALE, GREEN)
    text(X0 + a * SCALE + 8, y + 34, f"{a:.0f}  (−{saved}%)", 14, INK, 700)
    y += 48

text(60, y + 24, f"Total: {base:,} → {after:,} MiB (−{pct}%). After using them again: "
     f"−{round(S['totals']['trim']['saved_back_pct'])}%.", 19, INK, 700)
text(60, y + 52, "* Chromium and Firefox load real sites (YouTube, GitHub, Hacker News, Wikipedia, BBC). "
     "No sign-ins, empty profiles, 2 runs.", 15, MUTED)
text(60, y + 76, "Biggest savings: text editors and browsers. Smallest: Codex and Omawrite. "
     "Github.com/Prof-bilal/lean-desktop", 15, MUTED)

H = y + 96
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="{H}" font-family="Liberation Sans, sans-serif">'
       f'<rect width="100%" height="100%" fill="{BG}"/>{"".join(out)}</svg>')
(HERE / "all-apps-benchmark.svg").write_text(svg)
subprocess.run(["rsvg-convert", "-o", HERE / "all-apps-benchmark.png", HERE / "all-apps-benchmark.svg"], check=True)
print(pct, base, after)
