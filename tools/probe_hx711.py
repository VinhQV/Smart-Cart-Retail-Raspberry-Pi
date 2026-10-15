#!/usr/bin/env python3
"""Measure live HX711 signal quality without changing calibration or cart."""
from runtime_paths import PI_DIR

import argparse
import json
import math
import statistics
import time
from pathlib import Path

from fusion_weight import HX711Worker


def describe(tracker, now, offset):
    rows = tracker.samples_since(now - 2., now)
    plateau = tracker.current(now)
    if not rows:
        return "NO SIGNAL | chưa có mẫu cân mới"
    intervals = [b.stamp - a.stamp for a, b in zip(rows, rows[1:])]
    span = rows[-1].stamp - rows[0].stamp
    rate = (len(rows) - 1) / span if span > 0 else 0.
    age = now - rows[-1].stamp
    last = (rows[-1].raw - offset) / tracker.factor
    stable = ((plateau.raw - offset) / tracker.factor if plateau else None)
    recent = [row.raw for row in rows if row.stamp >= rows[-1].stamp - .55]
    spread = (max(recent) - min(recent)) / abs(tracker.factor)
    jitter = statistics.pstdev(recent) / abs(tracker.factor)
    maximum_gap = max(intervals, default=0.)
    state = (f"ổn định {stable:+.1f}g" if plateau else "chờ ổn định")
    return (f"{rate:.1f} mẫu/s | mới nhất {age:.3f}s | raw {last:+.1f}g | {state} | "
            f"dao động {spread:.1f}g | SD {jitter:.1f}g | gap {maximum_gap:.3f}s")


def main():
    parser = argparse.ArgumentParser(description=(
        "Đo tín hiệu HX711; dừng firmware trước khi chạy. Không tự tare."))
    parser.add_argument("--calibration", type=Path, default=PI_DIR / "hx711_calibration.json")
    parser.add_argument("--seconds", type=float, default=30.)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("--seconds phải là số dương hữu hạn")
    calibration = json.loads(args.calibration.read_text(encoding="utf-8"))
    offset = float(calibration["zero_offset"])
    if not math.isfinite(offset):
        parser.error("zero_offset không hợp lệ")
    print("CÂN | Đang đo; bỏ tay khỏi giỏ để đo độ rung, sau đó thử đặt/lấy một món.", flush=True)
    worker = HX711Worker(args.calibration)
    try:
        started = time.monotonic()
        while time.monotonic() - started < args.seconds:
            now = time.monotonic()
            print(f"{now-started:5.1f}s | {describe(worker.tracker, now, offset)} | "
                  f"clock_faults={worker.clock_faults} | timeouts={worker.ready_timeouts} | "
                  f"resets={worker.adc_resets} | saturated={worker.saturated_samples} | "
                  f"error={worker.last_error or 'none'}", flush=True)
            time.sleep(.5)
    finally:
        worker.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("CÂN | Đã dừng đo.", flush=True)
