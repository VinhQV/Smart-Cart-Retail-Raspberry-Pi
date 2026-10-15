#!/usr/bin/env python3
"""Measure actual camera capture rate alone and together, without AI or GUI."""
from runtime_paths import PI_DIR

import argparse
from contextlib import ExitStack
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import cv2

from fusion_hardware import CameraWorker
from camera_uvc import (CAM0, CAM2, add_camera_options, camera_buffers_for,
                        configure_cameras, validate_camera_options, v4l2)


def stop_process(process):
    if process.poll() is None:
        process.kill()
        process.wait(timeout=5)


def raw_command(source, args, name=None):
    device = f"/dev/video{source}" if str(source).isdecimal() else str(source)
    # The frames stay compressed: no JPEG decode, GUI, AI or image file writes.
    return ["v4l2-ctl", "--device", device,
            f"--set-fmt-video=width={args.width},height={args.height},pixelformat=MJPG",
            f"--set-parm={args.fps}", "--get-fmt-video", "--get-parm", "--list-ctrls",
            f"--stream-mmap={camera_buffers_for(args, name) if name else args.camera_buffers}", "--stream-poll",
            f"--stream-count={max(60, round(args.seconds * args.fps))}"]


def measure_raw(devices, args):
    if not shutil.which("v4l2-ctl"):
        raise RuntimeError("Install v4l-utils first: sudo apt install v4l-utils")
    # Run both processes concurrently when measuring the pair. Logs go to
    # temporary files, so stderr progress cannot fill a pipe and block capture.
    with ExitStack() as stack:
        jobs = []
        for name, source in devices:
            log = stack.enter_context(tempfile.TemporaryFile(mode="w+b"))
            process = subprocess.Popen(raw_command(source, args, name), stdout=log, stderr=subprocess.STDOUT)
            stack.callback(stop_process, process)
            jobs.append((name, process, log))
        deadline = time.monotonic() + max(20.0, args.seconds * 4 + 10)
        failures = []
        for name, process, log in jobs:
            timed_out = False
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
                stop_process(process)
            log.seek(0)
            print(f"\nRAW {name} (driver-reported streaming FPS):\n"
                  f"{log.read().decode('utf-8', errors='replace')}", flush=True)
            if timed_out or process.returncode:
                failures.append(f"{name}: {'timeout' if timed_out else f'exit {process.returncode}'}")
        if failures:
            raise RuntimeError("Raw capture failed: " + "; ".join(failures))


def measure(devices, seconds, width, height, fps, warmup=3.0, buffer_frames=4,
            report_controls=False, buffer_overrides=None):
    with ExitStack() as stack:
        cameras = []
        for name, path in devices:
            buffers = (buffer_overrides or {}).get(name, buffer_frames)
            camera = CameraWorker(name, path, width, height, fps, buffer_frames=buffers)
            stack.callback(camera.close)
            cameras.append((name, camera))
        time.sleep(warmup)  # Let exposure and the driver settle.
        if report_controls:
            for name, source in devices:
                print(f"{name} controls WHILE STREAMING:\n{v4l2(source, '--list-ctrls')}", flush=True)
        before = {}
        restarts = {}
        for name, camera in cameras:
            packet, _, error = camera.snapshot()
            if error or packet is None:
                raise RuntimeError(f"{name}: {error or 'no captured frames'}")
            before[name] = packet.sequence
            restarts[name] = camera.restarts()
        start = time.monotonic()
        time.sleep(seconds)
        elapsed = time.monotonic() - start
        for name, camera in cameras:
            packet, recent_fps, error = camera.snapshot()
            if error or packet is None or name not in before:
                raise RuntimeError(f"{name}: {error or 'no captured frames'}")
            restart_delta = camera.restarts() - restarts[name]
            age = time.monotonic() - packet.stamp
            if restart_delta or age > 1.0:
                raise RuntimeError(f"{name}: invalid measurement; reconnects={restart_delta}, "
                                   f"last_frame_age={age:.2f}s, "
                                   f"frames_received={packet.sequence - before[name]}; retry")
            actual_height, actual_width = packet.frame.shape[:2]
            if (actual_width, actual_height) != (width, height):
                raise RuntimeError(f"{name}: driver returned {actual_width}x{actual_height}, not {width}x{height}")
            average = (packet.sequence - before[name]) / elapsed
            print(f"RESULT {name}: average={average:.1f} fps, "
                  f"recent={recent_fps:.1f} fps, frames={packet.sequence-before[name]}",
                  flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cam0", default=CAM0)
    parser.add_argument("--cam2", default=CAM2)
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--raw-usb", action="store_true",
                        help="Measure compressed MJPG directly with v4l2-ctl, without OpenCV decoding")
    add_camera_options(parser)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0 or min(args.width, args.height, args.fps) < 1:
        parser.error("Invalid duration or camera settings")
    validate_camera_options(parser, args)
    if Path(args.cam0).resolve() == Path(args.cam2).resolve():
        parser.error("Select two different camera devices")
    cv2.setNumThreads(args.opencv_threads)
    configure_cameras(args)
    if args.raw_usb:
        print("RAW CAM0 ALONE", flush=True)
        measure_raw([("cam0", args.cam0)], args)
        print("RAW CAM2 ALONE", flush=True)
        measure_raw([("cam2", args.cam2)], args)
        print("RAW BOTH CAMERAS", flush=True)
        measure_raw([("cam0", args.cam0), ("cam2", args.cam2)], args)
        return
    measurement_options = {
        "buffer_frames": args.camera_buffers,
        "buffer_overrides": {name: camera_buffers_for(args, name) for name in ("cam0", "cam2")},
        "report_controls": args.camera_report,
    }
    print("CAM0 ALONE", flush=True)
    measure([("cam0", args.cam0)], args.seconds, args.width, args.height, args.fps,
            **measurement_options)
    print("CAM2 ALONE", flush=True)
    measure([("cam2", args.cam2)], args.seconds, args.width, args.height, args.fps,
            **measurement_options)
    print("BOTH CAMERAS", flush=True)
    measure([("cam0", args.cam0), ("cam2", args.cam2)],
            args.seconds, args.width, args.height, args.fps,
            **measurement_options)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"Camera probe failed: {exc}")
