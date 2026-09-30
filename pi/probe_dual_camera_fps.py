#!/usr/bin/env python3
"""Measure actual camera capture rate alone and together, without AI or GUI."""

import argparse
from contextlib import ExitStack
import time

from fusion_hardware import CameraWorker


def measure(devices, seconds, width, height, fps):
    with ExitStack() as stack:
        cameras = []
        for name, path in devices:
            camera = CameraWorker(name, path, width, height, fps)
            stack.callback(camera.close)
            cameras.append((name, camera))
        time.sleep(1.0)  # Let exposure and the driver settle.
        before = {}
        for name, camera in cameras:
            packet, _, error = camera.snapshot()
            if error or packet is None:
                raise RuntimeError(f"{name}: {error or 'no captured frames'}")
            before[name] = packet.sequence
        start = time.monotonic()
        time.sleep(seconds)
        elapsed = time.monotonic() - start
        for name, camera in cameras:
            packet, recent_fps, error = camera.snapshot()
            if error or packet is None or name not in before:
                raise RuntimeError(f"{name}: {error or 'no captured frames'}")
            average = (packet.sequence - before[name]) / elapsed
            print(f"RESULT {name}: average={average:.1f} fps, "
                  f"recent={recent_fps:.1f} fps, frames={packet.sequence-before[name]}",
                  flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cam0", required=True)
    parser.add_argument("--cam2", required=True)
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=int, default=30)
    args = parser.parse_args()
    if args.seconds <= 0 or min(args.width, args.height, args.fps) < 1:
        parser.error("Invalid duration or camera settings")
    print("CAM0 ALONE", flush=True)
    measure([("cam0", args.cam0)], args.seconds, args.width, args.height, args.fps)
    print("CAM2 ALONE", flush=True)
    measure([("cam2", args.cam2)], args.seconds, args.width, args.height, args.fps)
    print("BOTH CAMERAS", flush=True)
    measure([("cam0", args.cam0), ("cam2", args.cam2)],
            args.seconds, args.width, args.height, args.fps)


if __name__ == "__main__":
    main()
