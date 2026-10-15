#!/usr/bin/env python3
"""Capture CAM2 and inspect raw YOLO11 TFLite scores without modifying the cart.

Stop the V2 application before running. Hold a labelled product with your hand
in the camera view while the diagnostic samples frames. No backend requests.
"""
import argparse
from pathlib import Path
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
from product_labels import CLASS_NAMES_11


def input_tensor(frame, detail):
    shape = tuple(int(n) for n in detail["shape"])
    if len(shape) != 4 or shape[0] != 1:
        raise ValueError(f"Unsupported input shape {shape}")
    nhwc = shape[-1] == 3
    if not nhwc and shape[1] != 3:
        raise ValueError(f"Unsupported image channel layout {shape}")
    height, width = (shape[1], shape[2]) if nhwc else (shape[2], shape[3])
    scale = min(width / frame.shape[1], height / frame.shape[0])
    resized = cv2.resize(frame, (round(frame.shape[1] * scale), round(frame.shape[0] * scale)))
    image = np.full((height, width, 3), 114, dtype=np.uint8)
    y, x = (height-resized.shape[0]) // 2, (width-resized.shape[1]) // 2
    image[y:y+resized.shape[0], x:x+resized.shape[1]] = resized
    image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.
    if not nhwc:
        image = image.transpose(2, 0, 1)
    image = image[None]
    dtype = np.dtype(detail["dtype"])
    if np.issubdtype(dtype, np.integer):
        quant_scale, zero = detail["quantization"]
        if quant_scale <= 0:
            raise ValueError("Integer input has no usable per-tensor quantization")
        bounds = np.iinfo(dtype)
        image = np.clip(np.round(image / quant_scale + zero), bounds.min, bounds.max)
    return image.astype(dtype)


def output_scores(raw, detail):
    value = raw.astype(np.float32)
    if np.issubdtype(raw.dtype, np.integer):
        quant_scale, zero = detail["quantization"]
        if quant_scale <= 0:
            raise ValueError("Integer output has no usable per-tensor quantization")
        value = (value - zero) * quant_scale
    value = np.squeeze(value)
    channels = 4 + len(CLASS_NAMES_11)
    if value.ndim != 2:
        return None
    if value.shape[0] == channels:
        value = value.T
    elif value.shape[1] != channels:
        return None
    return value[:, 4:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=ROOT / "pi/models/gate_v5_candidate.tflite")
    parser.add_argument("--camera", default="/dev/v4l/by-id/usb-Jieli_Technology_USB_Composite_Device-video-index0")
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--frames", type=int, default=6)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "pi/data/gate_diagnostic")
    args = parser.parse_args()
    if not args.model.is_file() or min(args.threads, args.frames) < 1:
        parser.error("Missing model or invalid threads/frames")
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:
            from tensorflow.lite import Interpreter
    interpreter = Interpreter(model_path=str(args.model), num_threads=args.threads)
    interpreter.allocate_tensors()
    inputs, outputs = interpreter.get_input_details(), interpreter.get_output_details()
    if len(inputs) != 1:
        raise ValueError("This diagnostic expects one image input")
    for kind, details in (("INPUT", inputs), ("OUTPUT", outputs)):
        for detail in details:
            print(f"{kind} | {detail['name']} | shape={tuple(detail['shape'])} | "
                  f"dtype={detail['dtype']} | quant={detail['quantization']}", flush=True)
    print(f"LABELS | {dict(enumerate(CLASS_NAMES_11))}", flush=True)
    print("Expected decoder format: YOLO11 boxes + 11 class scores, no objectness column.")
    device = int(args.camera) if args.camera.isdigit() else args.camera
    camera = cv2.VideoCapture(device, cv2.CAP_V4L2)
    try:
        if not camera.isOpened():
            raise RuntimeError(f"Cannot open camera {args.camera}; stop V2 first")
        camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        camera.set(cv2.CAP_PROP_FPS, 30)
        camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        print("Hold a product with your hand in CAM2 view now. Sampling starts in 3 seconds.", flush=True)
        until = time.monotonic() + 3.
        while time.monotonic() < until:
            camera.read()
        for index in range(args.frames):
            # Grab queued USB frames so each sample reflects a recent view.
            for _ in range(3):
                camera.grab()
            ok, frame = camera.read()
            if not ok or frame is None:
                raise RuntimeError("Camera returned no image")
            path = args.output_dir / f"gate_{index+1:02d}.jpg"
            if not cv2.imwrite(str(path), frame):
                raise RuntimeError(f"Cannot save {path}")
            interpreter.set_tensor(inputs[0]["index"], input_tensor(frame, inputs[0]))
            started = time.monotonic()
            interpreter.invoke()
            print(f"FRAME {index+1} | invoke={time.monotonic()-started:.3f}s | image={path}", flush=True)
            for detail in outputs:
                raw = interpreter.get_tensor(detail["index"])
                finite = raw[np.isfinite(raw)]
                extent = f"{float(finite.min()):.6g}..{float(finite.max()):.6g}" if finite.size else "none"
                print(f"RAW | shape={raw.shape} | range={extent} | nonfinite={raw.size-finite.size}", flush=True)
                scores = output_scores(raw, detail)
                if scores is None:
                    print("FORMAT MISMATCH | expected 4 + 11 channels; inspect model export/labels before changing thresholds.", flush=True)
                    continue
                if not np.isfinite(scores).all():
                    print("INVALID | NaN/Inf in class scores", flush=True)
                    continue
                best = scores.max(axis=0)
                top = sorted(enumerate(best), key=lambda row: row[1], reverse=True)[:4]
                print("CLASS MAX | " + ", ".join(
                    f"{CLASS_NAMES_11[label]}={float(score):.4f}" for label, score in top), flush=True)
        print("Send CLASS MAX, INPUT/OUTPUT and a saved image containing the product.", flush=True)
        print("Scores are raw diagnostics before NMS; they do not confirm a cart transaction.", flush=True)
    finally:
        camera.release()


if __name__ == "__main__":
    main()
