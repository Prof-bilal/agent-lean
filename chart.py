#!/usr/bin/env python3
"""Draw benchmark.png from native-results.jsonl. Needs rsvg-convert."""
import json
import statistics
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
ROWS = [json.loads(line) for line in (HERE / "native-results.jsonl").read_text().splitlines()]
APPS = {"libreoffice": "LibreOffice Writer", "omawrite": "Omawrite", "nautilus": "Files",
        "omacalc": "Calculator", "papers": "Papers"}
SERIES = [("Normal", "#2a78d6"), ("Right after trim", "#eb6834"), ("After using it again", "#1baf7a")]
INK, MUTED, BG = "#0b0b0b", "#52514e", "#fcfcfb"
med = statistics.median


def rows(app, arm):
    return [r for r in ROWS if r["app"] == app and r["arm"] == arm]


def trimmed(app):
    """Median start, then start plus the median change from each run's own start."""
    g = rows(app, "trim")
    start = med(r["start"]["ram"] for r in g)
    return [start] + [start + med(r[p]["ram"] - r["start"]["ram"] for r in g) for p in ("away", "back")]


out = []


def text(x, y, s, size=22, fill=INK, weight=400, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}">{s}</text>')


def bar(x, y, w, h, color):
    out.append(f'<path d="M{x},{y}h{w - 4}q4,0 4,4v{h - 8}q0,4 -4,4h-{w - 4}z" fill="{color}"/>')


data = {name: trimmed(app) for app, name in APPS.items()}
total = [sum(v[i] for v in data.values()) for i in range(3)]
saved = [round(100 * (1 - total[i] / total[0])) for i in (1, 2)]

text(60, 70, f"Trimming idle apps: {saved[0]}% less RAM, still {saved[1]}% after reuse", 40, weight=700)
text(60, 108, "omarchy-app-sleep · totals of 5 native Linux apps · RAM per app in MiB (lower is better)", 22, MUTED)
x = 60
for label, color in SERIES:
    out.append(f'<rect x="{x}" y="132" width="18" height="18" rx="4" fill="{color}"/>')
    text(x + 28, 148, label, 20, MUTED)
    x += 75 + len(label) * 9.5

X0, SCALE, y = 300, 1.55, 180
for name, values in data.items():
    text(X0 - 20, y + 49, name, 22, anchor="end")
    for (_, color), v in zip(SERIES, values):
        bar(X0, y, v * SCALE, 28, color)
        text(X0 + v * SCALE + 10, y + 21, f"{v:.0f}", 19, MUTED)
        y += 30
    y += 30

# Second panel: a launch setting, no trimming involved.
out.append(f'<line x1="1100" y1="180" x2="1100" y2="{y - 30}" stroke="#e4e3df" stroke-width="2"/>')
text(1140, 205, "Bonus: software drawing", 28, weight=700)
text(1140, 238, "QT_QUICK_BACKEND=software", 19, MUTED)
text(1140, 264, "saves from the moment the app starts", 19, MUTED)
y2 = 310
for app in ("omawrite", "omacalc"):
    before, after = (round(med(r["start"]["ram"] for r in rows(app, arm))) for arm in ("default", "software renderer"))
    text(1140, y2, f"{APPS[app]}  −{100 * (1 - after / before):.0f}%", 24, weight=700)
    for label, v, color in (("normal", before, "#2a78d6"), ("software", after, "#6250d6")):
        y2 += 18
        bar(1140, y2, v * 0.7, 28, color)
        text(1140 + v * 0.7 + 10, y2 + 21, f"{v:.0f} {label}", 19, MUTED)
        y2 += 14
    y2 += 90
text(1140, y2 - 20, "Trade-off: the CPU draws instead of", 18, MUTED)
text(1140, y2 + 6, "the GPU. Smoothness and battery", 18, MUTED)
text(1140, y2 + 32, "not measured.", 18, MUTED)

text(60, 810, "One 7.2 GiB laptop, zram. Apps ran on an invisible test display. Medians: trim 4 runs, drawing setting 3. "
     "Usage = about 10 s of key presses.", 18, MUTED)
text(60, 838, "RAM = proportional memory (PSS) + swapped pages at their compressed size. github.com/Prof-bilal/omarchy-app-sleep", 18, MUTED)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="870" font-family="Liberation Sans, sans-serif">'
       f'<rect width="100%" height="100%" fill="{BG}"/>{"".join(out)}</svg>')
(HERE / "benchmark.svg").write_text(svg)
subprocess.run(["rsvg-convert", "-o", HERE / "benchmark.png", HERE / "benchmark.svg"], check=True)
assert saved == [38, 21], f"totals no longer match RESULTS.md: {saved}"
print({k: [round(v) for v in vals] for k, vals in data.items()}, [round(t) for t in total], saved)
