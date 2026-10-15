#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: bash run_fast_add_2of3.sh BACKEND_URL [extra V2 options]" >&2
  exit 2
fi

backend_url="$1"
shift
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$script_dir"
source "$HOME/smartcart-litert/.venv/bin/activate"

exec python -u gm65_tof_fast_add_2of3.py \
  --backend-url "$backend_url" \
  --port "/dev/serial/by-id/usb-USBKey_Chip_USBKey_Module_202730041341-if00" \
  --cart-camera "/dev/v4l/by-id/usb-046d_Brio_100_2450APMQWRE8-video-index0" \
  --gate-camera "/dev/v4l/by-id/usb-Jieli_Technology_USB_Composite_Device-video-index0" \
  --cart-model "models/best_4.tflite" \
  --gate-model "models/gate_v5_candidate.tflite" \
  --weight-calibration "hx711_calibration.json" \
  --width 640 --height 480 --fps 30 \
  --tof-xshut-gpios 17 27 22 \
  --tof-max-mm 500 --tof-hits 2 --tof-clear 5 --tof-poll 0.05 \
  --cart-conf 0.90 --gate-conf 0.80 \
  "$@"
