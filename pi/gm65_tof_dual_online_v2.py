#!/usr/bin/env python3
"""Online V2: full-cart camera + ToF-gated rim camera + GM65 fallback.

REMOVE uses ToF and buffered CAM2 outward evidence; CAM0 handles ADD.
"""

import argparse
from collections import Counter, deque
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
import queue
import select
import sys
import threading
import time

import cv2
import numpy as np

from fusion_backend import BackendClient
from fusion_core import FusionCoordinator, GateObservation, Policy
from fusion_hardware import BurstCollector, CameraWorker, ToFWorker
from fusion_preview import PreviewState
from fusion_weight import HX711Worker
from gm65_ai_backend_offline_v2 import Scanner
from gm65_ai_hand_flow import CLASS_NAMES_11
from model_backend import LiteRTDetector


HERE = Path(__file__).resolve().parent


def arguments():
    parser = argparse.ArgumentParser(description="SmartCart two-camera ToF online V2")
    parser.add_argument("--backend-url", required=True)
    parser.add_argument("--session-id", default="", help="Empty follows active frontend session")
    parser.add_argument("--mapping", type=Path, default=HERE / "ai_10products_mapping.json")
    parser.add_argument("--state-file", type=Path, default=HERE / "data/fusion_pending.sqlite3")
    parser.add_argument("--cart-camera", default="0", help="Full-cart V4L2 device")
    parser.add_argument("--gate-camera", default="2", help="Rim V4L2 device")
    parser.add_argument("--gate-csi", action="store_true", help="Use Picamera2 for rim camera")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--cart-model", type=Path, default=HERE / "models/best_4.tflite")
    parser.add_argument("--gate-model", type=Path, default=HERE / "models/best_taycamvat.tflite")
    parser.add_argument("--threads", type=int, default=2,
                        help="LiteRT threads per interpreter; inference runs sequentially")
    parser.add_argument("--cart-conf", type=float, default=.90)
    parser.add_argument("--gate-conf", type=float, default=.80)
    parser.add_argument("--hand-conf", type=float, default=.55)
    parser.add_argument("--hand-gap-fraction", type=float, default=.03,
                        help="Maximum hand/product box edge gap as frame diagonal fraction")
    parser.add_argument("--gate-burst-frames", type=int, default=6)
    parser.add_argument("--remove-burst-frames", type=int, default=10)
    parser.add_argument("--remove-track-fps", "--remove-live-ai-fps", type=float,
                        default=7.0, dest="remove_track_fps",
                        help="Maximum CAM2 AI rate during a ToF interaction")
    parser.add_argument("--remove-exit-window", type=float, default=.8,
                        help="Seconds of CAM2 frames frozen before confirmed ToF CLEAR")
    parser.add_argument("--remove-evidence-max-age", type=float, default=5.0,
                        help="Keep CAM2 exit evidence across repeated ToF CLEAR/ENTER in one interaction")
    parser.add_argument("--post-first-attempt-delay", type=float, default=.30)
    parser.add_argument("--post-retry-delay", type=float, default=.55)
    parser.add_argument("--post-max-attempts", type=int, default=3)
    parser.add_argument("--tof-max-mm", type=int, default=600)
    parser.add_argument("--tof-hits", type=int, default=2)
    parser.add_argument("--tof-clear", type=int, default=3)
    parser.add_argument("--tof-poll", type=float, default=.05)
    parser.add_argument("--port", default="/dev/serial/by-id/usb-USBKey_Chip_USBKey_Module_202730041341-if00")
    parser.add_argument("--baud", type=int, default=9600)
    parser.add_argument("--dedupe-seconds", type=float, default=2.)
    parser.add_argument("--show-ai", action="store_true")
    parser.add_argument("--status-log", action="store_true",
                        help="Print camera/AI/ToF status every 5 seconds")
    parser.add_argument("--weight-calibration", type=Path,
                        default=Path("hx711_calibration.json"),
                        help="HX711 JSON from the calibration script")
    parser.add_argument("--weight-min-change-g", type=float, default=10.0,
                        help="Minimum stable signed change; direction only, not SKU matching")
    parser.add_argument("--weight-stable-spread-g", type=float, default=5.0,
                        help="Maximum range across 5 HX711 samples for a stable reading")
    parser.add_argument("--vision-only", action="store_true",
                        help="Legacy camera-only mode, for comparison without HX711")
    args = parser.parse_args()
    if (min(args.width, args.height, args.fps, args.threads, args.tof_max_mm,
            args.tof_hits, args.tof_clear, args.gate_burst_frames,
            args.remove_burst_frames) < 1
            or not 0 < args.cart_conf <= 1 or not 0 < args.gate_conf <= 1
            or not 0 < args.hand_conf <= 1
            or not 0 <= args.hand_gap_fraction <= .20
            or args.tof_poll <= 0 or args.remove_track_fps <= 0
            or not 0 < args.remove_exit_window <= 2.0
            or not 0 < args.remove_evidence_max_age <= 12.0
            or not 0 < args.post_first_attempt_delay <= 2.0
            or not 0 < args.post_retry_delay <= 3.0
            or args.post_max_attempts < 1
            or args.weight_min_change_g <= 0 or args.weight_stable_spread_g <= 0
            ):
        parser.error("Invalid camera, AI or ToF configuration")
    if not args.gate_csi and args.cart_camera == args.gate_camera:
        parser.error("Cart and gate cameras must be different devices")
    for path in (args.cart_model, args.gate_model, args.mapping):
        if not path.is_file():
            parser.error(f"Missing file: {path}")
    if not args.vision_only and not args.weight_calibration.is_file():
        parser.error(f"Missing HX711 calibration: {args.weight_calibration}")
    return args


class TerminalKeys:
    def __enter__(self):
        self.fd = None
        self.events = queue.Queue()
        self.halt = threading.Event()
        self.thread = None
        if sys.stdin.isatty():
            import termios
            import tty
            self.fd = sys.stdin.fileno()
            self.original = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
            self.thread = threading.Thread(target=self._read_loop,
                                           name="terminal-keys", daemon=True)
            self.thread.start()
        return self

    def _read_loop(self):
        while not self.halt.is_set():
            if select.select([self.fd], [], [], .05)[0]:
                key = sys.stdin.read(1).lower()
                stamp = time.monotonic()
                self.events.put((key, stamp))

    def read(self):
        try:
            return self.events.get_nowait()
        except queue.Empty:
            return None, None

    def __exit__(self, *_):
        if self.fd is not None:
            self.halt.set()
            self.thread.join(timeout=1.)
            import termios
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.original)


class RemoveInferenceSchedule:
    """Bound live inference; let the capture threads fill the ring at full rate."""

    def __init__(self, track_fps=5.0):
        self.interval = 1.0 / track_fps
        self.last_packet_at = float("-inf")

    def begin_interaction(self):
        self.last_packet_at = float("-inf")

    def allow(self, now, packet_stamp):
        if packet_stamp - self.last_packet_at < self.interval:
            return False
        self.last_packet_at = packet_stamp
        return True


