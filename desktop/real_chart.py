#!/usr/bin/env python3
"""Draw real-benchmark.png from real-results-summary.json. Needs rsvg-convert."""
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
R = json.loads((HERE / "real-results-summary.json").read_text())
NAMES = {"firefox": "Firefox*", "vscode": "VS Code", "libreoffice": "LibreOffice Writer", "papers": "Papers",
         "nautilus": "Files", "antigravity": "Antigravity", "t3code": "T3 Code", "chromium": "Chromium*",
         "claude-desktop": "Claude Desktop", "omawrite": "Omawrite"}
BLUE, GREEN, INK, MUTED, BG = "#2a78d6", "#1baf7a", "#0b0b0b", "#52514e", "#fcfcfb"

rows = sorted(((NAMES[k], v["untrimmed_mb"], v["after_trim_mb"], v["back_trimmed_mb"]) for k, v in R.items()),
              key=lambda r: -(r[1] - r[2]) / r[1])
total = [sum(r[i] for r in rows) for i in (1, 2, 3)]
saved_now = round(100 * (1 - total[1] / total[0]))
saved_back = round(100 * (1 - total[2] / total[0]))
assert (saved_now, saved_back) == (54, 50), (saved_now, saved_back, total)

out = []


def text(x, y, s, size=20, fill=INK, weight=400, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" '
               f'text-anchor="{anchor}">{s}</text>')


def bar(x, y, w, color):
    w = max(w, 4)
    out.append(f'<path d="M{x},{y}h{w - 4:.1f}q4,0 4,4v20q0,4 -4,4h-{w - 4:.1f}z" fill="{color}"/>')


text(60, 66, f"Trimming idle apps freed {saved_now}% of their RAM", 40, weight=700)
text(60, 104, f"10 real apps on one 7.2 GiB laptop · RAM in MiB, lower is better · 2 runs each · "
     f"Chromium and Firefox show real websites", 19, MUTED)
for x, label, color in ((60, "Untrimmed", BLUE), (240, "Trimmed, right after", GREEN)):
    out.append(f'<rect x="{x}" y="128" width="18" height="18" rx="4" fill="{color}"/>')
    text(x + 28, 143, label, 19, MUTED)

X0, SCALE, y = 300, 0.62, 178
for name, base, after, back in rows:
    pct = round(100 * (1 - after / base))
    text(X0 - 18, y + 36, name, 20, anchor="end")
    bar(X0, y, base * SCALE, BLUE)
    text(X0 + base * SCALE + 8, y + 19, f"{base:.0f}", 17, MUTED)
    bar(X0, y + 30, after * SCALE, GREEN)
    text(X0 + after * SCALE + 8, y + 49, f"{after:.0f}  (−{pct}%)", 17, INK, 700)
    y += 74

text(60, y + 20, "* Chromium and Firefox load real sites (YouTube, GitHub, Hacker News, Wikipedia, BBC).",
     17, MUTED)
text(60, y + 48, f"Total: {total[0]:,} → {total[1]:,} MiB right after trim (−{saved_now}%); "
     f"{total[2]:,} MiB after using them again (−{saved_back}%).", 20, INK, 700)
text(60, y + 76, "Caveats: no sign-ins, empty profiles, two runs. Return delay was not timed; "
     "measured stall during use was 0–31 ms per app.", 17, MUTED)
text(60, y + 100, "github.com/Prof-bilal/omarchy-app-sleep", 17, MUTED)

H = y + 130
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{H}" font-family="Liberation Sans, sans-serif">'
       f'<rect width="100%" height="100%" fill="{BG}"/>{"".join(out)}</svg>')
(HERE / "real-benchmark.svg").write_text(svg)
subprocess.run(["rsvg-convert", "-o", HERE / "real-benchmark.png", HERE / "real-benchmark.svg"], check=True)
print(saved_now, saved_back, total)
