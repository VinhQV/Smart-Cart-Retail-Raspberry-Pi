"""Measure the existing two-model ADD workload on the Raspberry Pi.

Run with the cart application stopped, using its same LiteRT virtualenv.
This changes no model, threshold, camera setting, or cart state.
"""
from runtime_paths import PI_DIR

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import statistics
import time

import cv2
import numpy as np

from gate_detector import LiteRTDetector
from cart_detector import ProductDetector
from product_labels import CLASS_NAMES_11


HERE = PI_DIR


def run_workload(frame, gate, cart, gate_calls, cart_calls):
    def run_gate():
        started = time.perf_counter()
        for _ in range(gate_calls):
            gate.detect(frame, gate.size, .4)
        return time.perf_counter() - started

    def run_cart():
        started = time.perf_counter()
        for _ in range(cart_calls):
            cart.detect(frame)
        return time.perf_counter() - started

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        gate_future = pool.submit(run_gate)
        cart_future = pool.submit(run_cart)
        gate_seconds = gate_future.result()
        cart_seconds = cart_future.result()
    return time.perf_counter() - started, gate_seconds, cart_seconds


def main():
    parser = argparse.ArgumentParser(description="Benchmark SmartCart ADD inference on this Pi")
    parser.add_argument("--gate-model", type=Path, default=HERE / "models/best_taycamvat.tflite")
    parser.add_argument("--cart-model", type=Path, default=HERE / "models/best_4.tflite")
    parser.add_argument("--image", type=Path, help="Optional 640x480 captured camera frame")
    parser.add_argument("--threads", type=int, nargs="+", default=[1, 2, 3, 4])
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--gate-calls", type=int, default=14)
    parser.add_argument("--cart-calls", type=int, default=6)
    args = parser.parse_args()
    if args.runs < 1 or args.gate_calls < 1 or args.cart_calls < 1 or any(t < 1 for t in args.threads):
        parser.error("runs, calls and threads must be positive")

    if args.image:
        frame = cv2.imread(str(args.image))
        if frame is None:
            parser.error(f"Cannot read image: {args.image}")
        frame = cv2.resize(frame, (640, 480))
    else:
        # Only timing is used; classes predicted on this synthetic frame are irrelevant.
        frame = np.random.default_rng(0).integers(0, 256, (480, 640, 3), dtype=np.uint8)

    print(f"LiteRT ADD workload: CAM2 {args.gate_calls} calls + "
          f"CAM0 {args.cart_calls} calls in parallel")
    print("Stop the live cart app while measuring. Compare wall time, not model load time.")
    for threads in args.threads:
        gate = LiteRTDetector(args.gate_model, threads=threads)
        cart = ProductDetector(str(args.cart_model), threads, .5, .5,
                               class_names=CLASS_NAMES_11)
        gate.detect(frame, gate.size, .4)
        cart.detect(frame)
        measurements = [run_workload(frame, gate, cart, args.gate_calls, args.cart_calls)
                        for _ in range(args.runs)]
        wall, gate_time, cart_time = map(statistics.median, zip(*measurements))
        print(f"threads={threads} | wall={wall:.2f}s | CAM2={gate_time:.2f}s "
              f"({gate_time / args.gate_calls:.3f}s/frame) | CAM0={cart_time:.2f}s "
              f"({cart_time / args.cart_calls:.3f}s/frame)", flush=True)


if __name__ == "__main__":
    main()
