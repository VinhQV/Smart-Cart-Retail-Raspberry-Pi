#!/usr/bin/env python3
"""Probe the V3 process reader without AI; never changes calibration."""
import argparse
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
from scale_process import ProcessScale, reserve_scale_cpu, scale_diagnostics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calibration", type=Path, default=ROOT / "pi/hx711_calibration.json")
    parser.add_argument("--seconds", type=float, default=20.)
    parser.add_argument("--weight-clock", choices=("dma", "native", "python"), default="dma")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("seconds must be positive and finite")
    calibration = json.loads(args.calibration.read_text(encoding="utf-8"))
    offset = float(calibration["zero_offset"])
    if not math.isfinite(offset):
        parser.error("Invalid zero_offset")
    cpu, restore = reserve_scale_cpu() if args.weight_clock in ("native", "dma") else (None, lambda: None)
    worker = None
    try:
        worker = ProcessScale(args.calibration, clock_backend=args.weight_clock, cpu=cpu)
        deadline = time.monotonic()+args.seconds
        print("CÂN | Dừng V3 trước khi probe; giữ giỏ trống, sau đó thử đặt/lấy một món.", flush=True)
        while time.monotonic() < deadline:
            now = time.monotonic()
            plateau = worker.tracker.current(now)
            rows = worker.tracker.samples_since(now-2., now)
            rate = ((len(rows)-1)/(rows[-1].stamp-rows[0].stamp) if len(rows)>1 else 0.)
            state = (f"{(plateau.raw-offset)/worker.tracker.factor:+.1f} g | ổn định" if plateau
                     else "chờ cân ổn định/mẫu mới")
            print(f"CÂN | {state} | {rate:.1f} mẫu/s | {scale_diagnostics(worker)}", flush=True)
            time.sleep(.5)
    finally:
        if worker is not None:
            worker.close()
        restore()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(f"Scale probe failed: {exc}") from None