class BasketObserver:
    def __init__(self, detector, confidence, frames=3, on_inference=None,
                 should_interrupt=None):
        self.detector = detector
        self.confidence = confidence
        self.frames = frames
        self.on_inference = on_inference
        self.should_interrupt = should_interrupt
        self.last_scores = {}
        self.last_boxes = ()
        self.last_failure = ""
        self.last_counts = ()

    def sample(self, camera, start, end):
        """Infer a few spaced buffered frames only when an event needs a count."""
        return self.sample_packets(camera.window(start, end))

    def sample_packets(self, packets):
        """Infer a previously frozen view, independent of the live camera ring."""
        self.last_scores = {}
        self.last_boxes = ()
        self.last_failure = ""
        self.last_counts = ()
        if len(packets) < self.frames:
            self.last_failure = f"only {len(packets)} buffered frames"
            return None, 0.0, 0
        indices = [round(i * (len(packets) - 1) / (self.frames - 1))
                   for i in range(self.frames)]
        chosen = [packets[index] for index in indices]
        if any(right.stamp - left.stamp < .12
               for left, right in zip(chosen, chosen[1:])):
            self.last_failure = "sampled frames closer than 0.12s"
            return None, 0.0, 0
        counts = []
        scores = []
        boxes = []
        for packet in chosen:
            if self.should_interrupt and self.should_interrupt():
                self.last_failure = "interrupted by debug capture"
                return None, 0.0, len(counts)
            detections = self.detector.detect(packet.frame)
            if self.on_inference is not None:
                self.on_inference(packet, detections)
            products = [(CLASS_NAMES_11[class_id], score, tuple(box))
                        for box, class_id, score in detections
                        if 0 <= class_id < 10 and score >= self.confidence]
            counts.append(Counter(label for label, _, _ in products))
            scores.append({label: min(score for name, score, _ in products if name == label)
                           for label, _, _ in products})
            boxes.append({label: tuple(box for name, _, box in products if name == label)
                          for label, _, _ in products})
        self.last_counts = tuple(counts)
        stable = counts[0] if all(row == counts[0] for row in counts[1:]) else None
        if stable is None:
            self.last_failure = "three CAM0 frames disagree"
        if stable is not None:
            self.last_scores = {label: min(row[label] for row in scores) for label in stable}
            self.last_boxes = tuple(boxes)
        return stable, chosen[-1].stamp, len(chosen)


def hand_item_gap(hand_box, item_box, width, height):
    """Normalized edge gap; zero means the hand and product boxes touch."""
    dx = max(float(item_box[0] - hand_box[2]),
             float(hand_box[0] - item_box[2]), 0.0)
    dy = max(float(item_box[1] - hand_box[3]),
             float(hand_box[1] - item_box[3]), 0.0)
    return float(np.hypot(dx, dy) / np.hypot(width, height))


def gate_candidate(detections, width, height, hand_conf, product_conf,
                   hand_gap_fraction=.03):
    hands = [row for row in detections if row[0].casefold() == "tay" and row[1] >= hand_conf]
    products = [row for row in detections if row[0].casefold() != "tay" and row[1] >= product_conf]
    if not products:
        return None
    if hands:
        held = [row for row in products if any(
            hand_item_gap(hand[2], row[2], width, height) <= hand_gap_fraction
            for hand in hands)]
        chosen = max(held or products, key=lambda row: row[1])
        with_hand = bool(held)
    else:
        chosen = max(products, key=lambda row: row[1])
        with_hand = False
    return chosen[0], chosen[1], bool(with_hand)


@dataclass(frozen=True)
class RemoveClipChoice:
    label: str
    frame_index: int
    confidence: float
    score: float
    supporting: tuple[GateObservation, ...]


def select_remove_clip(detected_frames, cart_labels, hand_conf, product_conf,
                       hand_gap_fraction=.03, min_hits=2):
    """Rank complete, hand-held product views with nearby frame agreement."""
    by_label = {}
    for frame_index, (packet, detections) in enumerate(detected_frames):
        height, width = packet.frame.shape[:2]
        hands = [box for label, conf, box in detections
                 if label.casefold() == "tay" and conf >= hand_conf]
        if not hands:
            continue
        frame_best = {}
        for label, confidence, box in detections:
            if label not in cart_labels or confidence < product_conf:
                continue
            gap = min(hand_item_gap(hand, box, width, height) for hand in hands)
            if gap > hand_gap_fraction:
                continue
            area = max(0, float(box[2] - box[0])) * max(0, float(box[3] - box[1]))
            visible = min(1.0, area / max(1.0, .05 * width * height))
            border = (box[0] <= 2 or box[1] <= 2 or
                      box[2] >= width - 2 or box[3] >= height - 2)
            score = (.75 * confidence +
                     .15 * (1.0 - gap / max(hand_gap_fraction, .001)) +
                     .10 * visible - (.03 if border else 0.0))
            row = (frame_index, packet.stamp, confidence, score)
            if label not in frame_best or score > frame_best[label][3]:
                frame_best[label] = row
        for label, row in frame_best.items():
            by_label.setdefault(label, []).append(row)

    choices = {}
    for label, rows in by_label.items():
        for row in rows:
            neighbors = [other for other in rows
                         if abs(other[1] - row[1]) <= .25]
            if len(neighbors) < min_hits:
                continue
            rank = row[3] + .015 * min(len(neighbors) - 1, 4)
            supporting = tuple(GateObservation(item[1], label, item[2], True)
                               for item in sorted(neighbors, key=lambda item: item[1]))
            choice = RemoveClipChoice(label, row[0], row[2], rank, supporting)
            if label not in choices or choice.score > choices[label].score:
                choices[label] = choice
    return choices


