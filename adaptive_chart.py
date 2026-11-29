#!/usr/bin/env python3
"""Draw adaptive-benchmark.png from adaptive-results.jsonl and its summary. Needs rsvg-convert."""
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
ROWS = [json.loads(line) for line in (HERE / "adaptive-results.jsonl").read_text().splitlines()]
ARMS = json.loads((HERE / "adaptive-results-summary.json").read_text())["arms"]
APPS = {"anon": "Memory-only test app", "chromium": "Chromium, 6 tabs", "mixed": "Mixed test app",
        "file": "File-cache test app†"}
SERIES = {"never": ("Never trim", "#1baf7a"), "fixed": ("Fixed 5-min rule", "#2a78d6"),
          "adaptive": ("Adaptive", "#eb6834")}
INK, MUTED, BG, LINE = "#0b0b0b", "#52514e", "#fcfcfb", "#e4e3df"
# Measured by hand on the live desktop, 2026-11-29 (CPU per focus change, ms); no results file holds it.
FOCUS_MS = (34.4, 0.3)
out = []


def text(x, y, s, size=18, fill=INK, weight=400, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" '
               f'text-anchor="{anchor}">{s}</text>')


def bar(x, y, w, color, h=18):
    w = max(w, 4)
    out.append(f'<path d="M{x},{y}h{w - 4:.1f}q4,0 4,4v{h - 8}q0,4 -4,4h-{w - 4:.1f}z" fill="{color}"/>')


def panel(x, y, title, note, groups, width, form="{:,.0f}"):
    """groups: [(label, {arm: value})]. One shared scale per panel, bars from zero. Returns the bottom y."""
    text(x, y, title, 23, weight=700)
    text(x, y + 25, note, 16, MUTED)
    top = max(v for _, values in groups for v in values.values())
    x0, y = x + 190, y + 44
    for label, values in groups:
        text(x0 - 14, y + len(values) * 10 + 4, label, 17, anchor="end")
        for arm, v in values.items():
            bar(x0, y, v / top * width, SERIES[arm][1])
            text(x0 + max(v / top * width, 4) + 8, y + 14, form.format(v), 15, MUTED)
            y += 20
        y += 14
    return y


returns = {arm: [sum(r["latency_ms"] for r in ROWS if r["kind"] == "visit" and r["arm"] == arm and r["rep"] == rep)
                 / 1000 for rep in (0, 1)] for arm in SERIES}
trims = {arm: ARMS[arm]["trims"] for arm in ("fixed", "adaptive")}
quick = {arm: ARMS[arm]["quick_returns"] for arm in ("fixed", "adaptive")}
saved = {arm: ARMS[arm]["saved_mib_minutes"][0] for arm in ("fixed", "adaptive")}
kept = round(100 * saved["adaptive"] / saved["fixed"])
fewer = round(100 * (1 - trims["adaptive"] / trims["fixed"]))
assert (trims["fixed"], trims["adaptive"], kept, fewer) == (62, 25, 77, 60), (trims, kept, fewer)
assert [round(v, 1) for v in returns["fixed"] + returns["adaptive"]] == [42.8, 45.6, 24.2, 19.6], returns

text(60, 62, "Adaptive mode: quicker returns in total, but less RAM saved", 36, weight=700)
text(60, 96, "Learned idle limits against the fixed rule · throwaway test apps · times compressed 10× · "
     "2 runs of 15 minutes per mode · lower is better except RAM saved", 18, MUTED)
x = 60
for label, color in SERIES.values():
    out.append(f'<rect x="{x}" y="116" width="18" height="18" rx="4" fill="{color}"/>')
    text(x + 26, 131, label, 17, MUTED)
    x += 70 + len(label) * 8.5

left = panel(60, 180, "Total time spent returning", "Sum over 41-42 returns, seconds. Run 2 never-trim was hit by memory stalls",
             [(f"Run {rep + 1}", {a: returns[a][rep] for a in SERIES}) for rep in (0, 1)], 440, "{:.1f} s")
right = panel(820, 180, "Trims", f"Both runs. Adaptive made {fewer}% fewer",
              [("All trims", trims), ("Back soon after", quick)], 440)
right = panel(820, right + 30, "RAM saved (higher is better)",
              f"Run 1, MiB-minutes. Adaptive kept {kept}%; run 2 was unusable",
              [("Saved", saved)], 440)
y = max(left, right) + 34
out.append(f'<line x1="60" y1="{y - 24}" x2="1540" y2="{y - 24}" stroke="{LINE}" stroke-width="2"/>')
per_app = lambda key: [(name, {a: ARMS[a]["apps"][app][key] for a in SERIES}) for app, name in APPS.items()]
left = panel(60, y + 10, "Typical return (p50)", "Milliseconds", per_app("p50_ms"), 440)
right = panel(820, y + 10, "Slowest returns (p95)", "Milliseconds: a return that follows a trim costs about the same",
              per_app("p95_ms"), 440)
y = max(left, right) + 30
out.append(f'<line x1="60" y1="{y - 20}" x2="1540" y2="{y - 20}" stroke="{LINE}" stroke-width="2"/>')
text(60, y + 14, f"Separate fix, both modes: CPU per window focus change {FOCUS_MS[0]} ms → {FOCUS_MS[1]} ms", 23,
     weight=700)
text(60, y + 50, "Verdict: adaptive missed 5 of its pass criteria (p95, costly apps, RAM saved, controller CPU, "
     "cost estimate), so it is off by default.", 18, INK, 700)
text(60, y + 78, "† Slow even untrimmed: the system dropped its file cache itself. One 7.2 GiB laptop with zram; "
     "no real signed-in apps, memory pressure or 4 GB test.", 16, MUTED)
text(60, y + 102, "github.com/Prof-bilal/omarchy-app-sleep · docs/adaptive-sleep-benchmarks.md", 16, MUTED)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="{y + 134}" '
       f'font-family="Liberation Sans, sans-serif"><rect width="100%" height="100%" fill="{BG}"/>{"".join(out)}</svg>')
(HERE / "adaptive-benchmark.svg").write_text(svg)
subprocess.run(["rsvg-convert", "-o", HERE / "adaptive-benchmark.png", HERE / "adaptive-benchmark.svg"], check=True)
print("fewer trims", fewer, "kept savings", kept)
