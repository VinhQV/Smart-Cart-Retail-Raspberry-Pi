#!/usr/bin/env bash
set -euo pipefail
# No URL by default. Accept the earlier positional URL for compatibility.
online_options=()
if [ "$#" -gt 0 ] && [[ "$1" == http://* || "$1" == https://* ]]; then
  online_options=(--backend-url "$1")
  shift
fi
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$script_dir/../pi"
source "$HOME/smartcart-litert/.venv/bin/activate"
exec python -u ../v3/run.py \
  "${online_options[@]}" \
  --cart-camera '/dev/v4l/by-id/usb-046d_Brio_100_2450APMQWRE8-video-index0' \
  --gate-camera '/dev/v4l/by-id/usb-Jieli_Technology_USB_Composite_Device-video-index0' \
  --width 640 --height 480 --fps 30 --threads 3 \
  --tof-xshut-gpios 17 27 22 --tof-max-mm 500 --tof-hits 2 --tof-clear 5 --tof-poll .05 \
  --no-weight-wake \
  "$@"
