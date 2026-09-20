#!/usr/bin/env python3
"""Reproducible benchmark for SmartCart USB Edge-AI Version 1.

This tool deliberately does not write to the shopping cart or backend.  It
uses the same ProductDetector and USBCamera classes as Version 1, records every
trial (including misses), and produces summaries suitable for a research
report.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import platform
import statistics
import time
from urllib.parse import quote

from gm65_ai_presence_online import MODEL_CLASSES


EMPTY = "__EMPTY__"
PRODUCT_CLASSES = [name for name in MODEL_CLASSES if name != "tay"]


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def percentile(values, percentile_value):
    values = sorted(float(value) for value in values if value is not None)
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * percentile_value / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return values[lower]
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def cpu_temperature_c():
    path = Path("/sys/class/thermal/thermal_zone0/temp")
    try:
        return round(float(path.read_text(encoding="ascii").strip()) / 1000.0, 2)
    except (OSError, ValueError):
        return None


def system_snapshot():
    snapshot = {
        "timestamp_utc": utc_now(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_temperature_c": cpu_temperature_c(),
    }
    try:
        snapshot["load_average_1m_5m_15m"] = list(__import__("os").getloadavg())
    except (AttributeError, OSError):
        snapshot["load_average_1m_5m_15m"] = None
    try:
        import cv2
        snapshot["opencv"] = cv2.__version__
    except ImportError:
        snapshot["opencv"] = None
    try:
        import ai_edge_litert
        snapshot["ai_edge_litert"] = getattr(ai_edge_litert, "__version__", "unknown")
    except ImportError:
        snapshot["ai_edge_litert"] = None
    return snapshot


class JsonlWriter:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a", encoding="utf-8", buffering=1)

    def write(self, event, **values):
        row = {"event": event, "timestamp_utc": utc_now(), **values}
        self.stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def close(self):
        self.stream.close()


def wait_for_packet(camera, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        error = camera.health_error(time.monotonic())
        if error:
            raise RuntimeError(error)
        packet = camera.read_packet()
        if packet is not None:
            return packet
        time.sleep(0.005)
    raise TimeoutError("Camera khong co frame moi trong 5 giay")


def detect_frame(camera, detector):
    packet = wait_for_packet(camera)
    started = time.perf_counter()
    detections = detector.detect(packet.frame)
    inference_ms = (time.perf_counter() - started) * 1000.0
    now = time.monotonic()
    rows = []
    height, width = packet.frame.shape[:2]
    for (x, y, box_width, box_height), class_id, confidence in detections:
        rows.append({
            "label": MODEL_CLASSES[int(class_id)],
            "confidence": round(float(confidence), 6),
            "area_ratio": round(float(box_width * box_height) / float(width * height), 6),
        })
    return {
        "sequence": packet.sequence,
        "camera_age_ms": round((now - packet.stamp) * 1000.0, 3),
        "inference_ms": round(inference_ms, 3),
        "detections": rows,
    }


def qualifying_product(frame_result, threshold):
    products = [row for row in frame_result["detections"]
                if row["label"] != "tay" and row["confidence"] >= threshold]
    if not products:
        return None
    return max(products, key=lambda row: (row["confidence"], row["area_ratio"]))


def wait_until_clear(camera, detector, threshold, required_frames, timeout, writer, trial_id):
    consecutive = 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        frame_result = detect_frame(camera, detector)
        product = qualifying_product(frame_result, threshold)
        writer.write("clear_frame", trial_id=trial_id, qualifying=product,
                     **frame_result)
        consecutive = consecutive + 1 if product is None else 0
        if consecutive >= required_frames:
            return True
    return False


def collect(args):
    # Keep these Pi-only dependencies lazy so summaries can also be generated
    # on the Windows research workstation without installing LiteRT/OpenCV.
    from product_detector_offline import ProductDetector
    from usb_camera import USBCamera
    if args.expected_label != EMPTY and args.expected_label not in PRODUCT_CLASSES:
        raise SystemExit("--expected-label phai la mot class model hoac __EMPTY__")
    output = Path(args.output)
    writer = JsonlWriter(output)
    camera = None
    writer.write("run_start", run_id=args.run_id, system=system_snapshot(),
                 configuration=vars(args), model_classes=MODEL_CLASSES)
    try:
        detector = ProductDetector(args.model, args.threads, args.conf, .5,
                                   class_names=MODEL_CLASSES)
        camera = USBCamera(args)
        for _ in range(args.warmup_frames):
            detect_frame(camera, detector)
        print("WARMUP OK. Moi trial deu bat dau tu gio trong.", flush=True)
        for trial_number in range(1, args.trials + 1):
            trial_id = f"{args.run_id}-{trial_number:03d}"
            input(f"\n[{trial_number}/{args.trials}] Lay het san pham ra, sau do Enter: ")
            clear_ok = wait_until_clear(
                camera, detector, args.add_conf, args.clear_frames,
                args.clear_timeout, writer, trial_id)
            if not clear_ok:
                writer.write("trial", run_id=args.run_id, trial_id=trial_id,
                             trial_number=trial_number, expected_label=args.expected_label,
                             barcode=args.barcode, condition=args.condition,
                             outcome="invalid_not_clear", correct=False,
                             operator_latency_ms=None, model_lock_latency_ms=None,
                             confidence=None, predicted_label=None, frame_count=0,
                             inference_ms=[], cpu_temperature_c=cpu_temperature_c())
                print("INVALID: Camera van thay san pham. Trial da duoc ghi, khong bi bo qua.")
                continue

            if args.expected_label == EMPTY:
                input("Giu gio TRONG, Enter de bat dau do false-positive: ")
            else:
                input("Cam san pham ben ngoai khung; Enter roi dua NGAY vao khung: ")
            operator_start = time.monotonic()
            onset = None
            decision = None
            inference_values = []
            frame_count = 0
            deadline = operator_start + args.timeout
            while time.monotonic() < deadline:
                frame_result = detect_frame(camera, detector)
                frame_count += 1
                inference_values.append(frame_result["inference_ms"])
                low_product = qualifying_product(frame_result, args.conf)
                high_product = qualifying_product(frame_result, args.add_conf)
                if onset is None and low_product is not None:
                    onset = time.monotonic()
                writer.write("trial_frame", run_id=args.run_id, trial_id=trial_id,
                             expected_label=args.expected_label,
                             qualifying=high_product, **frame_result)
                if high_product is not None:
                    decision = high_product
                    break

            finished = time.monotonic()
            if args.expected_label == EMPTY:
                predicted = decision["label"] if decision else EMPTY
                outcome = "correct_empty" if decision is None else "false_positive"
                correct = decision is None
            else:
                predicted = decision["label"] if decision else None
                if decision is None:
                    outcome, correct = "timeout", False
                elif predicted == args.expected_label:
                    outcome, correct = "correct", True
                else:
                    outcome, correct = "wrong_class", False
            writer.write(
                "trial", run_id=args.run_id, trial_id=trial_id,
                trial_number=trial_number, expected_label=args.expected_label,
                barcode=args.barcode, condition=args.condition, outcome=outcome,
                correct=correct, predicted_label=predicted,
                confidence=None if decision is None else decision["confidence"],
                operator_latency_ms=round((finished - operator_start) * 1000.0, 3),
                model_lock_latency_ms=(None if onset is None else
                    round((finished - onset) * 1000.0, 3)),
                frame_count=frame_count, inference_ms=inference_values,
                inference_p50_ms=percentile(inference_values, 50),
                inference_p95_ms=percentile(inference_values, 95),
                cpu_temperature_c=cpu_temperature_c(),
            )
            print(f"{outcome.upper()} | predicted={predicted} | "
                  f"confidence={None if decision is None else decision['confidence']} | "
                  f"latency={round((finished-operator_start)*1000)} ms", flush=True)
    finally:
        if camera is not None:
            camera.close()
        writer.write("run_end", run_id=args.run_id, system=system_snapshot())
        writer.close()
    print("Da ghi du lieu:", output)


def read_trials(paths):
    trials = []
    for pattern in paths:
        candidates = list(Path().glob(pattern)) if any(ch in pattern for ch in "*?[") else [Path(pattern)]
        for path in candidates:
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    if row.get("event") == "trial":
                        row["source_file"] = str(path)
                        trials.append(row)
    return trials


def summarize(args):
    trials = read_trials(args.input)
    if not trials:
        raise SystemExit("Khong tim thay event trial trong file input")
    groups = {}
    confusion = {}
    for trial in trials:
        key = (trial.get("run_id", ""), trial.get("condition", ""),
               trial.get("expected_label", ""))
        groups.setdefault(key, []).append(trial)
        expected = trial.get("expected_label")
        predicted = trial.get("predicted_label") or "__TIMEOUT__"
        confusion[(expected, predicted)] = confusion.get((expected, predicted), 0) + 1

    fieldnames = [
        "run_id", "condition", "expected_label", "trials", "valid_trials",
        "correct", "wrong_class", "timeout", "false_positive", "invalid_not_clear",
        "accuracy_pct", "operator_latency_p50_ms", "operator_latency_p95_ms",
        "model_lock_p50_ms", "model_lock_p95_ms", "confidence_mean",
        "inference_p50_ms", "inference_p95_ms", "estimated_fps_from_inference_p50",
    ]
    rows = []
    for key, values in sorted(groups.items()):
        valid = [row for row in values if row.get("outcome") != "invalid_not_clear"]
        correct = sum(bool(row.get("correct")) for row in valid)
        operator_latency = [row.get("operator_latency_ms") for row in valid
                            if row.get("operator_latency_ms") is not None]
        model_lock = [row.get("model_lock_latency_ms") for row in valid
                      if row.get("model_lock_latency_ms") is not None]
        confidence = [row.get("confidence") for row in valid
                      if row.get("confidence") is not None]
        inference = [value for row in valid for value in row.get("inference_ms", [])]
        inference_p50 = percentile(inference, 50)
        rows.append({
            "run_id": key[0], "condition": key[1], "expected_label": key[2],
            "trials": len(values), "valid_trials": len(valid), "correct": correct,
            "wrong_class": sum(row.get("outcome") == "wrong_class" for row in valid),
            "timeout": sum(row.get("outcome") == "timeout" for row in valid),
            "false_positive": sum(row.get("outcome") == "false_positive" for row in valid),
            "invalid_not_clear": len(values) - len(valid),
            "accuracy_pct": round(100.0 * correct / len(valid), 3) if valid else None,
            "operator_latency_p50_ms": percentile(operator_latency, 50),
            "operator_latency_p95_ms": percentile(operator_latency, 95),
            "model_lock_p50_ms": percentile(model_lock, 50),
            "model_lock_p95_ms": percentile(model_lock, 95),
            "confidence_mean": round(statistics.fmean(confidence), 6) if confidence else None,
            "inference_p50_ms": inference_p50,
            "inference_p95_ms": percentile(inference, 95),
            "estimated_fps_from_inference_p50": (
                round(1000.0 / inference_p50, 3) if inference_p50 else None),
        })

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    confusion_path = output.with_name(output.stem + "_confusion.csv")
    labels = sorted(set([key[0] for key in confusion] + [key[1] for key in confusion]))
    with confusion_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["expected\\predicted", *labels])
        for expected in labels:
            writer.writerow([expected, *[confusion.get((expected, predicted), 0)
                                         for predicted in labels]])
    print(f"Da tong hop {len(trials)} trial -> {output}")
    print("Ma tran nham lan ->", confusion_path)


def cart_counts(cart):
    return {str(item["barcode"]): int(item["quantity"])
            for item in cart.get("items", [])}


def collect_e2e(args):
    """Measure operator-trigger to authoritative backend cart update.

    The result includes human motion and network polling quantization.  That is
    intentional: it is a user-perceived end-to-end metric, not pure inference.
    """
    from online_presence import request_json

    base = args.backend_url.rstrip("/")
    writer = JsonlWriter(args.output)
    writer.write("e2e_run_start", run_id=args.run_id, configuration=vars(args),
                 system=system_snapshot())
    try:
        for trial_number in range(1, args.trials + 1):
            session = (args.session_id or request_json(
                base, "GET", "/api/v1/sessions/active")["id"])
            before_cart = request_json(
                base, "GET", "/api/v1/cart/" + quote(session, safe=""))
            before = cart_counts(before_cart)
            delta = 1 if args.action == "add" else -1
            expected_before = before.get(args.barcode, 0)
            if args.action == "remove" and expected_before < 1:
                print("Khong the do REMOVE: barcode khong co trong gio backend.")
                writer.write("e2e_trial", run_id=args.run_id,
                             trial_number=trial_number, session_id=session,
                             action=args.action, barcode=args.barcode,
                             condition=args.condition, outcome="invalid_precondition",
                             correct=False, latency_ms=None, before=before, after=before)
                continue
            instruction = ("dua san pham vao vung AI" if args.action == "add"
                           else "quet GM65 san pham can tra")
            input(f"\n[{trial_number}/{args.trials}] Enter roi {instruction} NGAY: ")
            started = time.monotonic()
            deadline = started + args.timeout
            after = before
            outcome = "timeout"
            while time.monotonic() < deadline:
                time.sleep(args.poll_seconds)
                cart = request_json(
                    base, "GET", "/api/v1/cart/" + quote(session, safe=""))
                after = cart_counts(cart)
                if after != before:
                    expected_after = expected_before + delta
                    changed = {barcode for barcode in set(before) | set(after)
                               if before.get(barcode, 0) != after.get(barcode, 0)}
                    outcome = ("correct" if after.get(args.barcode, 0) == expected_after
                               and changed == {args.barcode} else "wrong_cart_change")
                    break
            latency_ms = ((time.monotonic() - started) * 1000.0
                          if outcome != "timeout" else None)
            writer.write("e2e_trial", run_id=args.run_id,
                         trial_number=trial_number, session_id=session,
                         action=args.action, barcode=args.barcode,
                         condition=args.condition, outcome=outcome,
                         correct=outcome == "correct",
                         latency_ms=None if latency_ms is None else round(latency_ms, 3),
                         polling_uncertainty_ms=round(args.poll_seconds * 1000.0, 3),
                         before=before, after=after,
                         cpu_temperature_c=cpu_temperature_c())
            print(f"{outcome.upper()} | latency_ms={latency_ms}", flush=True)
    finally:
        writer.write("e2e_run_end", run_id=args.run_id, system=system_snapshot())
        writer.close()


def summarize_e2e(args):
    rows = []
    for pattern in args.input:
        candidates = list(Path().glob(pattern)) if any(ch in pattern for ch in "*?[") else [Path(pattern)]
        for path in candidates:
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    if row.get("event") == "e2e_trial":
                        rows.append(row)
    if not rows:
        raise SystemExit("Khong tim thay event e2e_trial")
    groups = {}
    for row in rows:
        key = (row.get("run_id", ""), row.get("action", ""),
               row.get("barcode", ""), row.get("condition", ""))
        groups.setdefault(key, []).append(row)
    output_rows = []
    for key, values in sorted(groups.items()):
        valid = [row for row in values if row.get("outcome") != "invalid_precondition"]
        latencies = [row["latency_ms"] for row in valid if row.get("latency_ms") is not None]
        correct = sum(bool(row.get("correct")) for row in valid)
        output_rows.append({
            "run_id": key[0], "action": key[1], "barcode": key[2], "condition": key[3],
            "trials": len(values), "valid_trials": len(valid), "correct": correct,
            "success_pct": round(100.0 * correct / len(valid), 3) if valid else None,
            "wrong_cart_change": sum(row.get("outcome") == "wrong_cart_change" for row in valid),
            "timeout": sum(row.get("outcome") == "timeout" for row in valid),
            "latency_p50_ms": percentile(latencies, 50),
            "latency_p95_ms": percentile(latencies, 95),
            "polling_uncertainty_ms": max((row.get("polling_uncertainty_ms", 0)
                                            for row in valid), default=None),
        })
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fields = list(output_rows[0])
    with output.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(output_rows)
    print(f"Da tong hop {len(rows)} E2E trial -> {output}")


def parser():
    root = argparse.ArgumentParser(description="SmartCart Version 1 benchmark")
    commands = root.add_subparsers(dest="command", required=True)
    collect_parser = commands.add_parser("collect", help="Thu trial that tren Raspberry Pi")
    collect_parser.add_argument("--expected-label", required=True,
                                help="Class model, hoac __EMPTY__ de do false positive")
    collect_parser.add_argument("--barcode", default="")
    collect_parser.add_argument("--condition", default="normal_front_60cm")
    collect_parser.add_argument("--run-id", default=datetime.now().strftime("v1-%Y%m%d-%H%M%S"))
    collect_parser.add_argument("--output", default="benchmark_results/v1_trials.jsonl")
    collect_parser.add_argument("--trials", type=int, default=30)
    collect_parser.add_argument("--timeout", type=float, default=3.0)
    collect_parser.add_argument("--clear-timeout", type=float, default=8.0)
    collect_parser.add_argument("--clear-frames", type=int, default=5)
    collect_parser.add_argument("--warmup-frames", type=int, default=20)
    collect_parser.add_argument("--camera", default="auto")
    collect_parser.add_argument("--width", type=int, default=640)
    collect_parser.add_argument("--height", type=int, default=480)
    collect_parser.add_argument("--pixel-format", choices=("MJPG", "YUYV"), default="MJPG")
    collect_parser.add_argument("--fps", type=float, default=20)
    collect_parser.add_argument("--model", default="models/best_4.tflite")
    collect_parser.add_argument("--threads", type=int, default=4)
    collect_parser.add_argument("--conf", type=float, default=.55)
    collect_parser.add_argument("--add-conf", type=float, default=.85)
    collect_parser.set_defaults(func=collect)

    summary_parser = commands.add_parser("summarize", help="Tong hop JSONL thanh CSV")
    summary_parser.add_argument("--input", nargs="+", required=True)
    summary_parser.add_argument("--output", default="benchmark_results/v1_summary.csv")
    summary_parser.set_defaults(func=summarize)

    e2e_parser = commands.add_parser("e2e", help="Do tu thao tac den backend cap nhat gio")
    e2e_parser.add_argument("--backend-url", required=True)
    e2e_parser.add_argument("--session-id", default="")
    e2e_parser.add_argument("--action", choices=("add", "remove"), required=True)
    e2e_parser.add_argument("--barcode", required=True)
    e2e_parser.add_argument("--condition", default="normal")
    e2e_parser.add_argument("--trials", type=int, default=30)
    e2e_parser.add_argument("--timeout", type=float, default=8.0)
    e2e_parser.add_argument("--poll-seconds", type=float, default=.2)
    e2e_parser.add_argument("--run-id", default=datetime.now().strftime("v1-e2e-%Y%m%d-%H%M%S"))
    e2e_parser.add_argument("--output", default="benchmark_results/v1_e2e.jsonl")
    e2e_parser.set_defaults(func=collect_e2e)

    e2e_summary_parser = commands.add_parser("summarize-e2e", help="Tong hop trial E2E")
    e2e_summary_parser.add_argument("--input", nargs="+", required=True)
    e2e_summary_parser.add_argument("--output", default="benchmark_results/v1_e2e_summary.csv")
    e2e_summary_parser.set_defaults(func=summarize_e2e)
    return root


if __name__ == "__main__":
    arguments = parser().parse_args()
    arguments.func(arguments)
