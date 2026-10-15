#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if ! grep -aq 'Raspberry Pi 4' /proc/device-tree/model; then
  echo 'HX711 DMA setup supports Raspberry Pi 4 only.' >&2
  exit 1
fi
if ! command -v pigpiod >/dev/null 2>&1; then
  echo 'Installing pigpiod for hardware-timed GPIO.'
  sudo apt-get install -y pigpiod
fi
python_bin="$HOME/smartcart-litert/.venv/bin/python"
if [ ! -x "$python_bin" ]; then
  echo "Missing runtime Python: $python_bin" >&2
  exit 1
fi
if ! "$python_bin" -c 'import pigpio' >/dev/null 2>&1; then
  "$python_bin" -m pip install pigpio
fi
if ! timeout 12s "$python_bin" "$script_dir/pigpio_connection.py" >/dev/null 2>&1; then
  if pgrep -x pigpiod >/dev/null; then
    echo 'pigpiod already exists; checking both loopback addresses without starting a duplicate.'
  else
    sudo pigpiod -l
  fi
fi
if ! timeout 12s "$python_bin" "$script_dir/pigpio_connection.py" --wait-seconds 5; then
  pgrep -a pigpiod || true
  ss -ltn '( sport = :8888 )' || true
  echo 'pigpiod not ready. Stop V3 and inspect daemon startup errors; do not delete an active PID file.' >&2
  exit 1
fi
echo 'HX711 DMA ready. Calibration unchanged. Start V3 with --weight-clock dma.'
