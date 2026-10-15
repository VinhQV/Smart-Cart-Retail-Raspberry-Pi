#!/usr/bin/env python3
"""Preview two USB cameras and save unmodified 640x480 dataset image pairs."""
from runtime_paths import PI_DIR

import argparse
from contextlib import ExitStack
import csv
from datetime import datetime
from pathlib import Path
import time

import cv2
import numpy as np

from fusion_hardware import CameraWorker
from camera_uvc import (CAM0, CAM2, add_camera_options, camera_buffers_for,
                        configure_cameras, validate_camera_options)


WIDTH, HEIGHT = 640, 480
WINDOW = "Dataset 640x480 | SPACE/S: save both | G: grid | Q/ESC: quit"


def frame_problem(packet, error, now):
    if error:
        return error
    if packet is None:
        return "Waiting for camera"
    if now - packet.stamp > 1.0:
        return "Camera frame is stale"
    height, width = packet.frame.shape[:2]
    if (width, height) != (WIDTH, HEIGHT):
        return f"Driver returned {width}x{height}; need 640x480"
    return None


def preview(name, packet, fps, problem, grid):
    # Draw only on a copy: dataset files never contain UI text or grid lines.
    frame = (packet.frame.copy() if packet is not None and problem is None
             else np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8))
    if grid:
        for x in (WIDTH // 3, 2 * WIDTH // 3):
            cv2.line(frame, (x, 0), (x, HEIGHT - 1), (0, 255, 255), 1)
        for y in (HEIGHT // 3, 2 * HEIGHT // 3):
            cv2.line(frame, (0, y), (WIDTH - 1, y), (0, 255, 255), 1)
    cv2.rectangle(frame, (0, 0), (WIDTH - 1, 38), (0, 0, 0), -1)
    cv2.putText(frame, f"{name} | 640x480 | {fps:.1f} FPS", (10, 26),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 0), 1, cv2.LINE_AA)
    if problem:
        cv2.putText(frame, problem[:65], (10, HEIGHT // 2),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 0, 255), 1, cv2.LINE_AA)
    return frame


def save_pair(session, packets, writer, manifest, number):
    pair_id = f"{number:06d}_{datetime.now():%Y%m%d_%H%M%S_%f}"
    paths = [session / name / f"{pair_id}.jpg" for name in ("cam0", "cam2")]
    written = []
    try:
        for path, packet in zip(paths, packets):
            # Track the current target too, in case a failed write leaves a partial file.
            written.append(path)
            if not cv2.imwrite(str(path), packet.frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
                raise OSError(f"Cannot write {path}")
    except Exception:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    writer.writerow([pair_id, *(str(path.relative_to(session)) for path in paths),
                     *(packet.sequence for packet in packets),
                     *(f"{packet.stamp:.6f}" for packet in packets),
                     f"{abs(packets[0].stamp - packets[1].stamp) * 1000:.1f}"])
    manifest.flush()
    print(f"Saved pair {number}: {paths[0].name}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cam0", default=CAM0, help="Cart camera device path or index")
    parser.add_argument("--cam2", default=CAM2, help="Gate camera device path or index")
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--preview-fps", type=int, default=15,
                        help="GUI refresh rate; camera capture continues independently at --fps")
    parser.add_argument("--output", type=Path, default=Path("dataset_capture"))
    parser.add_argument("--interval", type=float, default=0,
                        help="Auto-save interval in seconds; 0 means manual capture")
    add_camera_options(parser)
    args = parser.parse_args()
    if min(args.fps, args.preview_fps) < 1 or not np.isfinite(args.interval) or args.interval < 0:
        parser.error("FPS must be positive; interval must be finite and nonnegative")
    validate_camera_options(parser, args)
    if Path(args.cam0).resolve() == Path(args.cam2).resolve():
        parser.error("Select two different camera devices")
    cv2.setNumThreads(args.opencv_threads)
    configure_cameras(args)

    session = args.output.resolve() / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    with ExitStack() as stack:
        cameras = []
        for name, source in (("cam0", args.cam0), ("cam2", args.cam2)):
            camera = CameraWorker(name, source, WIDTH, HEIGHT, args.fps,
                                  buffer_frames=camera_buffers_for(args, name))
            stack.callback(camera.close)
            cameras.append(camera)
        stack.callback(cv2.destroyAllWindows)
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_GUI_NORMAL)
        cv2.resizeWindow(WINDOW, WIDTH * 2, HEIGHT)
        for name in ("cam0", "cam2"):
            (session / name).mkdir(parents=True, exist_ok=False)
        manifest = stack.enter_context((session / "pairs.csv").open("w", newline="", encoding="utf-8"))
        writer = csv.writer(manifest)
        writer.writerow(["pair_id", "cam0_file", "cam2_file", "cam0_sequence", "cam2_sequence",
                         "cam0_monotonic_seconds", "cam2_monotonic_seconds", "capture_gap_ms"])
        manifest.flush()
        print(f"Output: {session}\nSPACE/S: save both | G: grid | Q/ESC: quit", flush=True)
        grid, count, last_saved = False, 0, None
        next_capture = time.monotonic() + max(2.0, args.interval)
        next_preview = 0.0
        while True:
            snapshots = [camera.snapshot() for camera in cameras]
            now = time.monotonic()
            problems = [frame_problem(packet, error, now) for packet, _, error in snapshots]
            if now >= next_preview:
                panels = [preview(name, packet, fps, problem, grid)
                          for name, (packet, fps, _), problem in
                          zip(("CAM0 CART", "CAM2 GATE"), snapshots, problems)]
                cv2.imshow(WINDOW, np.hstack(panels))
                next_preview = now + 1.0 / args.preview_fps
            key = cv2.waitKey(5) & 0xff
            if key in (ord("q"), ord("Q"), 27) or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key in (ord("g"), ord("G")):
                grid = not grid
            automatic = args.interval > 0 and now >= next_capture
            manual = key in (32, ord("s"), ord("S"))
            if manual or automatic:
                if any(problems):
                    if manual:
                        print(f"Cannot save: {problems}", flush=True)
                    continue
                packets = [snapshot[0] for snapshot in snapshots]
                sequences = tuple(packet.sequence for packet in packets)
                if last_saved is not None and any(a == b for a, b in zip(sequences, last_saved)):
                    continue
                save_pair(session, packets, writer, manifest, count + 1)
                count += 1
                last_saved = sequences
                next_capture = now + args.interval
        print(f"Done: {count} pairs ({count * 2} images) in {session}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (RuntimeError, OSError, cv2.error) as exc:
        raise SystemExit(f"Capture failed: {exc}")
