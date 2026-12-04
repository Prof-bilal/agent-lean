#!/usr/bin/env bash
set -euo pipefail

out_dir="$(dirname "$0")"
cd "$out_dir"

for scene in scene-01 scene-02 scene-03 scene-04 scene-05; do
  rsvg-convert -w 1920 -h 1080 "$scene.svg" -o "$scene.png"
done

ffmpeg -y -loglevel error \
  -loop 1 -t 4.8 -i scene-01.png \
  -loop 1 -t 4.8 -i scene-02.png \
  -loop 1 -t 4.8 -i scene-03.png \
  -loop 1 -t 4.8 -i scene-04.png \
  -loop 1 -t 4.8 -i scene-05.png \
  -filter_complex "[0:v]fps=25,format=yuv420p[v0];[1:v]fps=25,format=yuv420p[v1];[2:v]fps=25,format=yuv420p[v2];[3:v]fps=25,format=yuv420p[v3];[4:v]fps=25,format=yuv420p[v4];[v0][v1][v2][v3][v4]concat=n=5:v=1:a=0[v]" \
  -map "[v]" -r 25 -c:v libx264 -crf 20 -movflags +faststart browser-lean-latest-update.mp4

ffprobe -v error -show_entries format=duration:stream=width,height,r_frame_rate -of default=noprint_wrappers=1 browser-lean-latest-update.mp4