def analyze_remove_exit(packets, cache, infer, cart_labels, hand_conf,
                        product_conf, hand_gap_fraction, max_missing=5,
                        min_hits=2):
    """Reuse live AI, sample the whole exit window, then inspect likely neighbors."""
    if not cart_labels:
        return {}, False, 0, 0
    analyzed = [(packet, cache[packet.sequence]) for packet in packets
                if packet.sequence in cache]
    choices = select_remove_clip(analyzed, cart_labels, hand_conf, product_conf,
                                 hand_gap_fraction, min_hits)
    missing_count = 0
    if not choices and packets:
        missing = [packet for packet in packets if packet.sequence not in cache]
        if len(missing) > max_missing:
            indices = [round(index * (len(missing) - 1) / (max_missing - 1))
                       for index in range(max_missing)] if max_missing > 1 else [len(missing) - 1]
            missing = [missing[index] for index in indices]
        for packet in missing:
            analyzed.append((packet, infer(packet)))
            missing_count += 1
        analyzed.sort(key=lambda row: row[0].stamp)
        choices = select_remove_clip(analyzed, cart_labels, hand_conf,
                                     product_conf, hand_gap_fraction, min_hits)
        if not choices:
            # A short-lived package may appear in only one of the evenly
            # sampled frames. Infer up to two nearby saved frames, but still
            # require the configured number of independent hand-held detections.
            anchors = []
            for packet, detections in analyzed:
                height, width = packet.frame.shape[:2]
                candidate = gate_candidate(
                    detections, width, height, hand_conf,
                    max(.4, product_conf - .2), hand_gap_fraction)
                if candidate and candidate[2] and candidate[0] in cart_labels:
                    anchors.append((candidate[1], packet.stamp))
            for _, anchor_at in sorted(anchors, reverse=True):
                neighbors = sorted(
                    (packet for packet in packets
                     if packet.sequence not in cache and
                     abs(packet.stamp - anchor_at) <= .25),
                    key=lambda packet: abs(packet.stamp - anchor_at))
                for packet in neighbors:
                    analyzed.append((packet, infer(packet)))
                    missing_count += 1
                    if missing_count >= max_missing + 2:
                        break
                if missing_count >= max_missing + 2:
                    break
            analyzed.sort(key=lambda row: row[0].stamp)
            choices = select_remove_clip(analyzed, cart_labels, hand_conf,
                                         product_conf, hand_gap_fraction, min_hits)
    if choices and packets:
        # Even when live AI already found a carried item, inspect the final
        # hand passage. Otherwise a put-down followed by an empty hand could
        # inherit the earlier product evidence and look like a REMOVE.
        tail = [packet for packet in packets
                if packet.stamp >= packets[-1].stamp - .35]
        indices = {round(index * (len(tail) - 1) / 2) for index in range(3)}
        seen = {packet.sequence for packet, _ in analyzed}
        for index in sorted(indices):
            packet = tail[index]
            if packet.sequence not in seen:
                analyzed.append((packet, infer(packet)))
                seen.add(packet.sequence)
                missing_count += 1
        analyzed.sort(key=lambda row: row[0].stamp)
        choices = select_remove_clip(analyzed, cart_labels, hand_conf,
                                     product_conf, hand_gap_fraction, min_hits)
    ambiguous = len(choices) > 1
    plausible_labels = set()
    for packet, detections in analyzed:
        height, width = packet.frame.shape[:2]
        hands = [box for label, conf, box in detections
                 if label.casefold() == "tay" and conf >= hand_conf]
        nearby = {label for label, conf, box in detections
                  if label.casefold() != "tay" and conf >= product_conf and
                  any(hand_item_gap(hand, box, width, height) <= hand_gap_fraction
                      for hand in hands)}
        plausible_labels.update(nearby)
        if len(nearby) > 1:
            ambiguous = True
    if len(plausible_labels) > 1:
        ambiguous = True
    return choices, ambiguous, len(analyzed), missing_count


def summarize_exit_detections(packets, cache, hand_conf, hand_gap_fraction):
    """Small diagnostic: raw product confidence and hand proximity per class."""
    scores = {}
    near = Counter()
    hand_frames = analyzed = 0
    for packet in packets:
        detections = cache.get(packet.sequence)
        if detections is None:
            continue
        analyzed += 1
        height, width = packet.frame.shape[:2]
        hands = [box for label, conf, box in detections
                 if label.casefold() == "tay" and conf >= hand_conf]
        hand_frames += bool(hands)
        frame_near = set()
        for label, confidence, box in detections:
            if label.casefold() == "tay" or confidence < .4:
                continue
            scores[label] = max(scores.get(label, 0.), confidence)
            if any(hand_item_gap(hand, box, width, height) <= hand_gap_fraction
                   for hand in hands):
                frame_near.add(label)
        near.update(frame_near)
    return scores, near, hand_frames, analyzed


def remember_exit_add_hints(coordinator, packets, cache):
    """Reuse already inferred exit frames for a possible CAM0-led ADD."""
    event = coordinator.event
    if event is None:
        return
    for packet in packets:
        for label, confidence, _ in cache.get(packet.sequence, ()):
            if label.casefold() != "tay":
                coordinator.gate_hint(packet.stamp, label, confidence)


def last_empty_hand_return(packets, cache, hand_conf, hand_gap_fraction):
    """Latest pair of hand-only exit frames; absence is only a REMOVE veto."""
    empty_stamps = []
    for packet in packets:
        detections = cache.get(packet.sequence)
        if detections is None:
            continue
        height, width = packet.frame.shape[:2]
        hands = [box for label, conf, box in detections
                 if label.casefold() == "tay" and conf >= hand_conf]
        if not hands:
            continue
        handheld = any(
            label.casefold() != "tay" and confidence >= .4 and
            any(hand_item_gap(hand, box, width, height) <= hand_gap_fraction
                for hand in hands)
            for label, confidence, box in detections)
        if not handheld:
            empty_stamps.append(packet.stamp)
    pairs = [later for earlier, later in zip(empty_stamps, empty_stamps[1:])
             if .03 <= later - earlier <= .25]
    return max(pairs, default=None)


def record_gate_evidence(coordinator, packet, detections, hand_conf,
                         product_conf, handheld_only=False, hand_gap_fraction=.03):
    hands = [row for row in detections
             if row[0].casefold() == "tay" and row[1] >= hand_conf]
    products = [row for row in detections
                if row[0].casefold() != "tay" and row[1] >= product_conf]
    if hands and len(products) > 1:
        near_hand = sum(
            any(hand_item_gap(hand[2], row[2], packet.frame.shape[1],
                              packet.frame.shape[0]) <= hand_gap_fraction for hand in hands)
            for row in products)
        if near_hand > 1:
            coordinator.gate_ambiguity(packet.stamp)
    candidate = gate_candidate(detections, packet.frame.shape[1],
                               packet.frame.shape[0], hand_conf, product_conf,
                               hand_gap_fraction)
    if candidate:
        label, confidence, with_hand = candidate
        if not handheld_only or with_hand:
            coordinator.gate_observation(GateObservation(
                packet.stamp, label, confidence, with_hand))
    return candidate


def describe_cart(cart):
    return ", ".join(f"{item['name']} x{item['quantity']}" for item in cart["items"]) or "empty"


def product_name(label, catalog):
    matches = [item["name"] for item in catalog.values() if item["class"] == label]
    return matches[0] if len(matches) == 1 else label


def describe_counts(counts, catalog):
    return ", ".join(f"{product_name(label, catalog)} x{counts[label]}"
                     for label in sorted(counts) if counts[label] > 0) or "trống"


def describe_change(before, after, catalog):
    labels = sorted(set(before) | set(after))
    changes = [(label, after[label] - before[label]) for label in labels
               if after[label] != before[label]]
    return ", ".join(f"{'+' if delta > 0 else ''}{delta} "
                     f"{product_name(label, catalog)}" for label, delta in changes) or "không đổi"


