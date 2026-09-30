#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PI_DIR="${REPO_DIR}/pi"

: "${BACKEND_URL:?Set BACKEND_URL to the V1 backend URL}"
: "${GM65_PORT:?Set GM65_PORT to /dev/serial/by-id/...}"
: "${CART_CAMERA:?Set CART_CAMERA to the full-cart V4L2 device}"

PYTHON_BIN="${PYTHON_BIN:-python3}"
GATE_CAMERA="${GATE_CAMERA:-2}"
GATE_CSI="${GATE_CSI:-0}"
CSI_ARG=()
if [[ "${GATE_CSI}" == "1" ]]; then
  CSI_ARG=(--gate-csi)
fi

cd "${PI_DIR}"
exec "${PYTHON_BIN}" -u gm65_tof_dual_online_v2.py \
  --backend-url "${BACKEND_URL}" \
  --port "${GM65_PORT}" \
  --cart-camera "${CART_CAMERA}" \
  --gate-camera "${GATE_CAMERA}" \
  --width "${CAMERA_WIDTH:-640}" \
  --height "${CAMERA_HEIGHT:-480}" \
  --fps "${CAMERA_FPS:-30}" \
  --tof-max-mm "${TOF_MAX_MM:-600}" \
  --cart-conf "${CART_CONF:-0.90}" \
  --gate-conf "${GATE_CONF:-0.80}" \
  "${CSI_ARG[@]}" "$@"
