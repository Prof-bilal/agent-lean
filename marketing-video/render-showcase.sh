#!/usr/bin/env bash
set -euo pipefail

root="$(dirname "$0")"
cd "$root"

voice_dir="/tmp/agent-lean-piper-voices"
voice_model="$voice_dir/en_US-lessac-medium.onnx"
/tmp/agent-lean-piper312/bin/piper -m "$voice_model" -i showcase-script.txt -f showcase-voice.wav --sentence-silence 0.60

for scene in fun-01 fun-02 fun-03 fun-04 fun-05 fun-06 fun-07 fun-08; do
  rsvg-convert -w 1920 -h 1080 "$scene.svg" -o "$scene.png"
done

ffmpeg -y -loglevel error \
  -loop 1 -t 7.5 -i fun-01.png \
  -loop 1 -t 7.5 -i fun-02.png \
  -loop 1 -t 7.5 -i fun-03.png \
  -loop 1 -t 7.5 -i fun-04.png \
  -loop 1 -t 7.5 -i fun-05.png \
  -loop 1 -t 7.5 -i fun-06.png \
  -loop 1 -t 7.5 -i fun-07.png \
  -loop 1 -t 7.5 -i fun-08.png \
  -i showcase-voice.wav \
  -filter_complex "[0:v]fps=25,format=yuv420p[v0];[1:v]fps=25,format=yuv420p[v1];[2:v]fps=25,format=yuv420p[v2];[3:v]fps=25,format=yuv420p[v3];[4:v]fps=25,format=yuv420p[v4];[5:v]fps=25,format=yuv420p[v5];[6:v]fps=25,format=yuv420p[v6];[7:v]fps=25,format=yuv420p[v7];[v0][v1][v2][v3][v4][v5][v6][v7]concat=n=8:v=1:a=0[v]" \
  -map "[v]" -map 8:a -t 60 -r 25 -c:v libx264 -crf 20 -c:a aac -b:a 128k -movflags +faststart browser-lean-showcase-60s.mp4

ffprobe -v error -show_entries format=duration:stream=width,height,codec_name,pix_fmt -of default=noprint_wrappers=1 browser-lean-showcase-60s.mp4