def gate_ai_ready(event):
    """Keep gate inference off while the hand may still be removing an item."""
    if event is None or event.state != "observing":
        return False
    if event.weight_direction == "add":
        return True
    return (event.baseline_valid and event.post is not None
            and any(event.post[label] > event.baseline[label]
                    for label in set(event.baseline) | set(event.post)))


def report_backend_result(action, barcode, response, backend):
    name = backend.catalog.get(barcode, {}).get("name", barcode)
    if response["decision"] == "accepted":
        verb = "ĐÃ THÊM" if action == "add" else "ĐÃ XÓA"
        print(f"XÁC NHẬN | {verb}: {name} | giỏ: {describe_cart(backend.cart)}",
              flush=True)
    else:
        print(f"CHƯA XÁC NHẬN | {action.upper()} {name} | backend từ chối: "
              f"{response.get('reasons')}", flush=True)


def main():
    args = arguments()
    from product_detector_offline import ProductDetector
    policy = Policy(cart_conf=args.cart_conf, gate_conf=args.gate_conf,
                    remove_exit_evidence_max_age_seconds=args.remove_evidence_max_age,
                    remove_exit_recent_seconds=args.remove_exit_window,
                    require_weight=not args.vision_only)
    with ExitStack() as stack:
        backend = BackendClient(args.backend_url, args.mapping, args.state_file, args.session_id)
        stack.callback(backend.close)
        backend.connect()
        coordinator = FusionCoordinator(backend.catalog, policy)
        scale = None
        if not args.vision_only:
            scale = HX711Worker(args.weight_calibration,
                                args.weight_min_change_g,
                                args.weight_stable_spread_g)
            stack.callback(scale.close)
        cart_detector = ProductDetector(str(args.cart_model), args.threads, .5, .5,
                                        class_names=CLASS_NAMES_11)
        gate_detector = LiteRTDetector(args.gate_model, threads=args.threads)
        if list(gate_detector.names) != CLASS_NAMES_11:
            raise RuntimeError("Gate model class order differs from cart model")
        cart_camera = CameraWorker("cart", args.cart_camera, args.width, args.height,
                                   args.fps, ring_frames=max(60, args.fps * 3))
        stack.callback(cart_camera.close)
        gate_camera = CameraWorker("gate", args.gate_camera, args.width, args.height,
                                   args.fps, ring_frames=max(60, args.fps * 3),
                                   csi=args.gate_csi)
        stack.callback(gate_camera.close)
        # Fill the pre-event rings before the ToF can start a transaction.
        time.sleep(1.1)
        for camera in (cart_camera, gate_camera):
            _, _, error = camera.snapshot()
            if error:
                raise RuntimeError(error)
        if scale is not None and not scale.tracker.healthy(time.monotonic()):
            raise RuntimeError("HX711 has no recent samples: " +
                               (scale.last_error or "check wiring and calibration"))
        tof = ToFWorker(args.tof_max_mm, args.tof_hits, args.tof_clear, args.tof_poll)
        stack.callback(tof.close)
        bursts = BurstCollector(tof, gate_camera,
                                max_frames=max(args.gate_burst_frames,
                                               args.remove_burst_frames),
                                cart_camera=cart_camera,
                                exit_window=args.remove_exit_window)
        stack.callback(bursts.close)
        scanner = Scanner(args)
        stack.callback(scanner.close)
        preview = (PreviewState(backend.catalog, args.cart_conf, args.gate_conf)
                   if args.show_ai else None)
        gui_quit = False

        def interrupt_requested():
            nonlocal gui_quit
            if args.show_ai:
                gui_key = cv2.waitKey(1) & 255
                if gui_key == ord("q"):
                    gui_quit = True
            return gui_quit

        basket = BasketObserver(cart_detector, args.cart_conf, policy.basket_frames,
                                preview.cart_sample if preview else None,
                                should_interrupt=interrupt_requested)
        post_sampled_clear = None
        post_attempts = 0
        last_post_attempt = 0.0
        last_status = time.monotonic()
        last_session_poll = 0.0
        last_retry = 0.0
        last_error = None
        last_notice_key = None
        active_event_id = None
        blocked = False
        camera_paused = False
        camera_recovered_at = None
        camera_restarts = (cart_camera.restarts(), gate_camera.restarts())
        cart_ai_count = gate_ai_count = 0
        gate_detection_cache = {}
        remove_schedule = RemoveInferenceSchedule(args.remove_track_fps)
        pending_bursts = deque()
        deferred_gate_bursts = deque()
        frozen_baselines = {}
        active_baseline_packets = ()
        baseline_processed = False
        live_gate_frames = deque(maxlen=max(12, int(args.remove_track_fps * 3)))
        event_timing = {}
        weight_baseline = None

        def infer_gate(packet):
            nonlocal gate_ai_count
            detections = gate_detection_cache.get(packet.sequence)
            if detections is None:
                detections = gate_detector.detect(packet.frame, gate_detector.size, .4)
                gate_detection_cache[packet.sequence] = detections
                if len(gate_detection_cache) > 160:
                    for sequence in sorted(gate_detection_cache)[:-100]:
                        del gate_detection_cache[sequence]
                gate_ai_count += 1
                if event_timing:
                    event_timing["cam2_ai_count"] = event_timing.get("cam2_ai_count", 0) + 1
                if preview:
                    preview.gate_sample(packet, detections)
            return detections

        def log_decision_latency(action, decision_at, backend_at=None):
            if "tof_clear_confirmed" not in event_timing:
                return
            clear_at = event_timing["tof_clear_confirmed"]
            parts = [f"CLEAR->decision {decision_at - clear_at:.3f}s"]
            if backend_at is not None:
                parts.append(f"CLEAR->backend {backend_at - clear_at:.3f}s")
            started = event_timing.get("interaction_start")
            if started is not None:
                parts.append(f"ENTER->decision {decision_at - started:.3f}s")
            for key in ("interaction_start", "tof_clear_raw",
                        "weight_stable", "cam2_candidate_first_seen",
                        "cam2_exit_analysis_done",
                        "cam0_post_attempt_start", "cam0_post_stable"):
                stamp = event_timing.get(key)
                if stamp is not None:
                    parts.append(f"{key} {stamp - clear_at:+.3f}s")
            parts.extend((f"CAM0 {cart_fps:.1f}fps",
                          f"CAM2 {gate_fps:.1f}fps",
                          f"CAM2 clip {event_timing.get('cam2_exit_captured', 0)} frame",
                          f"CAM2 clip AI {event_timing.get('cam2_exit_analyzed', 0)} frame",
                          f"CAM2 khớp {event_timing.get('cam2_match_frames', 0)} frame",
                          f"AI0 {event_timing.get('cam0_ai_count', 0)}",
                          f"AI2 {event_timing.get('cam2_ai_count', 0)}"))
            print(f"EVENT {active_event_id} | {action.upper()} LATENCY | " +
                  " | ".join(parts), flush=True)

        print(f"ONLINE V2 | session {backend.session} | cart {describe_cart(backend.cart)}", flush=True)
        print(f"POLICY | ADD CAM0 >= {args.cart_conf:.2f} | "
              f"REMOVE CAM2 >= {args.gate_conf:.2f} + backend lock | "
              f"exit {args.remove_exit_window:.2f}s | "
              f"weight {'HX711 direction' if scale else 'vision only'}", flush=True)
        print("s=cart; q=quit", flush=True)
        with TerminalKeys() as keys:
            while True:
                now = time.monotonic()
                cart_packet, cart_fps, cart_error = cart_camera.snapshot()
                gate_packet, gate_fps, gate_error = gate_camera.snapshot()
                distance, tof_error = tof.snapshot()
                if tof_error or bursts.error:
                    raise RuntimeError(tof_error or bursts.error)
                current_restarts = (cart_camera.restarts(), gate_camera.restarts())
                restarted = current_restarts != camera_restarts
                camera_restarts = current_restarts
                camera_problem = (cart_error or gate_error or
                                  ("cart camera waiting for frames" if cart_packet is None else None) or
                                  ("gate camera waiting for frames" if gate_packet is None else None) or
                                  ("camera capture restarted" if restarted else None))
                if backend.store.get():
                    blocked = True
                    if now - last_retry >= 2.0:
                        last_retry = now
                        try:
                            pending_payload = backend.store.get()
                            response = backend.deliver_pending()
                            if response["decision"] == "accepted":
                                if coordinator.event and coordinator.event.state == "await_backend":
                                    coordinator.backend_accepted()
                            else:
                                if coordinator.event and coordinator.event.state == "await_backend":
                                    coordinator.backend_rejected()
                            report_backend_result(pending_payload["action"],
                                                  pending_payload["barcode"], response, backend)
                            if response["decision"] == "accepted":
                                created = event_timing.get("decision_created")
                                if created is not None:
                                    log_decision_latency(pending_payload["action"],
                                                         created, time.monotonic())
                            if preview:
                                preview.confirmed(pending_payload["action"],
                                                  pending_payload["barcode"], response)
                            blocked = False
                        except Exception as exc:
                            if str(exc) != last_error:
                                print(f"BACKEND PENDING | {exc} | no new transactions", flush=True)
                                last_error = str(exc)
                if not backend.store.get() and now - last_session_poll >= 2.0:
                    last_session_poll = now
                    try:
                        if backend.poll_session():
                            coordinator = FusionCoordinator(backend.catalog, policy)
                            post_sampled_clear = None
                            post_attempts = 0
                            active_event_id = None
                            last_notice_key = None
                            gate_detection_cache = {}
                            live_gate_frames.clear()
                            event_timing.clear()
                            pending_bursts.clear()
                            deferred_gate_bursts.clear()
                            frozen_baselines.clear()
                            active_baseline_packets = ()
                            baseline_processed = False
                            weight_baseline = None
                            remove_schedule.last_packet_at = float("-inf")
                            if preview:
                                preview.reset_session()
                            print(f"SESSION CHANGED | {backend.session}; observations reset", flush=True)
                        blocked = False
                    except Exception as exc:
                        blocked = True
                        if str(exc) != last_error:
                            print(f"SESSION UNAVAILABLE | {exc} | cart paused", flush=True)
                            last_error = str(exc)
                key, key_stamp = keys.read()
                if key == "q" or gui_quit:
                    break
                if key == "s":
                    print("CART | " + describe_cart(backend.cart), flush=True)
                if camera_problem:
                    if not camera_paused:
                        camera_paused = True
                        coordinator.reset_for_session()
                        post_sampled_clear = None
                        post_attempts = 0
                        active_event_id = None
                        last_notice_key = None
                        gate_detection_cache = {}
                        live_gate_frames.clear()
                        event_timing.clear()
                        pending_bursts.clear()
                        deferred_gate_bursts.clear()
                        frozen_baselines.clear()
                        active_baseline_packets = ()
                        baseline_processed = False
                        weight_baseline = None
                        remove_schedule.last_packet_at = float("-inf")
                        print(f"CAMERA PAUSED | {camera_problem}; reconnecting. "
                              "Current ToF interaction cancelled; cart unchanged.", flush=True)
                        if preview:
                            preview.begin_event()
                            preview.event_status = "camera reconnecting"
                    bursts.drain()
                    if args.show_ai:
                        preview.show(cart_packet, cart_fps, gate_packet, gate_fps,
                                     "camera reconnecting", now)
                        if cv2.waitKey(1) & 255 == ord("q"):
                            break
                    time.sleep(.05)
                    continue
                if camera_paused:
                    camera_paused = False
                    camera_recovered_at = now
                    print("CAMERA RESTORED | warming frame buffers; retry the interaction",
                          flush=True)
                if camera_recovered_at is not None and now - camera_recovered_at < 1.1:
                    bursts.drain()
                    if args.show_ai:
                        preview.show(cart_packet, cart_fps, gate_packet, gate_fps,
                                     "warming cameras", now)
                        if cv2.waitKey(1) & 255 == ord("q"):
                            break
                    time.sleep(.05)
                    continue
                if camera_recovered_at is not None:
                    camera_recovered_at = None
                    gate_detection_cache = {}
                    if preview:
                        preview.event_status = ""
                scanned = scanner.read(now)
                if scanned and not blocked:
                    decision = coordinator.scan(scanned, now)
                    if decision:
                        event_timing["decision_created"] = time.monotonic()
                        print(f"EVENT {decision.event_id[:8]} | GM65: "
                              f"{decision.action.upper()} "
                              f"{product_name(decision.label, backend.catalog)} đang chờ backend",
                              flush=True)
                        try:
                            result = backend.submit(decision)
                            if result["decision"] == "accepted":
                                coordinator.backend_accepted()
                            else:
                                coordinator.backend_rejected()
                            report_backend_result(decision.action, decision.barcode,
                                                  result, backend)
                            if result["decision"] == "accepted":
                                log_decision_latency(decision.action,
                                                     event_timing["decision_created"],
                                                     time.monotonic())
                            if preview:
                                preview.confirmed(decision.action, decision.barcode,
                                                  result, source="GM65")
                        except Exception as exc:
                            blocked = True
                            print(f"BACKEND PENDING | {exc}", flush=True)
                # Both camera workers capture continuously; ToF freezes CAM2
                # exit frames before any inference can slow the main thread.
                pending_bursts.extend(bursts.drain())
                while pending_bursts:
                    if interrupt_requested():
                        break
                    kind, edge, stamp, payload = pending_bursts.popleft()
                    if blocked:
                        continue
                    if kind == "baseline":
                        frozen_baselines[stamp] = payload
                        continue
                    if kind == "edge":
                        new_event = edge == "enter" and coordinator.event is None
                        if new_event:
                            gate_detection_cache = {}
                            live_gate_frames.clear()
                            event_timing.clear()
                            event_timing["interaction_start"] = stamp
                            remove_schedule.begin_interaction()
                            deferred_gate_bursts.clear()
                            active_baseline_packets = frozen_baselines.pop(stamp, ())
                            baseline_processed = False
                            weight_baseline = (scale.tracker.before(stamp)
                                               if scale is not None else None)
                            if preview:
                                preview.begin_event()
                        else:
                            frozen_baselines.pop(stamp, None)
                        accepted = coordinator.tof_edge(edge, stamp, None,
                                                         backend.cart_counts())
                        if new_event:
                            active_event_id = (coordinator.event.event_id[:8]
                                               if coordinator.event is not None else
                                               format(int(stamp * 1000), "x")[-8:])
                            if preview:
                                preview.event_id = active_event_id
                        if accepted:
                            print(f"EVENT {active_event_id} | ToF {edge.upper()} "
                                  f"{payload} mm: phát hiện chuyển động, "
                                  "chưa xác định sản phẩm", flush=True)
                            if new_event:
                                if scale is not None:
                                    baseline_text = (
                                        f"{weight_baseline:.0f} raw" if
                                        weight_baseline is not None else
                                        "không ổn định; sẽ không tự sửa giỏ")
                                    print(f"EVENT {active_event_id} | HX711 BEFORE: "
                                          f"{baseline_text}", flush=True)
                                    if weight_baseline is None:
                                        print(f"EVENT {active_event_id} | "
                                              "HX711 DIAGNOSTIC: "
                                              f"{scale.tracker.diagnose_before(stamp)}; "
                                              f"reader_error={scale.last_error or 'none'}",
                                              flush=True)
                                print(f"EVENT {active_event_id} | CAM0 trước: "
                                      f"đã lưu {len(active_baseline_packets)} frame; "
                                      "AI chờ qua lúc tay vào",
                                      flush=True)
                                print(f"EVENT {active_event_id} | GIỎ BACKEND ĐÃ KHÓA: "
                                      f"{describe_cart(backend.cart)}", flush=True)
                            if edge == "clear":
                                event_timing["tof_clear_confirmed"] = stamp
                                post_sampled_clear = None
                                post_attempts = 0
                                last_post_attempt = 0.0
                    elif kind == "exit":
                        current_event = coordinator.event
                        if (current_event is None or
                                current_event.state != "observing" or
                                current_event.clear_at != stamp):
                            continue
                        packets, raw_clear_at = payload
                        event_timing["tof_clear_raw"] = raw_clear_at
                        cart_labels = {
                            backend.catalog[barcode]["class"]
                            for barcode, count in current_event.cart_before.items()
                            if count > 0 and barcode in backend.catalog}
                        choices, ambiguous, analyzed, missing = analyze_remove_exit(
                            packets, gate_detection_cache, infer_gate, cart_labels,
                            args.hand_conf, args.gate_conf, args.hand_gap_fraction,
                            max_missing=min(args.remove_burst_frames, 5),
                            min_hits=1 if scale is not None else 2)
                        remember_exit_add_hints(
                            coordinator, packets, gate_detection_cache)
                        empty_hand_at = last_empty_hand_return(
                            packets, gate_detection_cache, args.hand_conf,
                            args.hand_gap_fraction)
                        if not coordinator.exit_observation(
                                stamp, {label: choice.supporting
                                        for label, choice in choices.items()}, ambiguous,
                                empty_hand_at=empty_hand_at):
                            continue
                        event_timing["cam2_exit_analysis_done"] = time.monotonic()
                        event_timing["cam2_exit_captured"] = len(packets)
                        event_timing["cam2_exit_analyzed"] = analyzed
                        retained = coordinator.event.exit_evidence
                        retained_labels = sorted({row.label for row in retained.rows})
                        raw_scores, raw_near, hand_frames, inspected = (
                            summarize_exit_detections(
                                packets, gate_detection_cache, args.hand_conf,
                                args.hand_gap_fraction))
                        raw_text = ", ".join(
                            f"{product_name(label, backend.catalog)} "
                            f"{score:.2f} gần tay {raw_near[label]} frame"
                            for label, score in sorted(
                                raw_scores.items(), key=lambda row: row[1],
                                reverse=True)[:3]) or "không thấy sản phẩm >=0.40"
                        candidates = ", ".join(
                            f"{product_name(label, backend.catalog)} "
                            f"{choice.confidence:.2f} "
                            f"({len(choice.supporting)} frame, "
                            f"cuối cách CLEAR "
                            f"{stamp - max(row.stamp for row in choice.supporting):.2f}s)"
                            for label, choice in choices.items()) or "không rõ"
                        debounce = (f" | ToF raw->confirmed="
                                    f"{stamp - raw_clear_at:.3f}s"
                                    if raw_clear_at is not None else "")
                        print(f"EVENT {active_event_id} | CAM2 EXIT | "
                              f"{len(packets)} frame trước CLEAR, "
                              f"AI {analyzed} frame (mới {missing}) | "
                              f"cửa sổ: {candidates} | "
                              f"giữ trong interaction: "
                              f"{', '.join(retained_labels) or 'không rõ'} "
                              f"({len(retained.rows)} frame) | "
                              f"thô: {raw_text}; tay {hand_frames}/{inspected} frame | "
                              f"tay không khi rút ra="
                              f"{'có' if empty_hand_at is not None else 'chưa đủ frame'} | "
                              f"ambiguous={coordinator.event.exit_ambiguous}{debounce}",
                              flush=True)
                    else:
                        if (coordinator.event is None or
                                stamp < coordinator.event.started or
                                coordinator.event.state != "observing"):
                            continue
                        current_event = coordinator.event
                        if not gate_ai_ready(current_event):
                            deferred_gate_bursts.append((kind, edge, stamp, payload))
                            continue
                        limit = args.gate_burst_frames
                        if len(payload) > limit:
                            indices = ([round(i * (len(payload) - 1) / (limit - 1))
                                        for i in range(limit)] if limit > 1
                                       else [len(payload) // 2])
                            payload = [payload[i] for i in indices]
                        raw_scores = {}
                        qualified = Counter()
                        near_hand = Counter()
                        interrupted = False
                        for packet in payload:
                            if interrupt_requested():
                                interrupted = True
                                break
                            detections = infer_gate(packet)
                            for label, confidence, _ in detections:
                                if label.casefold() != "tay":
                                    raw_scores[label] = max(raw_scores.get(label, 0.),
                                                            confidence)
                                    coordinator.gate_hint(packet.stamp, label,
                                                          confidence)
                            candidate = record_gate_evidence(
                                coordinator, packet, detections,
                                args.hand_conf, args.gate_conf,
                                handheld_only=False,
                                hand_gap_fraction=args.hand_gap_fraction)
                            if candidate:
                                label, confidence, with_hand = candidate
                                qualified[label] += 1
                                if with_hand:
                                    near_hand[label] += 1
                        if interrupted:
                            pending_bursts.appendleft((kind, edge, stamp, payload))
                            break
                        observations = ", ".join(
                            f"{product_name(label, backend.catalog)} {score:.2f}"
                            for label, score in sorted(raw_scores.items(),
                                                       key=lambda row: row[1], reverse=True)[:3]
                        ) or "không thấy sản phẩm (ngưỡng hiển thị 0.40)"
                        trusted = ", ".join(
                            f"{product_name(label, backend.catalog)} "
                            f"{hits} frame, gần tay {near_hand[label]} frame"
                            for label, hits in qualified.items()
                        )
                        if not trusted:
                            add_hints = [
                                f"{product_name(label, backend.catalog)} {score:.2f}"
                                for label, score in current_event.gate_hints.items()
                                if current_event.baseline_valid
                                and current_event.post is not None
                                and current_event.post[label] > current_event.baseline[label]]
                            if add_hints:
                                trusted = "gợi ý ADD che khuất: " + ", ".join(add_hints)
                        trusted = trusted or "chưa đủ ngưỡng xác nhận"
                        print(f"EVENT {active_event_id} | CAM2 {edge.upper()} "
                              f"{len(payload)} frame | ứng viên: {observations} | "
                              f"đạt ngưỡng: {trusted}", flush=True)
                        coordinator.gate_batch_processed(edge, stamp)
                event = coordinator.event
                if (not blocked and event and event.state == "observing"
                        and (scale is None or event.weight_direction == "add")
                        and not baseline_processed and active_baseline_packets
                        and not interrupt_requested()):
                    baseline, _, used = basket.sample_packets(active_baseline_packets)
                    cart_ai_count += used
                    event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + used
                    coordinator.baseline_observation(baseline, basket.last_boxes)
                    baseline_processed = True
                    active_baseline_packets = ()
                    print(f"EVENT {event.event_id[:8]} | CAM0 BEFORE: "
                          f"{describe_counts(baseline, backend.catalog) if baseline is not None else 'không ổn định: ' + basket.last_failure + '; frames=' + repr(basket.last_counts)}",
                          flush=True)
                if (not blocked and event and event.state == "observing"
                        and gate_packet is not None
                        and event.clear_at is None
                        and gate_packet.sequence not in gate_detection_cache
                        and not interrupt_requested()
                        and remove_schedule.allow(time.monotonic(), gate_packet.stamp)):
                    detections = infer_gate(gate_packet)
                    live_gate_frames.append((gate_packet, detections))
                    cart_labels = {
                        backend.catalog[barcode]["class"]
                        for barcode, count in event.cart_before.items()
                        if count > 0 and barcode in backend.catalog}
                    recent = [(packet, rows) for packet, rows in live_gate_frames
                              if gate_packet.stamp - packet.stamp <= args.remove_exit_window]
                    choices = select_remove_clip(recent, cart_labels,
                                                 args.hand_conf, args.gate_conf,
                                                 args.hand_gap_fraction)
                    if len(choices) == 1:
                        choice = next(iter(choices.values()))
                        if event_timing.get("cam2_candidate_label") != choice.label:
                            event_timing["cam2_candidate_label"] = choice.label
                            event_timing["cam2_candidate_first_seen"] = gate_packet.stamp
                            print(f"EVENT {active_event_id} | CAM2 LIVE | "
                                  f"{product_name(choice.label, backend.catalog)} "
                                  f"{choice.confidence:.2f} | "
                                  f"gần tay {len(choice.supporting)} frame", flush=True)
                # Exit-window AI may have taken seconds; the loop-start `now`
                # is stale. Schedule CAM0 AFTER from the current clock.
                post_now = time.monotonic()
                if (scale is not None and event is not None and
                        event.state == "observing" and event.clear_at is not None and
                        event.weight_direction is None and weight_baseline is not None):
                    weight_result = scale.tracker.after(event.clear_at,
                                                        weight_baseline, post_now)
                    if weight_result is not None and coordinator.weight_observation(
                            event.clear_at, weight_result.direction,
                            weight_result.delta_g):
                        event_timing["weight_stable"] = post_now
                        print(f"EVENT {active_event_id} | HX711 AFTER: "
                              f"{weight_result.after_raw:.0f} raw | "
                              f"delta {weight_result.delta_g:+.1f} g | "
                              f"{weight_result.direction} | "
                              f"spread {weight_result.spread_g:.1f} g",
                              flush=True)
                if (not blocked and event and event.state == "observing"
                        and event.clear_at is not None
                        and (scale is None or event.weight_direction == "add")
                        and event.clear_at != post_sampled_clear
                        and post_now - event.clear_at >= args.post_first_attempt_delay
                        and post_now - last_post_attempt >= args.post_retry_delay
                        and not interrupt_requested()):
                    if not baseline_processed:
                        baseline, _, used = basket.sample_packets(active_baseline_packets)
                        cart_ai_count += used
                        event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + used
                        coordinator.baseline_observation(baseline, basket.last_boxes)
                        baseline_processed = True
                        active_baseline_packets = ()
                        print(f"EVENT {event.event_id[:8]} | CAM0 trước: "
                              f"{describe_counts(baseline, backend.catalog) if baseline is not None else 'không ổn định: ' + basket.last_failure + '; frames=' + repr(basket.last_counts)}",
                              flush=True)
                    event_timing.setdefault("cam0_post_attempt_start", time.monotonic())
                    sample_end = time.monotonic()
                    post, post_at, used = basket.sample(
                        cart_camera, max(event.clear_at + .01, sample_end - .8),
                        sample_end)
                    last_post_attempt = time.monotonic()
                    post_attempts += 1
                    cart_ai_count += used
                    event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + used
                    if post is not None:
                        final_post = post != event.baseline or post_attempts >= args.post_max_attempts
                        coordinator.basket_observation(post, post_at, basket.last_scores,
                                                       basket.last_boxes, final=final_post)
                        event_timing["cam0_post_stable"] = time.monotonic()
                        print(f"EVENT {event.event_id[:8]} | CAM0 sau: "
                              f"{describe_counts(post, backend.catalog)} | "
                              f"thay đổi: {describe_change(event.baseline, post, backend.catalog) if event.baseline_valid else 'không có mốc trước ổn định'}",
                              flush=True)
                        if final_post:
                            post_sampled_clear = event.clear_at
                        else:
                            print(f"EVENT {event.event_id[:8]} | CAM0 chưa đổi; "
                                  "sẽ kiểm tra lại sau khi vật nằm yên", flush=True)
                    elif post_attempts >= args.post_max_attempts:
                        coordinator.post_unavailable()
                        post_sampled_clear = event.clear_at
                        print(f"EVENT {event.event_id[:8]} | CAM0 không ổn định "
                              f"sau {args.post_max_attempts} lần: "
                              f"{basket.last_failure}; "
                              f"frame counts={basket.last_counts}; "
                              "chờ đối soát", flush=True)
                    elif post is None:
                        print(f"EVENT {event.event_id[:8]} | CAM0 AFTER "
                              f"thử {post_attempts}/{args.post_max_attempts}: "
                              f"{basket.last_failure}; "
                              f"frame counts={basket.last_counts}; sẽ thử lại",
                              flush=True)
                if deferred_gate_bursts and gate_ai_ready(coordinator.event):
                    pending_bursts.extendleft(reversed(deferred_gate_bursts))
                    deferred_gate_bursts.clear()
                elif coordinator.event is None or coordinator.event.state != "observing":
                    deferred_gate_bursts.clear()
                if not blocked and not pending_bursts and not interrupt_requested():
                    decision = coordinator.tick(time.monotonic())
                    if decision:
                        event_timing["decision_created"] = time.monotonic()
                        if decision.action == "remove" and coordinator.event:
                            event_timing["cam2_match_frames"] = (
                                coordinator.event.exit_evidence.hits(decision.label))
                        verb = "THÊM" if decision.action == "add" else "XÓA"
                        locked_hidden = (coordinator.event.locked_hidden.copy()
                                         if coordinator.event is not None else Counter())
                        print(f"EVENT {decision.event_id[:8]} | ĐỀ XUẤT {verb} "
                              f"{product_name(decision.label, backend.catalog)} "
                              f"({decision.confidence:.2f}); đang chờ backend",
                              flush=True)
                        try:
                            result = backend.submit(decision)
                            if result["decision"] == "accepted":
                                coordinator.backend_accepted()
                                if locked_hidden:
                                    print(f"EVENT {decision.event_id[:8]} | "
                                          "GIỎ ĐÃ KHÓA: CAM0 tạm không thấy "
                                          f"{describe_counts(locked_hidden, backend.catalog)}; "
                                          "backend vẫn giữ các món này", flush=True)
                            else:
                                coordinator.backend_rejected()
                            report_backend_result(decision.action, decision.barcode,
                                                  result, backend)
                            if result["decision"] == "accepted":
                                log_decision_latency(decision.action,
                                                     event_timing["decision_created"],
                                                     time.monotonic())
                            if preview:
                                preview.confirmed(decision.action, decision.barcode, result)
                        except Exception as exc:
                            blocked = True
                            print(f"BACKEND PENDING | {exc}", flush=True)
                if coordinator.notice:
                    notice_key = (active_event_id, coordinator.notice)
                    if notice_key != last_notice_key:
                        if coordinator.event and coordinator.event.state == "pending_scan":
                            action, label, reason = coordinator.event.pending_scan
                            verb = "THÊM" if action == "add" else "XÓA"
                            name = (product_name(label, backend.catalog) if label is not None
                                    else "sản phẩm chưa xác định")
                            print(f"EVENT {active_event_id} | CHƯA XÁC NHẬN {verb} "
                                  f"{name}: {reason}. "
                                  "Hãy quét GM65", flush=True)
                        elif coordinator.notice in ("cart_already_matches_basket",
                                                     "cart_camera_disagreement"):
                            action, label, before, after, backend_count = coordinator.notice_detail
                            name = product_name(label, backend.catalog)
                            if coordinator.notice == "cart_already_matches_basket":
                                print(f"EVENT {active_event_id} | KHÔNG GỬI "
                                      f"{'ADD' if action == 'add' else 'REMOVE'}: {name} "
                                      f"đã có số lượng x{backend_count} trong backend; "
                                      f"CAM0 trước x{before}, sau x{after}. "
                                      "Không cộng/trừ trùng. Nếu thử giỏ mới, "
                                      "hãy tạo session mới sau khi dọn giỏ.", flush=True)
                                if preview:
                                    preview.event_status = f"already in cart x{backend_count}"
                            else:
                                print(f"EVENT {active_event_id} | CẢNH BÁO {name}: "
                                      f"CAM0 trước x{before}, sau x{after}, "
                                      f"backend x{backend_count}; số lượng không khớp. "
                                      "Giỏ không đổi; cần đối soát trước khi thử lại.",
                                      flush=True)
                                if preview:
                                    preview.event_status = "camera/backend mismatch"
                        elif coordinator.notice == "hidden_item_not_locked":
                            label, camera_count, backend_count = coordinator.notice_detail
                            print(f"EVENT {active_event_id} | CHƯA XÁC NHẬN ADD: "
                                  f"CAM0 trước thấy {product_name(label, backend.catalog)} "
                                  f"x{camera_count}, backend chỉ có x{backend_count}; "
                                  "không thể khóa món cũ và bỏ qua việc nó biến mất. "
                                  "Giỏ không đổi; hãy đối soát session/giỏ vật lý.",
                                  flush=True)
                            if preview:
                                preview.event_status = "old item not in backend cart"
                        elif coordinator.notice in ("remove_outward_unknown",
                                                     "remove_not_in_cart",
                                                     "remove_camera_conflict"):
                            print(f"EVENT {active_event_id} | CHƯA XÁC NHẬN REMOVE: "
                                  f"{coordinator.notice}; giỏ không đổi", flush=True)
                            if preview:
                                preview.event_status = coordinator.notice
                        elif coordinator.notice in (
                                "basket_baseline_unavailable",
                                "multiple_or_conflicting_items",
                                "product_at_rim_but_basket_unconfirmed",
                                "backend_rejected"):
                            detail = (f" | chi tiết: {coordinator.notice_detail}"
                                      if coordinator.notice ==
                                      "multiple_or_conflicting_items" and
                                      coordinator.notice_detail else "")
                            print(f"EVENT {active_event_id} | CẢNH BÁO: "
                                  f"{coordinator.notice}{detail}; giỏ không đổi, "
                                  "tiếp tục nhận sự kiện mới", flush=True)
                        elif coordinator.notice == "empty_or_unconfirmed_tof_event":
                            print(f"EVENT {active_event_id} | KẾT THÚC: ToF có chuyển động "
                                  "nhưng không xác nhận được sản phẩm vào/ra; "
                                  "giỏ không đổi", flush=True)
                        else:
                            print(f"EVENT {active_event_id} | {coordinator.notice}", flush=True)
                        last_notice_key = notice_key
                if args.show_ai:
                    state = coordinator.event.state if coordinator.event else "idle"
                    preview.show(cart_packet, cart_fps, gate_packet, gate_fps,
                                 "backend paused" if blocked else state, now)
                    interrupt_requested()
                    if gui_quit:
                        break
                if args.status_log and now - last_status >= 5.0:
                    state = coordinator.event.state if coordinator.event else "idle"
                    health = "BACKEND PAUSED" if blocked else "online"
                    print(f"STATUS | cam0 {cart_fps:.1f} fps | cam2 {gate_fps:.1f} fps | "
                          f"AI0 {cart_ai_count / max(.001, now-last_status):.1f}/s | "
                          f"AI2 {gate_ai_count / max(.001, now-last_status):.1f}/s | "
                          f"ToF {distance} mm | {state} | {health}", flush=True)
                    last_status = now
                    cart_ai_count = gate_ai_count = 0
                time.sleep(.01)
        if args.show_ai:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
