#!/usr/bin/env python3
"""Tare thu cong gio TRONG; giu he so/GPIO va sao luu truoc khi doi moc 0."""
import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

PI_DIR = Path(__file__).resolve().parents[1] / "pi"
sys.path.insert(0, str(PI_DIR))
from fusion_weight import HX711Worker


def stable_zero(rows, now, factor):
    """Can 1,5 s mau lien tuc trong cua so 2 s, dao dong toi da 3 g."""
    rows = [row for row in rows if now - 2. <= row.stamp <= now]
    if (len(rows) < 12 or now - rows[-1].stamp > .2
            or rows[-1].stamp - rows[0].stamp < 1.5
            or any(b.stamp - a.stamp > .35 for a, b in zip(rows, rows[1:]))):
        return None
    values = [row.raw for row in rows]
    if (max(values) - min(values)) / abs(factor) > 3.:
        return None
    return float(statistics.median(values))


def save_zero(path, original, raw):
    if not math.isfinite(raw):
        raise ValueError("Mốc cân không hợp lệ")
    if json.loads(path.read_text(encoding="utf-8")) != original:
        raise RuntimeError("Cấu hình đã thay đổi; hãy chạy tare lại")
    updated = dict(original, zero_offset=raw)
    backup = path.with_name(path.name + "." + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".bak")
    with backup.open("x", encoding="utf-8") as stream:
        json.dump(original, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                          prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(updated, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return backup


def main():
    parser = argparse.ArgumentParser(description="Đưa cân giỏ trống về 0 g; dừng firmware trước khi chạy.")
    parser.add_argument("--calibration", type=Path, default=PI_DIR / "hx711_calibration.json")
    parser.add_argument("--empty", action="store_true", help="Xác nhận giỏ trống, đã bỏ tay và dừng firmware")
    args = parser.parse_args()
    if not args.empty:
        print("TARE | Cần dừng firmware, lấy hết hàng và bỏ tay khỏi giỏ; sau đó chạy với --empty.", flush=True)
        return 1
    path = args.calibration.resolve()
    original = json.loads(path.read_text(encoding="utf-8"))
    factor = float(original["calibration_factor"])
    offset = float(original["zero_offset"])
    if not math.isfinite(factor) or factor == 0 or not math.isfinite(offset):
        raise ValueError("Hệ số hoặc mốc cân không hợp lệ")
    print("TARE | Giữ giỏ trống và bỏ tay ra; đang chờ cân ổn định…", flush=True)
    worker = HX711Worker(path)
    try:
        # Bo mau luc bat dau; chi lay du lieu moi cua lan tare nay.
        time.sleep(2.)
        started = time.monotonic()
        deadline = started + 15.
        raw = None
        while time.monotonic() < deadline:
            now = time.monotonic()
            raw = stable_zero(worker.tracker.samples_since(started, now), now, factor)
            if raw is not None:
                break
            time.sleep(.1)
        if raw is None:
            print("TARE | Cân chưa ổn định hoặc mất tín hiệu; chưa thay đổi mốc 0.", flush=True)
            return 1
        backup = save_zero(path, original, raw)
        print(f"TARE | Đã đưa độ lệch {(raw - offset) / factor:+.1f} g về 0 g.", flush=True)
        print(f"TARE | Bản sao: {backup.name}. Có thể chạy lại firmware.", flush=True)
        return 0
    finally:
        worker.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("TARE | Đã dừng thao tác.", flush=True)
        raise SystemExit(1)
    except Exception as exc:
        print(f"TARE | Không hoàn tất: {exc}", flush=True)
        raise SystemExit(1)
