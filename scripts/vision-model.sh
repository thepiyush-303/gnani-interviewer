#!/usr/bin/env bash
# The attention checks' face model (decisions.md Q23, D71), served from our own site so the
# candidate's browser never fetches code or models from elsewhere. Run by `make vision-model`
# (and `make setup`); safe to run again.
set -euo pipefail
cd "$(dirname "$0")/../apps/web"
out=public/mediapipe
mkdir -p "$out"
cp node_modules/@mediapipe/tasks-vision/wasm/vision_wasm_internal.{js,wasm} "$out"/
model="$out/face_landmarker.task"
if [ ! -s "$model" ]; then
  curl -fsSL --retry 3 -o "$model.tmp" \
    https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task
  mv "$model.tmp" "$model"
fi
ls -l "$out"
