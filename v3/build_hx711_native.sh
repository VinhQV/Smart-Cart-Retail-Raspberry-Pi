#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! grep -aq 'Raspberry Pi 4' /proc/device-tree/model; then
  echo 'Native HX711 build supports Raspberry Pi 4 only.' >&2
  exit 1
fi
if ! command -v cc >/dev/null 2>&1; then
  echo 'Missing C compiler. Install: sudo apt-get install build-essential' >&2
  exit 1
fi
if [ ! -r /dev/gpiomem ] || [ ! -w /dev/gpiomem ]; then
  echo 'Need read/write access to /dev/gpiomem (gpio group).' >&2
  exit 1
fi
temporary="$(mktemp "$script_dir/.hx711_native.XXXXXX.so")"
test_binary="$(mktemp "$script_dir/.hx711_test.XXXXXX")"
trap 'rm -f -- "$temporary" "$test_binary"' EXIT
cc -std=c11 -O2 -Wall -Wextra -Werror \
  "$script_dir/../tests/hx711_native_test.c" -o "$test_binary"
chmod u+x "$test_binary"
"$test_binary"
cc -std=c11 -O2 -Wall -Wextra -Werror -fPIC -shared \
  "$script_dir/hx711_native.c" -o "$temporary"
mv -- "$temporary" "$script_dir/libhx711_native.so"
echo 'HX711 native library built. Calibration unchanged.'
