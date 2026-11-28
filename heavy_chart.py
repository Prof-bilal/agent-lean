#!/usr/bin/env python3
"""Draw heavy-benchmark.png from heavy-results.jsonl. Needs rsvg-convert."""
import json
import statistics as s
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
R = [json.loads(line) for line in (HERE / "heavy-results.jsonl").read_text().splitlines()]
NAMES = {"vscode": "VS Code", "chromium": "Chromium*", "firefox": "Firefox*", "t3code": "T3 Code",
         "antigravity": "Antigravity", "claude-desktop": "Claude Desktop", "terminal": "Terminal",
         "claude-code": "Claude Code (terminal)", "codex": "Codex (terminal)"}
rows = []
for app, name in NAMES.items():
    idle = {r["rep"]: r for r in R if r["app"] == app and r["arm"] == "idle"}
    trim = {r["rep"]: r for r in R if r["app"] == app and r["arm"] == "trim"}
    reps = sorted(set(idle) & set(trim))
    base = s.median(idle[k]["away"]["ram"] for k in reps)
    save = s.median(idle[k]["away"]["ram"] - trim[k]["away"]["ram"] for k in reps)
    lo, hi = min(idle[k]["away"]["ram"] - trim[k]["away"]["ram"] for k in reps), max(idle[k]["away"]["ram"] - trim[k]["away"]["ram"] for k in reps)
    back = s.median(idle[k]["back"]["ram"] - trim[k]["back"]["ram"] for k in reps)
    rows.append((name, base, save, back, lo, hi))
rows.sort(key=lambda r: -r[2])
total_base = sum(r[1] for r in rows)
total_save = sum(r[2] for r in rows)
total_back = sum(r[3] for r in rows)
pct, pct_back = round(100 * total_save / total_base), round(100 * total_back / total_base)
assert (pct, pct_back) == (43, 41), (pct, pct_back)

INK, MUTED, BG, BLUE, GREEN = "#0b0b0b", "#52514e", "#fcfcfb", "#2a78d6", "#1baf7a"
out = []
def text(x, y, s_, size=22, fill=INK, weight=400, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}">{s_}</text>')

text(60, 66, f"Trimming idle apps freed {pct}% of their RAM", 40, weight=700)
text(60, 104, "Test on one 7.2 GiB laptop · RAM per app in MiB, lower is better · 3 runs each · untrimmed copy at the same moment", 20, MUTED)
out.append(f'<rect x="60" y="128" width="18" height="18" rx="4" fill="{BLUE}"/>')
text(88, 143, "Untrimmed", 20, MUTED)
out.append(f'<rect x="200" y="128" width="18" height="18" rx="4" fill="{GREEN}"/>')
text(228, 143, "Trimmed, after use", 20, MUTED)

X0, SCALE, y = 300, 0.95, 178
for name, base, save, back, lo, hi in rows:
    trimmed = base - save
    text(X0 - 18, y + 36, name, 21, anchor="end")
    out.append(f'<path d="M{X0},{y}h{base*SCALE-4:.1f}q4,0 4,4v20q0,4 -4,4h-{base*SCALE-4:.1f}z" fill="{BLUE}"/>')
    text(X0 + base * SCALE + 8, y + 19, f"{base:.0f}", 18, MUTED)
    out.append(f'<path d="M{X0},{y+30}h{(base-save)*SCALE-4:.1f}q4,0 4,4v20q0,4 -4,4h-{(base-save)*SCALE-4:.1f}z" fill="{GREEN}"/>')
    text(X0 + (base - save) * SCALE + 8, y + 49, f"{base-save:.0f}  (−{save:.0f}, −{100*save/base:.0f}%)", 18, INK, 700)
    y += 74

text(60, y + 24, "* Chromium and Firefox show their test pages. Terminal agents start small, so they save less.", 18, MUTED)
text(60, y + 52, f"Total: {total_base:,.0f} → {total_base-total_save:,.0f} MiB. Right after trim −{pct}%, after using them again −{pct_back}%.", 20, INK, 700)
text(60, y + 80, "Caveats: sign-in screens and empty files, not real work. Ranges vary most for VS Code and Antigravity.", 18, MUTED)
text(60, y + 106, "Not tested: smoothness, battery, the live desktop. github.com/Prof-bilal/omarchy-app-sleep", 18, MUTED)

H = y + 140
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{H}" font-family="Liberation Sans, sans-serif">'
       f'<rect width="100%" height="100%" fill="{BG}"/>{"".join(out)}</svg>')
(HERE / "heavy-benchmark.svg").write_text(svg)
subprocess.run(["rsvg-convert", "-o", HERE / "heavy-benchmark.png", HERE / "heavy-benchmark.svg"], check=True)
print(pct, pct_back, round(total_base), round(total_save))
