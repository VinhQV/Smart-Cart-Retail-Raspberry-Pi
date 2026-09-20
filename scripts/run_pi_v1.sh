#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PI_DIR="${REPO_DIR}/pi"

: "${BACKEND_URL:?Set BACKEND_URL, for example http://192.168.1.36:8000}"
: "${GM65_PORT:?Set GM65_PORT to a /dev/serial/by-id/... path}"
: "${CAMERA_PATH:?Set CAMERA_PATH to a /dev/v4l/by-id/...-video-index0 path}"

MODEL_PATH="${MODEL_PATH:-${PI_DIR}/models/best_4.tflite}"
PYTHON_BIN="${PYTHON_BIN:-python}"

cd "${PI_DIR}"
exec "${PYTHON_BIN}" -u gm65_ai_presence_online.py \
  --backend-url "${BACKEND_URL}" \
  --port "${GM65_PORT}" \
  --camera "${CAMERA_PATH}" \
  --width "${CAMERA_WIDTH:-640}" \
  --height "${CAMERA_HEIGHT:-480}" \
  --model "${MODEL_PATH}" \
  --add-conf "${ADD_CONF:-0.85}" \
  --stable-frames "${STABLE_FRAMES:-1}" \
  --startup-clear-frames "${STARTUP_CLEAR_FRAMES:-1}" \
  --show-ai

