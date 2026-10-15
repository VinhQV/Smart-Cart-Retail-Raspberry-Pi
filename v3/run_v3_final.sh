#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -lt 1 ] || [[ "$1" != http://* && "$1" != https://* ]]; then
  echo 'Usage: bash v3/run_v3_final.sh BACKEND_URL [--show-ai] [extra V3 options]' >&2
  exit 2
fi
backend_url="$1"
shift
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$script_dir/run_v3.sh" \
  --backend-url "$backend_url" \
  --ai-policy realtime --identity-frames 1 --roi-retries 2 \
  --weight-reader process --weight-clock dma --no-weight-wake \
  "$@"
