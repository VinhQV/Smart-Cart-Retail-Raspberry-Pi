#!/usr/bin/env python3

import argparse
from copy import copy, deepcopy
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, redirect_stdout
from dataclasses import dataclass, replace
from pathlib import Path
import queue
import select
import sys
import threading
import time

import cv2
import numpy as np

from fusion_backend import AnomalyReporter, BackendClient, FrontendSessionChanged
from fusion_core import (FusionCoordinator, GateObservation, Policy, ScanHold,
                         basket_changes, locked_class_counts)
from fusion_hardware import BurstCollector, CameraWorker, ToFWorker
from fusion_preview import PreviewState
from fusion_weight import HX711Worker, ScanPlacementGuard, SessionZeroGuard, product_weight_check
from gate_buffer import GateRecoveryBudget, temporal_packets
from gm65_scanner import Scanner
from product_labels import CLASS_NAMES_11
from gate_detector import LiteRTDetector
from fusion_console import VietnameseConsole, diagnostic_stage, report_fatal_error


HERE = Path(__file__).resolve().parent


@contextmanager
def reset_cart_on_ctrl_c(backend, anomaly):
    """Ctrl+C huy phien mua hang va popup theo yeu cau; q chi dung firmware."""
    try:
        yield
    except KeyboardInterrupt:
        print("CTRL+C | dừng firmware; kết thúc phiên, tạo giỏ trống và tắt GM65", flush=True)
        # Dung/drain sender cu truoc false, tranh true den tre bat lai popup.
        anomaly.close()
        try:
            session = backend.reset_active_cart()
        except Exception as exc:
            print(f"CTRL+C RESET FAILED | {exc}; chưa xác nhận giỏ trống/mở khóa trên server",
                  flush=True)
            raise SystemExit(1) from None
        print(f"CTRL+C RESET OK | session {session} | cart empty | GM65 unlocked", flush=True)


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="SmartCart two-camera ToF online")
    parser.add_argument("--backend-url", required=True)
    parser.add_argument("--session-id", default="", help="Empty follows active frontend session")
    parser.add_argument("--technical-log", action="store_true",
                        help="Hiện log kỹ thuật đầy đủ khi chẩn đoán; mặc định log tiếng Việt ngắn")
    parser.add_argument("--mapping", type=Path, default=HERE / "ai_10products_mapping.json")
    parser.add_argument("--state-file", type=Path, default=HERE / "data/fusion_pending.sqlite3")
    parser.add_argument("--cart-camera", default="0", help="Full-cart V4L2 device")
    parser.add_argument("--gate-camera", default="2", help="Rim V4L2 device")
    parser.add_argument("--gate-csi", action="store_true", help="Use Picamera2 for rim camera")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--cart-camera-buffers", type=int, default=1)
    parser.add_argument("--gate-camera-buffers", type=int, default=1)
    parser.add_argument("--cart-model", type=Path, default=HERE / "models/best_4.tflite")
    parser.add_argument("--gate-model", type=Path, default=HERE / "models/gate_v5_candidate.tflite")
    parser.add_argument("--threads", type=int, default=3,
                        help="LiteRT threads per interpreter")
    parser.add_argument("--serial-add-ai", action="store_true",
                        help="Run CAM0/CAM2 ADD inference sequentially for Pi A/B testing")
    parser.add_argument("--cart-conf", type=float, default=.90)
    parser.add_argument("--gate-conf", type=float, default=.80)
    parser.add_argument("--hand-conf", type=float, default=.55)
    parser.add_argument("--hand-gap-fraction", type=float, default=.03,
                        help="Maximum hand/product box edge gap as frame diagonal fraction")
    parser.add_argument("--gate-burst-frames", type=int, default=6)
    parser.add_argument("--no-fast-add", action="store_true",
                        help="Disable single-frame dual-camera ADD + SQL weight trial")
    parser.add_argument("--no-fast-cart-weight", action="store_true",
                        help="Disable live CAM0 + SQL ADD when CAM2 has no qualified identity")
    parser.add_argument("--no-add-prefetch", action="store_true",
                        help="Disable event-only BEFORE/cache warmup for Pi A/B measurement")
    parser.add_argument("--fast-gate-frames", type=int, default=3,
                        help="Maximum CAM2 candidate frames in the fast ADD trial")
    parser.add_argument("--fast-gate-seconds", type=float, default=1.25,
                        help="Soft CAM2 search budget, checked between inference calls")
    parser.add_argument("--no-adaptive-gate", action="store_true",
                        help="Disable the bounded whole-passage CAM2 fallback for A/B comparison")
    parser.add_argument("--gate-buffer-frames", type=int, default=96)
    parser.add_argument("--gate-buffer-mb", type=int, default=96,
                        help="Raw image MiB per passage; capture retains at most two passages")
    parser.add_argument("--gate-tail-seconds", type=float, default=.45,
                        help="Minimum capture tail after confirmed CLEAR; extend until scale settles")
    parser.add_argument("--gate-tail-max-seconds", type=float, default=2.0,
                        help="Maximum capture tail even if HX711 never settles")
    parser.add_argument("--gate-adaptive-max-inferences", type=int, default=6,
                        help="Extra CAM2 calls shared by all passages in one event")
    parser.add_argument("--gate-adaptive-max-seconds", type=float, default=2.5,
                        help="Extra AI wall-time budget per event; checked between calls")
    parser.add_argument("--add-clear-check-frames", type=int, default=3,
                        help="CLEAR screening frames for a clean CAM0 +1 and stable scale ADD")
    parser.add_argument("--remove-burst-frames", type=int, default=10)
    parser.add_argument("--remove-track-fps", "--remove-live-ai-fps", type=float,
                        default=7.0, dest="remove_track_fps",
                        help="Maximum CAM2 AI rate during a ToF interaction")
    parser.add_argument("--remove-exit-window", type=float, default=.8,
                        help="Seconds of CAM2 frames frozen before raw ToF CLEAR")
    parser.add_argument("--remove-evidence-max-age", type=float, default=5.0,
                        help="Keep CAM2 exit evidence across repeated ToF CLEAR/ENTER in one interaction")
    parser.add_argument("--post-first-attempt-delay", type=float, default=.30)
    parser.add_argument("--post-retry-delay", type=float, default=.55)
    parser.add_argument("--post-max-attempts", type=int, default=3)
    parser.add_argument("--tof-max-mm", type=int, default=500,
                        help="Any of the three ToF sensors below this range opens an event")
    parser.add_argument("--tof-hits", type=int, default=2)
    parser.add_argument("--tof-clear", type=int, default=5)
    parser.add_argument("--tof-poll", type=float, default=.05)
    parser.add_argument("--tof-xshut-gpios", type=int, nargs=3,
                        default=(17, 27, 22), metavar=("LEFT", "MID", "RIGHT"),
                        help="BCM XSHUT pins for three VL53L0X sensors")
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
    parser.add_argument("--weight-trace-on-failure", action="store_true",
                        help="Print recent HX711 samples if pre-ENTER weight is unstable")
    parser.add_argument("--allow-missing-product-weight", action="store_true",
                        help="Legacy catalog only: allow products with BOTH weight fields unset")
    parser.add_argument("--catalog-refresh-seconds", type=float, default=30.0,
                        help="Refresh SQL product weights in background when idle or awaiting GM65")
    parser.add_argument("--vision-only", action="store_true",
                        help="Legacy camera-only mode, for comparison without HX711")
    args = parser.parse_args(argv)
    if (min(args.width, args.height, args.fps, args.threads, args.tof_max_mm,
            args.tof_hits, args.tof_clear, args.gate_burst_frames,
            args.add_clear_check_frames,
            args.remove_burst_frames) < 1
            or not 1 <= args.cart_camera_buffers <= 32
            or not 1 <= args.gate_camera_buffers <= 32
            or not 0 < args.cart_conf <= 1 or not 0 < args.gate_conf <= 1
            or not 0 < args.hand_conf <= 1
            or not 0 <= args.hand_gap_fraction <= .20
            or args.tof_poll <= 0 or args.remove_track_fps <= 0
            or len(set(args.tof_xshut_gpios)) != 3
            or not 0 < args.remove_exit_window <= 2.0
            or not 0 < args.remove_evidence_max_age <= 12.0
            or not 0 < args.post_first_attempt_delay <= 2.0
            or not 0 < args.post_retry_delay <= 3.0
            or args.post_max_attempts < 1
            or not 4 <= args.gate_buffer_frames <= 240
            or not 1 <= args.gate_buffer_mb <= 256
            or not 0 <= args.gate_tail_seconds <= 2.0
            or not args.gate_tail_seconds <= args.gate_tail_max_seconds <= 3.0
            or not 0 <= args.gate_adaptive_max_inferences <= 12
            or not 0 < args.gate_adaptive_max_seconds <= 6.0
            or not 1 <= args.fast_gate_frames <= 6
            or not 0 < args.fast_gate_seconds <= 3.0
            or args.weight_min_change_g <= 0 or args.weight_stable_spread_g <= 0
            or not 1.0 <= args.catalog_refresh_seconds <= 3600.0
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

    def poll_interrupt(self):
        # Chi lay phim huy/dung giua cac lan inference; giu phim s cho main.
        with self.events.mutex:
            interrupt = bool(self.events.queue and self.events.queue[0][0] in ("q", "c"))
        return self.read() if interrupt else (None, None)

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
        self.last_samples = ()
        self.last_locked_wobble = ()
        self.detection_cache = {}
        self.inference_calls = 0
        self.inference_seconds = 0.
        self.cache_hits = 0

    def detect_packet(self, packet):
        # Timestamp ngan cache cu khi camera reconnect/reset sequence.
        key = (packet.sequence, packet.stamp)
        if key not in self.detection_cache:
            started = time.monotonic()
            detections = self.detector.detect(packet.frame)
            self.inference_seconds += time.monotonic() - started
            self.inference_calls += 1
            self.detection_cache[key] = detections
            while len(self.detection_cache) > 128:
                self.detection_cache.pop(next(iter(self.detection_cache)))
        else:
            self.cache_hits += 1
        return self.detection_cache[key]

    def sample(self, camera, start, end, locked_counts=None):
        """Infer a few spaced buffered frames only when an event needs a count."""
        return self.sample_packets(camera.window(start, end), locked_counts)

    def sample_packets(self, packets, locked_counts=None, reuse_recent=False):
        """Infer a previously frozen view, independent of the live camera ring."""
        self.last_scores = {}
        self.last_boxes = ()
        self.last_failure = ""
        self.last_counts = ()
        self.last_samples = ()
        self.last_locked_wobble = ()
        calls_before = self.inference_calls
        if len(packets) < self.frames:
            self.last_failure = f"only {len(packets)} buffered frames"
            return None, 0.0, 0
        indices = [round(i * (len(packets) - 1) / (self.frames - 1))
                   for i in range(self.frames)]
        chosen = [packets[index] for index in indices]
        if reuse_recent:
            recent = [p for p in packets if packets[-1].stamp - p.stamp <= .8]
            if len(recent) >= self.frames:
                chosen = [recent[round(i * (len(recent) - 1) / (self.frames - 1))]
                          for i in range(self.frames)]
            chosen = select_cached_cart_packets(packets, self.detection_cache,
                                                self.frames, chosen)
        if any(right.stamp - left.stamp < .12
               for left, right in zip(chosen, chosen[1:])):
            self.last_failure = "sampled frames closer than 0.12s"
            return None, 0.0, 0
        counts = []
        scores = []
        boxes = []
        samples = []
        for packet in chosen:
            if self.should_interrupt and self.should_interrupt():
                self.last_failure = "interrupted by debug capture"
                return None, 0.0, self.inference_calls - calls_before
            detections = self.detect_packet(packet)
            samples.append((packet, detections))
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
        self.last_samples = tuple(samples)
        stable = counts[0] if all(row == counts[0] for row in counts[1:]) else None
        if stable is None and locked_counts is not None:
            labels = set().union(*(row.keys() for row in counts))
            wobble = {label for label in labels
                      if len({row[label] for row in counts}) > 1}
            # Chi cho mon CU dao dong trong so luong backend da khoa.
            # Moi mon vuot backend van phai dong nhat ca 3 frame.
            if all(max(row[label] for row in counts) <= locked_counts.get(label, 0)
                   for label in wobble):
                stable = Counter({label: min(row[label] for row in counts)
                                  for label in labels
                                  if min(row[label] for row in counts) > 0})
                self.last_locked_wobble = tuple(sorted(wobble))
        if stable is None:
            self.last_failure = "three CAM0 frames disagree"
        if stable is not None:
            self.last_scores = {label: min(row[label] for row in scores) for label in stable}
            self.last_boxes = tuple(boxes)
        return stable, chosen[-1].stamp, self.inference_calls - calls_before


def select_cached_cart_packets(packets, cache, frames, default):
    """AFTER van can 3 anh khac nhau; tai dung anh nhanh va bat buoc anh moi nhat.

    Khong chon bang confidence: ca anh da miss cung phai tham gia dong thuan.
    Chi lay cache trong 2s gan nhat cua window AFTER ma caller cung cap.
    """
    latest = packets[-1]
    fresh = [p for p in packets if latest.stamp - p.stamp <= 2.0]
    cached = [p for p in reversed(fresh)
              if (p.sequence, p.stamp) in cache and latest.stamp - p.stamp >= .12]
    for candidate in cached:
        selected = [candidate, latest]
        while len(selected) < frames:
            available = [p for p in fresh if all(
                abs(p.stamp - other.stamp) >= .12 for other in selected)]
            if not available:
                break
            selected.append(max(available, key=lambda p: min(
                abs(p.stamp - other.stamp) for other in selected)))
        if len(selected) == frames:
            return sorted(selected, key=lambda p: p.stamp)
    return default


@dataclass(frozen=True)
class BasketView:
    counts: Counter | None
    stamp: float
    used: int
    scores: dict
    boxes: tuple
    failure: str
    frame_counts: tuple
    samples: tuple
    completed_at: float
    locked_wobble: tuple = ()


def sample_single_cart_view(observer, packet, hand_conf):
    calls_before = observer.inference_calls
    detections = observer.detect_packet(packet)
    return single_cart_view(observer, packet, detections, hand_conf,
                            observer.inference_calls - calls_before)


class LiveCartPreparation:
    """Chuan bi MOT AFTER khi can dang tang; chi luong chinh xac nhan.

    Ket qua chi duoc dung cho dung event/CLEAR va ky nguyen camera.
    Future dang chay phai duoc thu hoi truoc khi dung lai interpreter CAM0.
    """

    def __init__(self):
        self.future = None
        self.packet = self.key = self.restarts = self.attempted = None

    def start(self, event, packet, restarts, observer, executor, hand_conf, now):
        if (event is None or event.state != "observing" or event.clear_at is None
                or event.enters != 1 or executor is None):
            return False
        key = (event.event_id, event.clear_at)
        if (self.future is not None or self.attempted == key or packet is None
                or not event.clear_at < packet.stamp <= now or now - packet.stamp > 1.):
            return False
        self.key, self.attempted = key, key
        self.packet, self.restarts = packet, restarts
        self.future = executor.submit(sample_single_cart_view, observer, packet, hand_conf)
        return True

    def take(self, event, restarts, now):
        if self.future is None or not self.future.done():
            return None
        view = self.future.result()
        self.future = None
        if (event is None or self.key != (event.event_id, event.clear_at)
                or event.state != "observing" or restarts != self.restarts
                or self.packet is None or not 0 <= now - self.packet.stamp <= 2.):
            self.packet = None
            return None
        packet, self.packet = self.packet, None
        return packet, view

    def reset(self):
        self.key = self.packet = self.attempted = None
        if self.future is not None and self.future.cancel():
            self.future = None


def single_cart_view(observer, packet, detections, hand_conf, used=0,
                     allow_clipped_labels=()):
    """Doc ket qua da infer; khong goi interpreter khi thu lai tu cache."""
    products = [(CLASS_NAMES_11[class_id], float(score), tuple(box))
                for box, class_id, score in detections
                if 0 <= class_id < 10 and score >= observer.confidence]
    counts = Counter(label for label, _, _ in products)
    scores = {label: min(score for name, score, _ in products if name == label)
              for label in counts}
    boxes = {label: tuple(box for name, _, box in products if name == label)
             for label in counts}
    height, width = packet.frame.shape[:2]
    clipped = any(x <= 1 or y <= 1 or x + w >= width - 1 or y + h >= height - 1
                  for label, _, (x, y, w, h) in products
                  if label not in allow_clipped_labels)
    hand = any(class_id == 10 and score >= hand_conf for _, class_id, score in detections)
    failure = "cart_hand_present" if hand else "clipped_cart_item" if clipped else ""
    return BasketView(None if failure else counts, packet.stamp,
                      used, scores, (boxes,), failure,
                      (counts,), ((packet, detections),), time.monotonic())


def qualify_fast_cart_pair(coordinator, observer, views, hand_conf):
    """Mon cu da khoa, dem khong doi: cham mep anh khong chan mon moi.

    Chi bo veto geometry cho nhan KHAC mon moi, cung so luong o BEFORE/AFTER
    va khong vuot stock backend. Mon moi van phai nguyen box; tay van chan.
    Khong infer them, khong bo detection/count nao khoi bang chung.
    """
    if len(views) != 2 or coordinator.event is None:
        return views
    before, after = views
    counts0, counts1 = before.frame_counts[0], after.frame_counts[0]
    changes = {name: counts1[name] - counts0[name]
               for name in set(counts0) | set(counts1) if counts1[name] != counts0[name]}
    if len(changes) != 1 or next(iter(changes.values())) != 1:
        return views
    label = next(iter(changes))
    locked = locked_class_counts(coordinator.event.cart_before, coordinator.catalog)
    unchanged = {name for name in counts0 if name != label
                 and 0 < counts0[name] == counts1[name] <= locked[name]}
    if not unchanged:
        return views
    qualified = []
    for view in views:
        packet, detections = view.samples[0]
        result = single_cart_view(observer, packet, detections, hand_conf,
                                  view.used, allow_clipped_labels=unchanged)
        qualified.append(replace(result, completed_at=view.completed_at))
    return tuple(qualified)


def single_gate_failure(packet, detections, hand_conf, product_conf, hand_gap_fraction):
    """Ly do frame chua du dieu kien; log giup tach loi chon anh va model."""
    products = [row for row in detections if row[0].casefold() != "tay"
                and row[1] >= product_conf]
    if not products:
        return "no_product_at_threshold"
    if len(products) > 1:
        return "multiple_products"
    height, width = packet.frame.shape[:2]
    x1, y1, x2, y2 = products[0][2]
    if x1 <= 1 or y1 <= 1 or x2 >= width - 1 or y2 >= height - 1:
        return "clipped_product"
    candidate = gate_candidate(detections, width, height, hand_conf, product_conf,
                               hand_gap_fraction)
    if candidate is None or not candidate[2]:
        return "hand_not_confirmed"
    return None


def single_gate_observation(packet, detections, hand_conf, product_conf, hand_gap_fraction):
    if single_gate_failure(packet, detections, hand_conf, product_conf, hand_gap_fraction):
        return None
    candidate = gate_candidate(detections, packet.frame.shape[1], packet.frame.shape[0],
                               hand_conf, product_conf, hand_gap_fraction)
    return GateObservation(packet.stamp, candidate[0], candidate[1], True)


def select_fast_gate_packets(packets, cache, raw_enter, raw_clear, hand_conf,
                             product_conf, hand_gap_fraction, preferred=(), limit=3,
                             clear_at=None, weight_labels=()):
    """Cache tot truoc; frame lan can mon bi cat/diem yeu truoc moc thoi gian.

    Hint >=0.60 chi de chon ANH moi. Xac nhan van can du gate-conf, gan tay,
    box khong bi cat va cac kiem tra CAM0/can/stock cua fast_add_observation.
    """
    clear_at = raw_clear if clear_at is None else clear_at
    valid = {p.sequence: p for p in packets
             if raw_enter - .35 <= p.stamp <= clear_at + .45
             and raw_clear - p.stamp <= 2.0}
    ordered = sorted(valid.values(), key=lambda p: p.stamp)
    if not ordered:
        return ()
    known = [p for p in ordered if p.sequence in cache and single_gate_observation(
        p, cache[p.sequence], hand_conf, product_conf, hand_gap_fraction)]
    known_sequences = {p.sequence for p in known}
    hinted = []
    for p in ordered:
        detections = cache.get(p.sequence, ())
        strength = max((float(score) for label, score, _ in detections
                        if label.casefold() != "tay" and score >= .60), default=0.)
        if strength and p.sequence not in known_sequences:
            compatible = any(label in weight_labels and score >= .60
                             for label, score, _ in detections)
            hinted.append((compatible, strength, p))
    neighbors = []
    for _, _, seed in sorted(hinted, key=lambda row: (row[0], row[1], row[2].stamp), reverse=True):
        # Truoc/sau box bi cat: vat dang di vao hay di ra deu co co hoi.
        # Anh da infer ma khong du bang chung khong can thu lai.
        for offset in (-.16, .16):
            available = [p for p in ordered if p.sequence not in cache
                         and .08 <= abs(p.stamp - seed.stamp) <= .35
                         and (p.stamp - seed.stamp) * offset > 0]
            if available:
                neighbors.append(min(available,
                    key=lambda p: abs(p.stamp - (seed.stamp + offset))))
    early = [p for p in preferred if p.sequence in valid]
    # Cache miss khong phai mot lan thu moi. Giu hint lam moc chon anh lan can.
    unseen = [p for p in ordered if p.sequence not in cache]
    early = [p for p in early if p.sequence not in cache]
    anchors = ([min(early or unseen, key=lambda p: abs(p.stamp - (raw_enter + .25))),
                unseen[len(unseen) // 2],
                min(early or unseen, key=lambda p: abs(p.stamp - (raw_enter + .55)))]
               if unseen else [])
    selected = []
    for p in sorted(known, key=lambda p: p.stamp, reverse=True) + neighbors + anchors + early + unseen:
        if p.sequence not in {row.sequence for row in selected}:
            selected.append(p)
        if len(selected) >= limit:
            break
    return tuple(selected)


def live_fast_gate_due(packet, frames, cache, raw_enter, seconds, budget=1.25):
    """Trai toi da 3 lan infer theo passage, thay vi tieu het ngay sau ENTER.

    ToF o tren camera: hint mon yeu/bi cat uu tien anh moi cach it nhat 0.16s;
    neu chua thay mon thi doi 0.35s. Dung ngay khi da co frame hop le.
    """
    if packet is None or packet.sequence in cache or len(frames) >= 3 or seconds >= budget:
        return False
    if packet.stamp < raw_enter + .12:
        return False
    if not frames:
        return True
    last_packet, rows = frames[-1]
    gap = .16 if any(label.casefold() != "tay" and score >= .60
                     for label, score, _ in rows) else .35
    return packet.stamp - last_packet.stamp >= gap


def sample_fast_cart_views(basket, before_packet, after_packet, hand_conf):
    # Chi worker nay goi interpreter CAM0; main dung interpreter CAM2 rieng.
    return (sample_single_cart_view(basket, before_packet, hand_conf),
            sample_single_cart_view(basket, after_packet, hand_conf))


def cached_fast_before_failure(observer, before_packet, event, raw_enter, hand_conf):
    """Anh BEFORE da dong bang: them AFTER khong sua duoc tuoi anh/tay che."""
    if (before_packet is None or not event.started - 1.5 <= before_packet.stamp < raw_enter):
        return "stale_or_wrong_passage_frame"
    detections = observer.detection_cache.get((before_packet.sequence, before_packet.stamp))
    if detections is not None and any(
            class_id == 10 and score >= hand_conf for _, class_id, score in detections):
        return "cart_hand_present"
    return None


def clipped_cart_labels(view):
    """Ten nhan sat mep anh de chan doan; khong thay geometry hay confidence."""
    labels = set()
    for packet, _ in view.samples:
        height, width = packet.frame.shape[:2]
        for boxes in view.boxes:
            for label, entries in boxes.items():
                if any(x <= 1 or y <= 1 or x + w >= width - 1 or y + h >= height - 1
                       for x, y, w, h in entries):
                    labels.add(label)
    return tuple(sorted(labels))


def attempt_fast_add(coordinator, basket, before_packet, after_packet, gate_packet,
                     infer_gate, raw_enter, raw_clear, hand_conf, hand_gap_fraction,
                     validate_after_ai, *, gate_packets=None, executor=None,
                     max_gate_seconds=1.25, next_gate_packet=None, add_strategy=None,
                     strategy_evidence=None):
    """CAM0 song song CAM2; dung tim gate ngay khi mot frame du bang chung.

    Cache giu ket qua de luong 3 frame khong infer lai cung anh khi fallback.
    validate_after_ai tra ve ly do tu choi, hoac None neu phan cung van hop le.
    """
    event = coordinator.event
    event_id, clear_at = event.event_id, event.clear_at
    if add_strategy is not None:
        reason = "two_of_three_unconfirmed"
        started = time.monotonic()
        candidates = tuple(gate_packets or (gate_packet,))
        tried = []
        cache = {}
        for index in range(len(candidates)):
            if time.monotonic() - started >= max_gate_seconds:
                break
            candidate = next_gate_packet() if next_gate_packet else candidates[index]
            if candidate is None:
                break
            cache[candidate.sequence] = infer_gate(candidate)
            tried.append(candidate)
            all_packets, all_cache = strategy_evidence or (tried, cache)
            decision, reason = add_strategy.decide(coordinator, basket, before_packet,
                (after_packet,), all_packets, all_cache, raw_enter, raw_clear, hand_conf,
                hand_gap_fraction, validate_after_ai, time.monotonic())
            if decision is not None:
                return decision, reason, ()
        return None, reason, ()
    permanent_failure = cached_fast_before_failure(basket, before_packet, event, raw_enter, hand_conf)
    if permanent_failure:
        return None, permanent_failure, ()
    future = (executor.submit(sample_fast_cart_views, basket, before_packet,
                               after_packet, hand_conf) if executor else None)
    gate = None
    started = time.monotonic()
    try:
        candidates = tuple(gate_packets or (gate_packet,))
        for index in range(len(candidates)):
            if gate is not None or time.monotonic() - started >= max_gate_seconds:
                break
            # Ket qua vua infer co the chi ra anh lan can tot hon moc tinh ban dau.
            candidate_packet = next_gate_packet() if next_gate_packet else candidates[index]
            if candidate_packet is None:
                break
            gate = single_gate_observation(candidate_packet, infer_gate(candidate_packet),
                hand_conf, coordinator.policy.gate_conf, hand_gap_fraction)
    finally:
        # Phai doi worker xong truoc khi fallback su dung cung interpreter/cache.
        views = future.result() if future else ()
    if gate is None:
        return None, "gate_frame_unconfirmed", views
    if not views:
        views = sample_fast_cart_views(basket, before_packet, after_packet, hand_conf)
    views = qualify_fast_cart_pair(coordinator, basket, views, hand_conf)
    before, after = views
    reason = validate_after_ai()
    if reason:
        return None, reason, views
    if before.counts is None or after.counts is None:
        return None, before.failure or after.failure, views
    decision = coordinator.fast_add_observation(
        event_id, clear_at, time.monotonic(), before.counts, before.stamp,
        after.counts, after.stamp, after.scores, gate, raw_enter, raw_clear)
    return decision, coordinator.fast_add_reason, views


def attempt_live_cart_add(coordinator, observer, before_packet, after_packet,
                          gate_packets, gate_cache, raw_enter, raw_clear,
                          hand_conf, hand_gap_fraction, validate, executor=None,
                          cached_after=False, add_strategy=None):
    """Can da tang on dinh: MOT AFTER live; SQL kiem nhan AI, khong ep nhan."""
    event = coordinator.event
    if (event is None or event.state != "observing" or event.clear_at is None
            or event.weight_direction != "add" or event.enters != 1 or before_packet is None
            or event.gate_ambiguous or event.exit_ambiguous or event.pending_scan
            or not weight_candidate_labels(coordinator)):
        return None, "live_not_ready", ()
    now = time.monotonic()
    permanent_failure = cached_fast_before_failure(observer, before_packet, event, raw_enter, hand_conf)
    if permanent_failure:
        return None, permanent_failure, ()
    max_age = (2. if cached_after and after_packet is not None and
               (after_packet.sequence, after_packet.stamp) in observer.detection_cache else 1.)
    if (after_packet is None or not event.clear_at < after_packet.stamp <= now
            or now - after_packet.stamp > max_age):
        return None, "camera_unavailable_during_ai", ()
    reason = validate()
    if reason:
        return None, reason, ()
    views = (executor.submit(sample_fast_cart_views, observer, before_packet,
                             after_packet, hand_conf).result() if executor
             else sample_fast_cart_views(observer, before_packet, after_packet, hand_conf))
    views = qualify_fast_cart_pair(coordinator, observer, views, hand_conf)
    before, after = views
    reason = validate()
    if reason:
        return None, reason, views
    if add_strategy is not None:
        decision, reason = add_strategy.decide(coordinator, observer, before_packet,
            (after_packet,), gate_packets, gate_cache, raw_enter, raw_clear,
            hand_conf, hand_gap_fraction, validate, time.monotonic())
        return decision, reason, views
    if before.counts is None or after.counts is None:
        return None, before.failure or after.failure, views
    matching = None
    for packet in gate_packets:
        if not max(before.stamp, raw_enter - .35, event.started - .5) < packet.stamp <= event.clear_at + .45:
            continue
        rows = gate_cache.get(packet.sequence, ())
        # Giữ mọi nhãn đối lập đã quan sát, kể cả frame thiếu tay.
        for label, score, _ in rows:
            if label.casefold() != "tay" and score >= coordinator.policy.gate_conf:
                event.gate_hints[label] = max(event.gate_hints.get(label, 0.), score)
        gate = single_gate_observation(packet, rows, hand_conf,
                                       coordinator.policy.gate_conf, hand_gap_fraction)
        if gate is not None and raw_clear - gate.stamp <= 2.:
            matching = gate
    decision = coordinator.fast_add_observation(event.event_id, event.clear_at,
        time.monotonic(), before.counts, before.stamp, after.counts, after.stamp,
        after.scores, matching, raw_enter, raw_clear, allow_cart_weight=True,
        after_sequence=after_packet.sequence)
    return decision, coordinator.fast_add_reason, views


def retry_cached_fast_add(coordinator, observer, before_packet, after_packets,
                          gate_packets, gate_cache, raw_enter, raw_clear,
                          hand_conf, hand_gap_fraction, validate, now, report=None):
    """Thu lai bang cache moi; van dung NGUYEN dieu kien FAST ADD hien tai."""
    event = coordinator.event
    def skipped(reason):
        if report is not None:
            report(reason)
        return None
    if (event is None or event.state != "observing" or event.clear_at is None
            or event.weight_direction != "add" or before_packet is None):
        return skipped("event_not_ready")
    before_rows = observer.detection_cache.get((before_packet.sequence, before_packet.stamp))
    after_packets = [p for p in after_packets
                     if event.clear_at < p.stamp <= now and now - p.stamp <= 2.
                     and (p.sequence, p.stamp) in observer.detection_cache]
    if before_rows is None:
        return skipped("before_frame_not_cached")
    if not after_packets:
        return skipped("after_frame_not_cached_or_stale")
    observer.cache_hits += 2
    # Anh AFTER moi nhat da infer, ke ca anh miss; khong cherry-pick confidence.
    after_packet = max(after_packets, key=lambda p: p.stamp)
    before = single_cart_view(observer, before_packet, before_rows, hand_conf)
    after = single_cart_view(observer, after_packet,
        observer.detection_cache[(after_packet.sequence, after_packet.stamp)], hand_conf)
    before, after = qualify_fast_cart_pair(coordinator, observer, (before, after), hand_conf)
    if before.counts is None or after.counts is None:
        return skipped("before:" + before.failure if before.counts is None
                       else "after:" + after.failure)
    for packet in sorted(gate_packets, key=lambda p: p.stamp, reverse=True):
        if packet.sequence not in gate_cache:
            continue
        gate = single_gate_observation(packet, gate_cache[packet.sequence], hand_conf,
                                       coordinator.policy.gate_conf, hand_gap_fraction)
        if gate is None:
            continue
        # Phan cung co the thay doi tu luc infer; khong commit truoc guard.
        failure = validate()
        if failure:
            return skipped(failure)
        decision = coordinator.fast_add_observation(
            event.event_id, event.clear_at, now, before.counts, before.stamp,
            after.counts, after.stamp, after.scores, gate, raw_enter, raw_clear)
        if decision:
            return decision
        if report is not None:
            report(coordinator.fast_add_reason)
    if not gate_packets:
        return skipped("gate_frame_unconfirmed")
    return None


def refresh_fast_add_after(coordinator, observer, before_packet, gate_packets,
                           gate_cache, raw_enter, raw_clear, hand_conf,
                           hand_gap_fraction, latest_packet, validate, executor=None):
    """CAM2 da du bang chung: chi infer MOT anh CAM0 moi, khong doi het buffer.

    Khong sua event/confidence/stock de ep nhan. Before van dong bang truoc ENTER;
    dung nguyen fast_add_observation de kiem tra counts, tay, passage va SQL.
    """
    event = coordinator.event
    now = time.monotonic()
    if (event is None or event.state != "observing" or event.clear_at is None
            or event.weight_direction != "add" or event.enters != 1
            or event.gate_ambiguous or event.exit_ambiguous or event.pending_scan
            or before_packet is None):
        return None, "refresh_not_ready", None
    before_rows = observer.detection_cache.get((before_packet.sequence, before_packet.stamp))
    if before_rows is None:
        return None, "before_frame_not_cached", None
    before = single_cart_view(observer, before_packet, before_rows, hand_conf)
    if before.counts is None and before.failure != "clipped_cart_item":
        return None, "before:" + before.failure, None
    if not event.started - 1.5 <= before_packet.stamp < raw_enter:
        return None, "stale_or_wrong_passage_frame", None
    eligible = []
    # Chi hoan kiem tra box mon cu den khi co AFTER; retry_cached_fast_add
    # van kiem tra cap anh day du truoc quyet dinh, khong chap nhan BEFORE mot minh.
    before_counts = before.counts if before.counts is not None else before.frame_counts[0]
    locked = locked_class_counts(event.cart_before, coordinator.catalog)
    for packet in gate_packets:
        gate = single_gate_observation(packet, gate_cache.get(packet.sequence, ()),
                                       hand_conf, coordinator.policy.gate_conf, hand_gap_fraction)
        if (gate is None or not max(before_packet.stamp, raw_enter - .35, event.started - .5)
                < gate.stamp <= min(now, event.clear_at + .45)
                or raw_clear - gate.stamp > 2.):
            continue
        products = [product for product in coordinator.catalog.values()
                    if product["class"] == gate.label]
        if (len(products) != 1 or product_weight_check(products[0], "add",
                event.delta_weight_g, required=True)
                or before_counts[gate.label] != locked[gate.label]
                or any(before_counts[name] > locked[name] for name in before_counts if name != gate.label)
                or any(row.with_hand and row.label != gate.label for row in event.crossing.rows)
                or any(name != gate.label and score >= coordinator.policy.gate_conf
                       for name, score in event.gate_hints.items())):
            continue
        eligible.append(packet)
    if not eligible:
        return None, "gate_frame_unconfirmed", None
    failure = validate()
    if failure:
        return None, failure, None
    # Snapshot lay NGAY TRUOC infer, khong dung cart_packet tu dau vong lap dai.
    packet = latest_packet()
    now = time.monotonic()
    if packet is None or not event.clear_at < packet.stamp <= now or now - packet.stamp > 1.:
        return None, "camera_unavailable_during_ai", None
    view = (executor.submit(sample_single_cart_view, observer, packet, hand_conf).result()
            if executor else sample_single_cart_view(observer, packet, hand_conf))
    reports = []
    decision = retry_cached_fast_add(coordinator, observer, before_packet, (packet,),
        eligible, gate_cache, raw_enter, raw_clear, hand_conf, hand_gap_fraction,
        validate, time.monotonic(), report=reports.append)
    return decision, "confirmed" if decision else (reports[-1] if reports else "refresh_unconfirmed"), view


def probe_fusion_decision(coordinator, now):
    """Chi nhan thanh cong som; GM65/notice van doi luong fallback hoan tat."""
    trial = copy(coordinator)
    trial.event = deepcopy(coordinator.event)
    decision = trial.tick(now)
    if decision is None or decision.verification_mode != "fusion":
        return None
    coordinator.event = trial.event
    coordinator.notice = trial.notice
    coordinator.notice_detail = trial.notice_detail
    return decision


def weight_candidate_labels(coordinator):
    event = coordinator.event
    if event is None or event.weight_direction not in ("add", "remove"):
        return set()
    return {product["class"] for barcode, product in coordinator.catalog.items()
            if (event.weight_direction != "remove" or event.cart_before[barcode] > 0)
            and product_weight_check(product, event.weight_direction,
                                     event.delta_weight_g, required=True) is None}


def validate_fusion_hardware(event, event_id, clear_at, direction, delta_g,
                             scale, baseline, tof, bursts, pending, cameras,
                             restarts, max_spread, product=None, on_weight=None,
                             require_product_weight=True):
    """Kiem tra moi ngay sau AI/GET; dung chung cho ADD va REMOVE."""
    pending.extend(bursts.drain())
    _, error = tof.snapshot()
    if error or bursts.error:
        return "tof_unavailable_during_ai"
    if any(row[0] == "edge" for row in pending) or not tof.is_clear():
        return "tof_changed_during_ai"
    if tuple(camera.restarts() for camera in cameras) != restarts:
        return "camera_restarted_during_ai"
    now = time.monotonic()
    for camera in cameras:
        packet, _, error = camera.snapshot()
        if error or packet is None or now - packet.stamp > 1.:
            return "camera_unavailable_during_ai"
    if event is None or event.event_id != event_id or event.clear_at != clear_at:
        return "event_changed_during_ai"
    if scale is None or baseline is None:
        return "weight_unavailable_during_ai"
    fresh = scale.tracker.after(clear_at, baseline, now, remember=False)
    if fresh is None:
        return "weight_unstable_or_stale_during_ai"
    if fresh.direction != direction:
        return "weight_direction_changed_during_ai"
    if abs(fresh.delta_g - delta_g) > max_spread:
        return "weight_delta_changed_during_ai"
    if product is not None:
        reason = product_weight_check(product, direction, fresh.delta_g,
                                      required=require_product_weight)
        if reason:
            return reason
    if on_weight:
        on_weight(fresh)
    return None


def fast_add_proof_is_fresh(event, decision, now):
    """Chi giu quyet dinh chua POST trong han 2s cua chinh anh AFTER."""
    if (event is None or event.event_id != decision.event_id
            or event.state != "await_backend" or event.clear_at is None
            or decision.action != "add" or event.enters != 1
            or "single_cart_before_after" not in decision.evidence
            or event.post_at is None or not event.clear_at < event.post_at <= now):
        return False
    oldest = event.post_at
    if "cart_confirmation" in decision.evidence:
        proof = event.cart_weight_proof
        if proof is None or proof.event_id != event.event_id or proof.clear_at != event.clear_at:
            return False
        oldest = min(oldest, proof.stamp)
    return 0 <= now - oldest <= 2.


def defer_exit_for_add(kind, event, stamp, scale, baseline, now):
    """ADD duoc lay AFTER truoc; EXIT van giu lai cho fallback/REMOVE."""
    if (kind != "exit" or scale is None or baseline is None or event is None
            or event.state != "observing" or event.clear_at != stamp):
        return False
    if event.weight_direction == "add":
        return True
    return (event.weight_direction is None and
            scale.tracker.provisional_direction(stamp, baseline, now) != "remove")


def fusion_decision_can_wait(event, decision, started, now):
    """Giu AI da xong toi da 2s khi hut can; khong POST bang so can cu."""
    return bool(event is not None and event.event_id == decision.event_id
                and event.state == "await_backend" and event.clear_at is not None
                and event.weight_direction == decision.action
                and decision.verification_mode == "fusion" and not event.pending_scan
                and 0 <= now - started <= 2.)


def sample_basket_view(observer, packets, locked_counts=None, reuse_recent=False):
    counts, stamp, used = observer.sample_packets(packets, locked_counts, reuse_recent)
    return BasketView(counts, stamp, used, dict(observer.last_scores),
                      tuple(observer.last_boxes), observer.last_failure,
                      tuple(observer.last_counts), tuple(observer.last_samples),
                      time.monotonic(), tuple(observer.last_locked_wobble))


def sample_add_views(observer, before_packets, after_packets, locked_counts=None):
    """Run both CAM0 views on one worker; the gate model stays on the main thread."""
    before = (sample_basket_view(observer, before_packets)
              if before_packets is not None else None)
    after = sample_basket_view(observer, after_packets, locked_counts, reuse_recent=True)
    return before, after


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
                        min_hits=2, on_progress=None, should_interrupt=None):
    """Reuse live AI, sample the whole exit window, then inspect likely neighbors."""
    if not cart_labels:
        return {}, False, 0, 0
    analyzed = [(packet, cache[packet.sequence]) for packet in packets
                if packet.sequence in cache]
    choices = select_remove_clip(analyzed, cart_labels, hand_conf, product_conf,
                                 hand_gap_fraction, min_hits)
    missing_count = 0
    def stopped():
        return ((should_interrupt is not None and should_interrupt()) or
                (on_progress is not None and on_progress()))
    if stopped():
        return {}, False, len(analyzed), missing_count
    if not choices and packets and max_missing > 0:
        missing = [packet for packet in packets if packet.sequence not in cache]
        if len(missing) > max_missing:
            indices = [round(index * (len(missing) - 1) / (max_missing - 1))
                       for index in range(max_missing)] if max_missing > 1 else [len(missing) - 1]
            missing = [missing[index] for index in indices]
        for packet in missing:
            if stopped():
                return {}, False, len(analyzed), missing_count
            analyzed.append((packet, infer(packet)))
            missing_count += 1
            if stopped():
                return {}, False, len(analyzed), missing_count
            choices = select_remove_clip(analyzed, cart_labels, hand_conf,
                                         product_conf, hand_gap_fraction, min_hits)
            if choices:
                # Cung quy tac nhu cache co san: van kiem tra tail ben duoi.
                break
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
                    if stopped():
                        return {}, False, len(analyzed), missing_count
                    analyzed.append((packet, infer(packet)))
                    missing_count += 1
                    if stopped():
                        return {}, False, len(analyzed), missing_count
                    if missing_count >= max_missing + 2:
                        break
                if missing_count >= max_missing + 2:
                    break
            analyzed.sort(key=lambda row: row[0].stamp)
            choices = select_remove_clip(analyzed, cart_labels, hand_conf,
                                         product_conf, hand_gap_fraction, min_hits)
    if choices and packets and max_missing > 0:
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
                if stopped():
                    return {}, False, len(analyzed), missing_count
                analyzed.append((packet, infer(packet)))
                seen.add(packet.sequence)
                missing_count += 1
                if stopped():
                    return {}, False, len(analyzed), missing_count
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


def add_needs_exit_hints(event, policy, catalog=None):
    """Keep the saved CAM2 exit clip for ADD cases its hints can still resolve."""
    if not event.clear_processed:
        return True
    if not event.baseline_valid or event.post is None:
        return True
    changes = basket_changes(event, catalog or {})
    added = [(label, delta) for label, delta in changes if delta > 0]
    hidden = [(label, delta) for label, delta in changes if delta < 0]
    if len(added) != 1 or added[0][1] != 1:
        return True
    if not hidden:
        return False
    label = added[0][0]
    return (event.crossing.hits(label) == 0 and
            event.gate_hints.get(label, 0.0) < policy.occlusion_hint_conf)


def clean_add_label(event, catalog, min_confidence=.90):
    """Allow a smaller CLEAR screen only for a stable, single, visible ADD."""
    if (event is None or event.weight_direction != "add" or
            not event.baseline_valid or event.post is None or not event.post_final or
            event.enters != 1 or event.gate_ambiguous):
        return None
    changes = basket_changes(event, catalog)
    if len(changes) != 1 or changes[0][1] != 1:
        return None
    label = changes[0][0]
    if event.post_scores.get(label, 0.0) < min_confidence:
        return None
    locked = sum(count for barcode, count in event.cart_before.items()
                 if catalog.get(barcode, {}).get("class") == label)
    if event.baseline[label] != locked:
        return None
    return label


def adaptive_gate_reason(coordinator):
    """Chi bo sung AI cho ca yeu; khong thay doi nguong hay quy tac ra quyet dinh."""
    event = coordinator.event
    policy = coordinator.policy
    if (event is None or event.state != "observing" or event.clear_at is None or
            not policy.require_weight or event.gate_ambiguous or event.exit_ambiguous):
        return None
    if event.weight_direction == "remove" and event.exit_processed:
        labels = {row.label for row in event.exit_evidence.rows}
        if len(labels) == 1:
            label = next(iter(labels))
            latest = max(row.stamp for row in event.exit_evidence.rows)
            anchor = event.exit_anchor_at if event.exit_anchor_at is not None else event.clear_at
            locked = any(count > 0 and coordinator.catalog.get(barcode, {}).get("class") == label
                         for barcode, count in event.cart_before.items())
            if (locked and event.exit_evidence.hand_hits(label) >= policy.gate_hits and
                    0 <= anchor - latest <= policy.remove_exit_recent_seconds):
                return None
        return "remove_identity_weak"
    if (event.weight_direction == "add" and event.clear_processed and
            (event.post_final or event.post_exhausted)):
        if coordinator.add_without_baseline_label(event) is not None:
            return None
        if clean_add_label(event, coordinator.catalog, policy.cart_conf) is not None:
            return None
        if add_needs_exit_hints(event, policy, coordinator.catalog):
            return "add_identity_weak"
    return None


def analyze_gate_buffer(packets, cache, infer, labels, hand_conf, product_conf,
                        hand_gap_fraction=.03, max_missing=6, max_seconds=2.5,
                        should_interrupt=None, on_progress=None, preferred_labels=()):
    """Phu cac khoang chua co AI, roi kiem tra frame gan san pham tren tay.

    Confidence thap/box bi cat chi dung de CHON frame lan can. Bang chung
    xac nhan van duoc loc bang gate-conf va quy tac FusionCoordinator.
    """
    packets = sorted({p.sequence: p for p in packets}.values(), key=lambda p: p.stamp)
    started = time.monotonic()
    calls = 0
    completed = False

    def run(packet):
        nonlocal calls, completed
        if completed:
            return False
        if packet.sequence in cache:
            return True
        if (calls >= max_missing or time.monotonic() - started >= max_seconds or
                (should_interrupt is not None and should_interrupt())):
            return False
        cache[packet.sequence] = infer(packet)
        calls += 1
        completed = bool(on_progress and on_progress(detected()))
        return not completed

    def detected():
        return [(p, cache[p.sequence]) for p in packets if p.sequence in cache]

    def anchors():
        ranked = []
        for packet, detections in detected():
            height, width = packet.frame.shape[:2]
            hands = [box for label, score, box in detections
                     if label.casefold() == "tay" and score >= hand_conf]
            for label, score, box in detections:
                if label not in labels or score < .4 or not hands:
                    continue
                gap = min(hand_item_gap(hand, box, width, height) for hand in hands)
                if gap > hand_gap_fraction:
                    continue
                clipped = (box[0] <= 2 or box[1] <= 2 or
                           box[2] >= width - 2 or box[3] >= height - 2)
                area = max(0., float(box[2] - box[0])) * max(0., float(box[3] - box[1]))
                visible = min(1., area / max(1., .05 * width * height))
                ranked.append((label in preferred_labels,
                               score + .10 * visible - (.05 if clipped else 0.), packet.stamp))
        return sorted(ranked, reverse=True)

    # Chua biet vat o dau: phu thoi gian. Da thay vat: danh ngan sach cho lan can.
    reserved = min(2, max_missing)
    scan_count = (max_missing - reserved if not anchors()
                  else min(2, max_missing - reserved))
    missing = [p for p in packets if p.sequence not in cache]
    for packet in temporal_packets(missing, scan_count,
                                   covered=[p.stamp for p, _ in detected()]):
        if not run(packet):
            break
    for _, _, stamp in anchors():
        neighbors = sorted((p for p in packets if p.sequence not in cache and
                            .03 <= abs(p.stamp - stamp) <= .25),
                           key=lambda p: abs(p.stamp - stamp))
        for packet in neighbors:
            if not run(packet):
                break
        if calls >= max_missing or time.monotonic() - started >= max_seconds:
            break
    # Neu khong thay tay/nhan, dung phan ngan sach con lai de phu them khoang trong.
    missing = [p for p in packets if p.sequence not in cache]
    for packet in temporal_packets(missing, max_missing - calls,
                                   covered=[p.stamp for p, _ in detected()]):
        if not run(packet):
            break
    return detected(), calls, time.monotonic() - started


def apply_gate_buffer(coordinator, clip, analyzed, hand_conf, product_conf,
                      hand_gap_fraction=.03):
    """ADD dung ca passage; REMOVE chi dung frame TRUOC raw CLEAR, con moi."""
    event = coordinator.event
    if (event is None or event.state != "observing" or event.clear_at != clip.clear_at or
            clip.enter_at < event.started):
        return False
    sequences = {p.sequence for p in clip.packets}
    analyzed = [(p, rows) for p, rows in analyzed
                if p.sequence in sequences and
                max(event.started - .5, clip.raw_enter_at - .4, event.clear_at -
                    coordinator.policy.remove_exit_evidence_max_age_seconds)
                <= p.stamp <= clip.end_at]
    if event.weight_direction == "add":
        for packet, detections in analyzed:
            for label, confidence, _ in detections:
                if label.casefold() != "tay":
                    coordinator.gate_hint(packet.stamp, label, confidence)
            record_gate_evidence(coordinator, packet, detections, hand_conf,
                                 product_conf, handheld_only=True,
                                 hand_gap_fraction=hand_gap_fraction)
        return True
    if event.weight_direction != "remove":
        return False
    labels = {coordinator.catalog[barcode]["class"]
              for barcode, count in event.cart_before.items()
              if count > 0 and barcode in coordinator.catalog}
    # Khong cho frame giua giao dich/sau CLEAR bien thanh bang chung di RA.
    recent = [(p, rows) for p, rows in analyzed
              if clip.raw_clear_at - coordinator.policy.remove_exit_recent_seconds
              <= p.stamp <= min(clip.raw_clear_at, clip.clear_at)]
    choices = select_remove_clip(recent, labels, hand_conf, product_conf,
                                 hand_gap_fraction, min_hits=2)
    plausible = set()
    for packet, rows in recent:
        hands = [box for label, conf, box in rows
                 if label.casefold() == "tay" and conf >= hand_conf]
        plausible.update(label for label, conf, box in rows
                         if label.casefold() != "tay" and conf >= product_conf and any(
                             hand_item_gap(hand, box, packet.frame.shape[1],
                                           packet.frame.shape[0]) <= hand_gap_fraction
                             for hand in hands))
    coordinator.exit_observation(clip.clear_at,
                                 {label: choice.supporting for label, choice in choices.items()},
                                 ambiguous=len(plausible) > 1,
                                 raw_clear_at=clip.raw_clear_at)
    return True


def report_backend_result(action, barcode, response, backend):
    name = backend.catalog.get(barcode, {}).get("name", barcode)
    if response["decision"] == "accepted":
        verb = "ĐÃ THÊM" if action == "add" else "ĐÃ XÓA"
        print(f"XÁC NHẬN | {verb}: {name} | giỏ: {describe_cart(backend.cart)}",
              flush=True)
    else:
        print(f"CHƯA XÁC NHẬN | {action.upper()} {name} | backend từ chối: "
              f"{response.get('reasons')}", flush=True)


def main(add_strategy=None, args=None, inference_runtime=None):
    args = arguments() if args is None else args
    if add_strategy is not None and (args.vision_only or args.no_fast_add or args.no_fast_cart_weight):
        raise ValueError("Bản ADD 2/3 cần HX711 và đường ADD nhanh được bật.")
    from cart_detector import ProductDetector
    policy = Policy(cart_conf=args.cart_conf, gate_conf=args.gate_conf,
                    remove_exit_evidence_max_age_seconds=args.remove_evidence_max_age,
                    remove_exit_recent_seconds=args.remove_exit_window,
                    require_weight=not args.vision_only,
                    require_scan_placement=not args.vision_only,
                    require_product_weight=(not args.vision_only and
                                            not args.allow_missing_product_weight))
    with ExitStack() as stack:
        if not args.technical_log:
            stack.enter_context(redirect_stdout(VietnameseConsole(sys.stdout)))
        backend = BackendClient(args.backend_url, args.mapping, args.state_file, args.session_id)
        stack.callback(backend.close)
        backend.connect()
        anomaly_executor = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        anomaly = AnomalyReporter(backend.base, anomaly_executor)
        stack.callback(anomaly.close)
        stack.enter_context(reset_cart_on_ctrl_c(backend, anomaly))
        print("FRONTEND GM65 | async anomaly API on; same backend URL; unlock after ACK + CLEAR",
              flush=True)
        catalog_executor = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        catalog_future = None
        catalog_session = None
        last_catalog_refresh = time.monotonic()
        last_catalog_error = None
        session_executor = (stack.enter_context(ThreadPoolExecutor(max_workers=1))
                            if not backend.fixed_session else None)
        session_poll_future = None
        coordinator = FusionCoordinator(backend.catalog, policy)
        scale = None
        if not args.vision_only:
            scale = HX711Worker(args.weight_calibration,
                                args.weight_min_change_g,
                                args.weight_stable_spread_g)
            stack.callback(scale.close)
        if inference_runtime is None:
            with diagnostic_stage(f"Nạp model CAM0 ({args.cart_model.name})"):
                cart_detector = ProductDetector(str(args.cart_model), args.threads, .5, .5,
                                                class_names=CLASS_NAMES_11)
            with diagnostic_stage(f"Nạp model CAM2 ({args.gate_model.name})"):
                gate_detector = LiteRTDetector(args.gate_model, threads=args.threads)
                if list(gate_detector.names) != CLASS_NAMES_11:
                    raise RuntimeError("Gate model class order differs from cart model")
        else:
            cart_detector, gate_detector = inference_runtime.start(args)
            stack.callback(inference_runtime.close)
        print(f"GATE MODEL | {args.gate_model} | size={gate_detector.size} | "
              f"threads={args.threads} | input={gate_detector.input_info['dtype']}",
              flush=True)
        cart_camera = CameraWorker("cart", args.cart_camera, args.width, args.height,
                                   args.fps, ring_frames=max(60, args.fps * 3),
                                   buffer_frames=getattr(args, "cart_camera_buffers", 1))
        stack.callback(cart_camera.close)
        gate_camera = CameraWorker("gate", args.gate_camera, args.width, args.height,
                                   args.fps, ring_frames=max(60, args.fps * 3),
                                   csi=args.gate_csi,
                                   buffer_frames=getattr(args, "gate_camera_buffers", 1))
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
        tof = ToFWorker(args.tof_max_mm, args.tof_hits, args.tof_clear,
                        args.tof_poll, xshut_gpios=args.tof_xshut_gpios,
                        use_absolute_gate=True)
        stack.callback(tof.close)
        if inference_runtime is not None:
            inference_runtime.bind(cart_camera, gate_camera, tof)
            # Stop the AI owner before closing its camera/ToF dependencies.
            stack.callback(inference_runtime.close)
        bursts = BurstCollector(tof, gate_camera,
                                max_frames=max(args.gate_burst_frames,
                                               args.remove_burst_frames),
                                cart_camera=cart_camera,
                                scale_tracker=scale.tracker if scale is not None else None,
                                exit_window=args.remove_exit_window,
                                adaptive_buffer=not args.no_adaptive_gate,
                                buffer_frames=args.gate_buffer_frames,
                                buffer_bytes=args.gate_buffer_mb * 1024 * 1024,
                                buffer_tail=args.gate_tail_seconds,
                                buffer_tail_max=args.gate_tail_max_seconds)
        stack.callback(bursts.close)
        scanner = Scanner(args)
        stack.callback(scanner.close)
        scanner.start()
        preview = (PreviewState(backend.catalog, args.cart_conf, args.gate_conf)
                   if args.show_ai else None)
        gui_quit = False
        terminal_keys = None
        pending_terminal_action = None

        def interrupt_requested():
            nonlocal gui_quit, pending_terminal_action
            if terminal_keys is not None and hasattr(terminal_keys, "poll_interrupt"):
                key, stamp = terminal_keys.poll_interrupt()
                if key is not None:
                    pending_terminal_action = (key, stamp)
            if pending_terminal_action is not None:
                cart_stop.set()
                return True
            if args.show_ai:
                gui_key = cv2.waitKey(1) & 255
                if gui_key == ord("q"):
                    gui_quit = True
            return gui_quit

        # LiteRT interpreters are independent. CAM0 can infer in one worker
        # while CAM2 runs in this loop; preview/UI changes stay on this thread.
        parallel_add = scale is not None and not args.serial_add_ai
        cart_executor = (stack.enter_context(ThreadPoolExecutor(max_workers=1))
                         if parallel_add else None)
        basket = BasketObserver(
            cart_detector, args.cart_conf, policy.basket_frames,
            preview.cart_sample if preview and not parallel_add else None,
            should_interrupt=interrupt_requested if not parallel_add else None)
        cart_stop = threading.Event()
        if parallel_add:
            basket.should_interrupt = cart_stop.is_set
        live_cart_preparation = LiveCartPreparation()
        cart_future = None
        cart_future_event_id = None
        cart_future_clear_at = None
        prefetch_future = None
        prefetch_event_id = None
        fast_add_attempted = None
        fast_post_guard = None
        post_sampled_clear = None
        post_attempts = 0
        last_post_attempt = 0.0
        last_status = time.monotonic()
        scale_signal_ok = True
        last_session_poll = 0.0
        last_retry = 0.0
        last_error = None
        last_notice_key = None
        active_event_id = None
        blocked = False
        scan_hold = ScanHold()
        manual_unlock_wait = False
        scan_placement = ScanPlacementGuard(10.0)
        ready_decision = None
        ready_session = None
        last_submit_retry = float("-inf")
        camera_paused = False
        camera_recovered_at = None
        camera_restarts = (cart_camera.restarts(), gate_camera.restarts())
        cart_ai_count = gate_ai_count = 0
        gate_detection_cache = {}
        qualified_gate_packets = deque(maxlen=8)
        remove_schedule = RemoveInferenceSchedule(args.remove_track_fps)
        pending_bursts = deque()
        deferred_gate_bursts = deque()
        deferred_exit_bursts = deque()
        frozen_baselines = {}
        frozen_weight_baselines = {}
        active_baseline_packets = ()
        fast_before_packet = None
        baseline_processed = False
        gate_recovery = GateRecoveryBudget(args.gate_adaptive_max_inferences,
                                          args.gate_adaptive_max_seconds)
        live_gate_frames = deque(maxlen=max(12, int(args.remove_track_fps * 3)))
        event_timing = {}
        weight_baseline = None
        last_weight_clear = None

        session_zero = SessionZeroGuard(args.weight_calibration) if scale is not None else None
        zero_wait = False
        zero_alert = False
        zero_status = None
        if session_zero is not None and not backend.cart_counts() and coordinator.event is None:
            session_zero.arm(backend.session)
            zero_wait = not session_zero.check(scale.tracker, time.monotonic(), tof.is_clear())

        def reset_frontend_observations():
            nonlocal coordinator, post_sampled_clear, post_attempts, active_event_id
            nonlocal last_notice_key, active_baseline_packets, baseline_processed
            nonlocal weight_baseline, last_weight_clear, ready_decision, ready_session
            nonlocal session_poll_future, last_session_poll
            nonlocal catalog_future, catalog_session, last_catalog_refresh
            nonlocal fast_before_packet
            nonlocal zero_wait, zero_alert, zero_status
            nonlocal manual_unlock_wait
            manual_unlock_wait = False
            cart_stop.set()
            live_cart_preparation.reset()
            if anomaly.reset_session(backend.session):
                print("FRONTEND GM65 | session reset; clear previous Pi alert queued",
                      flush=True)
            coordinator = FusionCoordinator(backend.catalog, policy)
            if session_zero is not None:
                session_zero.arm(backend.session, time.monotonic())
                zero_wait, zero_alert, zero_status = True, True, None
                anomaly.lock(backend.session, "zero:" + str(backend.session), "session_zero_required")
            ready_decision = ready_session = None
            if session_poll_future is not None:
                session_poll_future.cancel()
                session_poll_future = None
            last_session_poll = time.monotonic()
            if catalog_future is not None:
                catalog_future.cancel()
                catalog_future = None
            catalog_session = None
            last_catalog_refresh = time.monotonic()
            scan_placement.reset()
            post_sampled_clear = None
            post_attempts = 0
            active_event_id = None
            last_notice_key = None
            active_baseline_packets = ()
            fast_before_packet = None
            baseline_processed = False
            weight_baseline = last_weight_clear = None
            gate_detection_cache.clear()
            qualified_gate_packets.clear()
            live_gate_frames.clear()
            event_timing.clear()
            pending_bursts.clear()
            deferred_gate_bursts.clear()
            deferred_exit_bursts.clear()
            frozen_baselines.clear()
            frozen_weight_baselines.clear()
            gate_recovery.reset()
            bursts.drain()
            bursts.reset_interaction_buffer()
            remove_schedule.last_packet_at = float("-inf")
            scanner.begin_transaction()
            stamp = time.monotonic()
            scan_hold.update(True, False, stamp)
            scan_hold.update(False, tof.is_clear(), stamp)
            if preview:
                preview.catalog = backend.catalog
                preview.reset_session()
            print(f"SESSION CHANGED | frontend {backend.session}; "
                  "hủy giao dịch chưa gửi của phiên cũ, tải giỏ phiên mới", flush=True)

        def cancel_locked_transaction():
            nonlocal ready_decision, ready_session, blocked, manual_unlock_wait
            nonlocal active_event_id, last_notice_key, weight_baseline, last_weight_clear
            nonlocal active_baseline_packets, fast_before_packet, baseline_processed
            nonlocal post_sampled_clear, post_attempts, fast_add_attempted, fast_post_guard
            if backend.store.get():
                print("ĐIỀU KHIỂN | Chưa thể mở khóa: giao dịch đã gửi đang chờ máy chủ trả lời.", flush=True)
                return
            if zero_wait:
                print("ĐIỀU KHIỂN | Phiên mới cần giỏ trống ở 0 g ±10 g; phím C không bỏ kiểm tra này.", flush=True)
                return
            stamp = time.monotonic()
            cart_stop.set()
            live_cart_preparation.reset()
            coordinator.reset_for_session()
            ready_decision = ready_session = None
            blocked = False
            manual_unlock_wait = True
            active_event_id = last_notice_key = None
            weight_baseline = None
            last_weight_clear = stamp
            if scale is not None:
                scale.tracker.mark_discontinuity(stamp)
            # Future dang invoke phai thu hoi truoc khi dung lai interpreter.
            active_baseline_packets = ()
            fast_before_packet = None
            baseline_processed = False
            post_sampled_clear = fast_add_attempted = fast_post_guard = None
            post_attempts = 0
            event_timing.clear()
            gate_detection_cache.clear()
            qualified_gate_packets.clear()
            live_gate_frames.clear()
            pending_bursts.clear()
            deferred_gate_bursts.clear()
            deferred_exit_bursts.clear()
            frozen_baselines.clear()
            frozen_weight_baselines.clear()
            gate_recovery.reset()
            scan_placement.reset()
            bursts.drain()
            bursts.reset_interaction_buffer()
            bursts.last_clear_at = stamp
            scanner.begin_transaction()
            scan_hold.update(True, False, stamp)
            anomaly.unlock()
            anomaly.poll()
            if preview:
                preview.event_status = "Đã hủy giao dịch lỗi; đang mở khóa"
            print("ĐIỀU KHIỂN | Đã hủy giao dịch chưa gửi; giữ nguyên giỏ. Chờ tắt cảnh báo và ToF CLEAR để mở khóa.", flush=True)

        def poll_scanner():
            nonlocal ready_decision, ready_session, last_submit_retry
            if blocked or coordinator.event is None:
                return
            stamp = time.monotonic()
            scanned = scanner.read(stamp)
            if not scanned:
                return
            received_at = scanner.last_read_stamp
            received_at = received_at if isinstance(received_at, (float, int)) else stamp
            current = coordinator.event
            if (current is None or (current.state == "observing" and
                    received_at < event_timing.get("tof_enter_raw", current.started))):
                return
            if coordinator.scan_locked:
                scan_hold.update(True, False, stamp)
            decision = coordinator.scan(scanned, received_at)
            if decision:
                ready_decision, ready_session = decision, backend.session
                last_submit_retry = float("-inf")
            elif coordinator.event and coordinator.event.state == "await_scan_placement":
                cart_stop.set()
                if coordinator.event.immediate_remove_scan:
                    print(f"EVENT {active_event_id} | GM65 REMOVE SỚM | Mã thuộc giỏ và cân giảm khớp SQL; dừng AI, kiểm tra cân rồi gửi máy chủ.", flush=True)
                else:
                    print(f"EVENT {active_event_id} | GM65 ĐÚNG MÃ | "
                          "chờ cân xác nhận trạng thái sản phẩm, chưa gửi backend", flush=True)

        def remove_progress():
            observe_stable_weight()
            poll_scanner()
            current = coordinator.event
            if (current is not None and current.state == "observing" and
                    current.weight_direction == "remove" and current.early_scan and
                    hardware_guard(current) is None and
                    coordinator.consume_early_remove_scan(time.monotonic())):
                cart_stop.set()
                print(f"EVENT {active_event_id} | GM65 REMOVE SỚM | Mã đã quét và cân giảm khớp SQL; dừng AI.", flush=True)
            return current is not None and current.state != "observing"

        def direct_scan_post_is_safe():
            """REMOVE quet som van phai kiem lai ToF/can/camera sau GET."""
            nonlocal ready_decision, ready_session, last_submit_retry
            current = coordinator.event
            if current is None or not current.immediate_remove_scan:
                return True
            reason = hardware_guard(current, coordinator.catalog.get(current.scan_decision.barcode))
            if reason is None:
                return True
            coordinator.recheck_scan_placement()
            ready_decision = ready_session = None
            last_submit_retry = float("-inf")
            if reason != "weight_unstable_or_stale_during_ai":
                current.immediate_remove_scan = False
                current.pending_scan = ("remove", None, reason)
                current.scan_decision = None
                current.scan_at = None
                current.state = "pending_scan"
                coordinator.notice = "scan_required:" + reason
            print(f"EVENT {active_event_id} | CẢNH BÁO | {reason}; chưa gửi xóa bằng GM65", flush=True)
            return False

        def log_product_weight_rejection():
            detail = coordinator.notice_detail
            if isinstance(detail, dict) and "delta_weight_g" in detail:
                product = coordinator.catalog.get(detail["barcode"], {})
                print(f"EVENT {active_event_id} | SQL WEIGHT REJECT | "
                      f"barcode {detail['barcode']} | delta {detail['delta_weight_g']}g | "
                      f"expected {product.get('expected_weight_g')}g | "
                      f"tolerance {product.get('weight_tolerance_g')}g | "
                      f"{detail['reason']}", flush=True)

        def log_cart_geometry(views, reason):
            if "clipped_cart_item" not in reason or len(views) != 2:
                return
            labels = tuple(clipped_cart_labels(view) for view in views)
            if labels == event_timing.get("cart_geometry_report"):
                return
            event_timing["cart_geometry_report"] = labels
            names = [", ".join(product_name(label, backend.catalog) for label in row)
                     or "không có" for row in labels]
            print(f"EVENT {active_event_id} | CAM0 GEOMETRY | "
                  f"Món sát mép ảnh trước: {names[0]}; ảnh sau: {names[1]}", flush=True)

        def infer_gate(packet):
            nonlocal gate_ai_count
            detections = gate_detection_cache.get(packet.sequence)
            if detections is None:
                inference_started = time.monotonic()
                detections = gate_detector.detect(packet.frame, gate_detector.size, .4)
                inference_seconds = time.monotonic() - inference_started
                gate_detection_cache[packet.sequence] = detections
                if single_gate_observation(packet, detections, args.hand_conf,
                                           args.gate_conf, args.hand_gap_fraction):
                    qualified_gate_packets.append(packet)
                if len(gate_detection_cache) > 160:
                    for sequence in sorted(gate_detection_cache)[:-100]:
                        del gate_detection_cache[sequence]
                gate_ai_count += 1
                if event_timing:
                    event_timing["cam2_ai_count"] = event_timing.get("cam2_ai_count", 0) + 1
                    event_timing["cam2_ai_seconds"] = (
                        event_timing.get("cam2_ai_seconds", 0.0) + inference_seconds)
                if preview:
                    preview.gate_sample(packet, detections)
            elif event_timing:
                event_timing["cam2_cache_hits"] = event_timing.get("cam2_cache_hits", 0) + 1
            return detections

        def observe_stable_weight():
            current = coordinator.event
            if (scale is None or current is None or current.state != "observing"
                    or current.clear_at is None or current.weight_direction is not None
                    or weight_baseline is None):
                return
            stamp = time.monotonic()
            result = scale.tracker.after(current.clear_at, weight_baseline, stamp)
            if result is not None and coordinator.weight_observation(
                    current.clear_at, result.direction, result.delta_g,
                    result.before_raw, result.after_raw):
                event_timing["weight_stable"] = stamp
                print(f"EVENT {active_event_id} | HX711 AFTER: "
                      f"{result.after_raw:.0f} raw | delta {result.delta_g:+.1f} g | "
                      f"{result.direction} | spread {result.spread_g:.1f} g | "
                      f"clock_faults={scale.clock_faults}", flush=True)

        def hardware_guard(current, product=None):
            if add_strategy is not None and current.weight_direction == "add" and product is not None:
                product = add_strategy.weight_product(product)
                if (ready_decision is not None and "sql_weight_5g" in ready_decision.evidence
                        and not add_strategy.proof_is_fresh(current, ready_decision, time.monotonic())):
                    return "stale_or_wrong_passage_frame"
            return validate_fusion_hardware(
                coordinator.event, current.event_id, current.clear_at,
                current.weight_direction, current.delta_weight_g, scale,
                weight_baseline, tof, bursts, pending_bursts,
                (cart_camera, gate_camera), camera_restarts,
                args.weight_stable_spread_g, product,
                lambda fresh: coordinator.weight_observation(current.clear_at,
                    fresh.direction, fresh.delta_g, fresh.before_raw, fresh.after_raw),
                require_product_weight=policy.require_product_weight)

        def log_weight_wait():
            stamp = time.monotonic()
            current = coordinator.event
            rows = scale.tracker.samples_since(current.clear_at, stamp)
            age = stamp - rows[-1].stamp if rows else None
            window = [row for row in rows if row.stamp >= rows[-1].stamp - .55] if rows else ()
            span = window[-1].stamp - window[0].stamp if window else 0.
            spread = ((max(row.raw for row in window) - min(row.raw for row in window)) /
                      abs(scale.tracker.factor) if window else 0.)
            print(f"EVENT {active_event_id} | HX711 WAIT | age={age} | "
                  f"samples={len(window)} | span={span:.3f}s | spread={spread:.2f}g | "
                  f"clock_faults={scale.clock_faults} | "
                  f"ready_timeouts={getattr(scale, 'ready_timeouts', 0)} | "
                  f"adc_resets={getattr(scale, 'adc_resets', 0)} | "
                  f"reader_error={scale.last_error}", flush=True)

        def fast_post_failure(reason, decision):
            nonlocal ready_decision, ready_session, blocked, last_submit_retry
            current = coordinator.event
            stamp = time.monotonic()
            if (reason == "weight_unstable_or_stale_during_ai" and
                    (fast_add_proof_is_fresh(current, decision, stamp) or
                     (add_strategy is not None and add_strategy.proof_is_fresh(current, decision, stamp)))):
                # Khong bo anh dung chi vi mot khoang hut mau HX711 trong luc GET.
                # Khong POST, khong infer them; moi vong van kiem can/ToF/camera/phien.
                event_timing.setdefault("post_weight_wait_started", stamp)
                if not event_timing.get("post_weight_wait_logged"):
                    event_timing["post_weight_wait_logged"] = True
                    print(f"EVENT {active_event_id} | FAST ADD WAIT WEIGHT | "
                          "giữ bằng chứng AI còn mới; chờ cân ổn định, chưa gửi", flush=True)
                    log_weight_wait()
                last_submit_retry = float("-inf")
                return
            if current is not None and current.event_id == decision.event_id:
                current.state = "observing"
                current.baseline_valid = False
                current.post = None
                current.post_final = False
                current.weight_direction = None
            ready_decision = ready_session = None
            blocked = False
            print(f"EVENT {active_event_id} | FAST ADD RECHECK | {reason}; dùng buffer", flush=True)

        def fusion_post_failure(reason, decision):
            nonlocal ready_decision, ready_session, blocked, last_submit_retry, post_sampled_clear
            current = coordinator.event
            stamp = time.monotonic()
            started = event_timing.get("decision_created", stamp)
            if (reason == "weight_unstable_or_stale_during_ai" and
                    fusion_decision_can_wait(current, decision, started, stamp)):
                if "fusion_weight_wait_started" not in event_timing:
                    event_timing["fusion_weight_wait_started"] = stamp
                    print(f"EVENT {active_event_id} | FUSION WAIT WEIGHT | "
                          "giữ kết quả AI; chờ cân ổn định mới, chưa gửi", flush=True)
                    log_weight_wait()
                last_submit_retry = float("-inf")
                return
            if current is not None and current.event_id == decision.event_id:
                current.state = "observing"
                current.weight_direction = None
                current.post = None
                current.post_final = current.post_exhausted = False
            post_sampled_clear = None
            ready_decision = ready_session = None
            blocked = False
            event_timing.pop("fusion_weight_wait_started", None)
            print(f"EVENT {active_event_id} | FUSION RECHECK | {reason}; dùng buffer", flush=True)

        def try_early_decision():
            nonlocal ready_decision, ready_session, fast_post_guard, last_submit_retry, cart_ai_count
            current = coordinator.event
            if (not blocked and ready_decision is None and current is not None and
                    current.state == "observing" and remove_progress()):
                return True
            if (blocked or ready_decision is not None or current is None
                    or current.state != "observing" or current.clear_at is None
                    or current.weight_direction not in ("add", "remove")
                    or any(row[0] == "edge" for row in pending_bursts)):
                return False
            decision = None
            if current.weight_direction == "add" and add_strategy is not None:
                stamp = time.monotonic()
                raw_enter = event_timing["tof_enter_raw"]
                gates = list(gate_camera.window(raw_enter - .35, current.clear_at + .45))
                gates.extend(p for p, _ in live_gate_frames)
                gates.extend(qualified_gate_packets)
                decision, reason = add_strategy.decide(coordinator, basket, fast_before_packet,
                    cart_camera.window(current.clear_at + .01, stamp), gates,
                    gate_detection_cache, raw_enter,
                    event_timing.get("tof_clear_raw", current.clear_at), args.hand_conf,
                    args.hand_gap_fraction, lambda: hardware_guard(current), stamp)
                event_timing["two_of_three_reason"] = reason
            elif (current.weight_direction == "add" and not args.no_fast_add
                    and event_timing.get("single_passage", False)
                    and fast_add_attempted == (current.event_id, current.clear_at)
                    and live_cart_preparation.future is None
                    and (prefetch_future is None or prefetch_future.done())):
                stamp = time.monotonic()
                retry_reasons = []
                def report_fast_retry(reason):
                    retry_reasons.append(reason)
                    if reason != event_timing.get("fast_retry_reason"):
                        event_timing["fast_retry_reason"] = reason
                        print(f"EVENT {active_event_id} | FAST ADD RETRY | {reason}", flush=True)
                decision = retry_cached_fast_add(
                    coordinator, basket, fast_before_packet,
                    cart_camera.window(current.clear_at + .01, stamp),
                    qualified_gate_packets, gate_detection_cache,
                    event_timing["tof_enter_raw"],
                    event_timing.get("tof_clear_raw", current.clear_at),
                    args.hand_conf, args.hand_gap_fraction,
                    lambda: hardware_guard(current), stamp, report=report_fast_retry)
                # Neu CAM2 tot den muon, cap nhat mot AFTER thay vi bo lo duong nhanh.
                refresh_key = (current.event_id, current.clear_at)
                if (decision is None and retry_reasons and retry_reasons[-1] in (
                        "after_frame_not_cached_or_stale", "after:hand_or_clipped_cart_item",
                        "after:cart_hand_present", "after:clipped_cart_item",
                        "before:clipped_cart_item",
                        "weak_or_different_identity")
                        and cart_future is None
                        and qualified_gate_packets
                        and event_timing.get("fast_refresh_attempted") != refresh_key
                        and not interrupt_requested()):
                    decision, reason, view = refresh_fast_add_after(
                        coordinator, basket, fast_before_packet, qualified_gate_packets,
                        gate_detection_cache, event_timing["tof_enter_raw"],
                        event_timing.get("tof_clear_raw", current.clear_at), args.hand_conf,
                        args.hand_gap_fraction, lambda: cart_camera.snapshot()[0],
                        lambda: hardware_guard(current), executor=cart_executor)
                    if view is not None:
                        event_timing["fast_refresh_attempted"] = refresh_key
                        event_timing["cam0_fast_refresh"] = view.completed_at
                        cart_ai_count += view.used
                        event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + view.used
                        if preview:
                            for packet, rows in view.samples:
                                preview.cart_sample(packet, rows)
                        print(f"EVENT {active_event_id} | FAST ADD REFRESH | {reason} | "
                              f"CAM0 new AI {view.used}", flush=True)
            elif current.weight_direction == "remove" and current.exit_processed:
                if hardware_guard(current) is None:
                    decision = probe_fusion_decision(coordinator, time.monotonic())
            if decision is None:
                return False
            ready_decision, ready_session = decision, backend.session
            cart_stop.set()
            if "single_cart_before_after" in decision.evidence or (add_strategy is not None and decision.action == "add"):
                fast_post_guard = lambda: hardware_guard(current,
                    coordinator.catalog.get(decision.barcode))
            last_submit_retry = float("-inf")
            event_timing["decision_created"] = time.monotonic()
            event_timing["early_decision"] = True
            print(f"EVENT {active_event_id} | EARLY {decision.action.upper()} | "
                  f"{product_name(decision.label, backend.catalog)} | "
                  f"{decision.evidence if add_strategy is not None and decision.action == 'add' else 'đủ bằng chứng hiện tại; dừng AI bổ sung'}", flush=True)
            return True

        def log_decision_latency(action, decision_at, backend_at=None):
            if "tof_clear_confirmed" not in event_timing:
                return
            clear_at = event_timing["tof_clear_confirmed"]
            parts = [f"CLEAR->decision {decision_at - clear_at:.3f}s"]
            if "weight_stable" in event_timing:
                parts.append(f"CLEAR->weight_stable {event_timing['weight_stable'] - clear_at:.3f}s")
            if backend_at is not None:
                parts.append(f"CLEAR->backend {backend_at - clear_at:.3f}s")
            started = event_timing.get("interaction_start")
            if started is not None:
                parts.append(f"ENTER->decision {decision_at - started:.3f}s")
            for key in ("interaction_start", "tof_clear_raw",
                        "weight_stable", "cam0_before_prefetched", "cam0_prepare_started",
                        "cam0_prepare_done", "cam0_fast_refresh", "cam0_live_after", "cam2_candidate_first_seen",
                        "cam2_exit_analysis_done", "cam2_clear_analysis_done",
                        "cam2_buffer_done",
                        "cam0_post_attempt_start", "cam0_post_stable"):
                stamp = event_timing.get(key)
                if stamp is not None:
                    parts.append(f"{key} {stamp - clear_at:+.3f}s")
            parts.extend((f"CAM0 {cart_fps:.1f}fps",
                          f"CAM2 {gate_fps:.1f}fps",
                          f"CAM2 clip {event_timing.get('cam2_exit_captured', 0)} frame",
                          f"CAM2 clip AI {event_timing.get('cam2_exit_analyzed', 0)} frame",
                          f"CAM2 exit deferred/skipped "
                          f"{event_timing.get('cam2_exit_skipped', 0)} clip",
                          f"CAM2 khớp {event_timing.get('cam2_match_frames', 0)} frame",
                          f"CAM2 buffer extra AI {event_timing.get('cam2_buffer_calls', 0)}",
                          f"AI0 {basket.inference_calls - event_timing.get('cam0_calls_start', basket.inference_calls)}",
                          f"AI0 cached {basket.cache_hits - event_timing.get('cam0_cache_start', basket.cache_hits)}",
                          f"AI0 time {basket.inference_seconds - event_timing.get('cam0_seconds_start', basket.inference_seconds):.3f}s",
                          f"AI2 {event_timing.get('cam2_ai_count', 0)}",
                          f"AI2 cached {event_timing.get('cam2_cache_hits', 0)}",
                          f"AI2 time {event_timing.get('cam2_ai_seconds', 0.0):.3f}s"))
            if "post_weight_wait_seconds" in event_timing:
                parts.append(f"POST weight wait {event_timing['post_weight_wait_seconds']:.3f}s")
            for key in ("backend_preflight_seconds", "backend_post_seconds"):
                if key in event_timing:
                    parts.append(f"{key} {event_timing[key]:.3f}s")
            print(f"EVENT {active_event_id} | {action.upper()} LATENCY | " +
                  " | ".join(parts), flush=True)

        print(f"ONLINE {'V3' if inference_runtime is not None else 'V2'} | "
              f"session {backend.session} | cart {describe_cart(backend.cart)}", flush=True)
        if session_zero is not None and session_zero.session is not None and not zero_wait:
            print("PHIÊN | Giỏ trống; cân ở 0 g ±10 g, sẵn sàng mua hàng.", flush=True)
        print("SESSION POLICY | " + (f"fixed session {backend.fixed_session}" if
              backend.fixed_session else "follow frontend active every 1s; verify before POST"),
              flush=True)
        print(f"POLICY | ADD CAM0 >= {args.cart_conf:.2f} | "
              f"REMOVE CAM2 >= {args.gate_conf:.2f} + backend lock | "
              f"exit {args.remove_exit_window:.2f}s | "
              f"weight {'HX711 direction' if scale else 'vision only'} | "
              f"parallel ADD AI {'on' if parallel_add else 'off'} | "
              f"clean ADD CLEAR screen {args.add_clear_check_frames} frames | "
              f"single-frame ADD + SQL {'on' if scale and not args.no_fast_add else 'off'}", flush=True)
        if scale is not None and not args.no_fast_add:
            if add_strategy is not None:
                print("ADD 2/3 | THỬ NGHIỆM: cân ổn định khớp SQL ±5 g + một ảnh CAM0 hoặc CAM2; REMOVE giữ nguyên", flush=True)
            else:
                print(f"LIVE ADD CONFIG | fresh CAM0 AFTER + stable SQL weight | "
                  f"{'on' if not args.no_fast_cart_weight else 'off'} | <=3 distinct frames / 1.25s soft budget | "
                  "CAM2 miss allowed; overlapping SQL needs second CAM0; contradictory identity blocked", flush=True)
            print(f"FAST ADD CONFIG | CAM0 parallel={parallel_add} | "
                  f"CAM2 <= {args.fast_gate_frames} candidates / {args.fast_gate_seconds:g}s soft budget | "
                  "adaptive next frame; stop at first qualified frame; edge buffer -0.35s/+0.45s", flush=True)
            print(f"ADD PREFETCH | {'on' if parallel_add and not args.no_add_prefetch else 'off'} | "
                  "frozen CAM0 BEFORE + <=3 spaced CAM2 frames / 1.25s during ENTER; reuse fresh AFTER", flush=True)
        print(f"HTTP | keepalive={'on' if backend.transport else 'custom transport'} | "
              "verify frontend session before POST", flush=True)
        print("s=cart; C=hủy giao dịch lỗi và mở khóa; q=quit (giữ phiên); Ctrl+C=reset giỏ + mở khóa GM65", flush=True)
        print("GM65 POLICY | lock until valid barcode + stable placement within 10g "
              "+ ToF CLEAR + backend acknowledgement; no timeout", flush=True)
        if scale is not None:
            invalid_weights = {barcode: product_weight_check(
                product, "add", product.get("expected_weight_g"), required=True)
                for barcode, product in backend.catalog.items()}
            invalid_weights = {code: reason for code, reason in invalid_weights.items() if reason}
            print(f"SQL WEIGHT | {len(backend.catalog) - len(invalid_weights)}/"
                  f"{len(backend.catalog)} products configured | "
                  f"strict={policy.require_product_weight} | refresh "
                  f"{args.catalog_refresh_seconds:g}s in background", flush=True)
            if invalid_weights:
                print(f"SQL WEIGHT CONFIG REQUIRED | {invalid_weights}", flush=True)
        if not args.no_adaptive_gate:
            print(f"CAM2 BUFFER | whole passage | max {args.gate_buffer_frames} frames/"
                  f"{args.gate_buffer_mb} MiB per clip | tail "
                  f"{args.gate_tail_seconds:.2f}-{args.gate_tail_max_seconds:.2f}s | "
                  f"extra AI <= {args.gate_adaptive_max_inferences} calls | "
                  f"time budget {args.gate_adaptive_max_seconds:.2f}s per event", flush=True)
        with TerminalKeys() as keys:
            terminal_keys = keys
            while True:
                now = time.monotonic()
                if scale is not None:
                    signal_ok = scale.tracker.healthy(now)
                    if signal_ok != scale_signal_ok:
                        scale_signal_ok = signal_ok
                        if signal_ok:
                            print("HX711 RESTORED | Đã có mẫu cân mới; chờ cân ổn định.", flush=True)
                        else:
                            print(f"HX711 LOST | Chưa có mẫu cân mới; đang thử phục hồi ADC. "
                                  f"reader_error={scale.last_error}", flush=True)
                prepared = live_cart_preparation.take(coordinator.event,
                    (cart_camera.restarts(), gate_camera.restarts()), now)
                if prepared is not None:
                    packet, view = prepared
                    event_timing["prepared_live_packet"] = packet
                    event_timing["cam0_prepare_done"] = view.completed_at
                    cart_ai_count += view.used
                    event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + view.used
                    if preview:
                        for p, rows in view.samples:
                            preview.cart_sample(p, rows)
                    print(f"EVENT {active_event_id} | CAM0 PREPARE | "
                          f"đã phân tích ảnh trong lúc chờ cân; AI mới {view.used}", flush=True)
                if prefetch_future is not None and prefetch_future.done():
                    view = prefetch_future.result()
                    prefetch_future = None
                    cart_ai_count += view.used
                    current = coordinator.event
                    if current and current.event_id == prefetch_event_id:
                        event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + view.used
                        event_timing["cam0_before_prefetched"] = view.completed_at
                        if preview:
                            for packet, detections in view.samples:
                                preview.cart_sample(packet, detections)
                cart_packet, cart_fps, cart_error = cart_camera.snapshot()
                gate_packet, gate_fps, gate_error = gate_camera.snapshot()
                distance, tof_error = tof.snapshot()
                if inference_runtime is not None:
                    for source, packet, rows in inference_runtime.drain():
                        if preview:
                            if source == "cart":
                                preview.cart_sample(packet, rows)
                            else:
                                preview.gate_sample(packet, rows)
                        event = coordinator.event
                        if (source == "gate" and not blocked and event is not None
                                and event.state == "observing"
                                and event.started - .35 <= packet.stamp
                                and (event.clear_at is None or packet.stamp <= event.clear_at + .45)
                                and time.monotonic() - packet.stamp <= 2.
                                and packet.sequence not in gate_detection_cache):
                            gate_detection_cache[packet.sequence] = rows
                            if len(gate_detection_cache) > 160:
                                for sequence in sorted(gate_detection_cache)[:-100]:
                                    del gate_detection_cache[sequence]
                            live_gate_frames.append((packet, rows))
                            for label, confidence, _ in rows:
                                if label.casefold() != "tay":
                                    coordinator.gate_hint(packet.stamp, label, confidence)
                            record_gate_evidence(coordinator, packet, rows, args.hand_conf,
                                                 args.gate_conf, handheld_only=True,
                                                 hand_gap_fraction=args.hand_gap_fraction)
                if tof_error or bursts.error:
                    raise RuntimeError(tof_error or bursts.error)
                current_restarts = (cart_camera.restarts(), gate_camera.restarts())
                restarted = current_restarts != camera_restarts
                camera_restarts = current_restarts
                camera_problem = (cart_error or gate_error or
                                  ("cart camera waiting for frames" if cart_packet is None else None) or
                                  ("gate camera waiting for frames" if gate_packet is None else None) or
                                  ("camera capture restarted" if restarted else None))
                if coordinator.scan_locked:
                    anomaly.lock(backend.session, coordinator.event.event_id,
                                 coordinator.notice or "scan_required")
                anomaly.poll(now)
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
                                                  pending_payload["barcode"], response,
                                                  source=("GM65" if pending_payload.get(
                                                      "verification_mode") == "barcode_only"
                                                      else "AI"))
                            blocked = False
                        except Exception as exc:
                            if str(exc) != last_error:
                                print(f"BACKEND PENDING | {exc} | no new transactions", flush=True)
                                last_error = str(exc)
                # Luon theo session active cua frontend, ke ca dang cho GM65.
                # Payload da gui chua co ACK van phai retry dung session cu.
                if not backend.store.get() and session_executor is not None:
                    if session_poll_future is not None and session_poll_future.done():
                        try:
                            active_session = session_poll_future.result()["id"]
                            if backend.poll_session(active_session):
                                reset_frontend_observations()
                            blocked = False
                        except Exception as exc:
                            blocked = True
                            if str(exc) != last_error:
                                print(f"SESSION UNAVAILABLE | {exc} | cart paused",
                                      flush=True)
                                last_error = str(exc)
                        finally:
                            session_poll_future = None
                            last_session_poll = time.monotonic()
                    if (session_poll_future is None and
                            now - last_session_poll >= 1.0):
                        last_session_poll = now
                        session_poll_future = session_executor.submit(
                            backend.request, backend.base, "GET",
                            "/api/v1/sessions/active")
                if pending_terminal_action is not None:
                    key, key_stamp = pending_terminal_action
                    pending_terminal_action = None
                else:
                    key, key_stamp = keys.read()
                key = key.lower() if isinstance(key, str) else key
                if key == "q" or gui_quit:
                    break
                if key == "c":
                    cancel_locked_transaction()
                    continue
                if key == "s":
                    print("CART | " + describe_cart(backend.cart), flush=True)
                if zero_wait:
                    # Van poll session va xu ly q/Ctrl+C; khong doc ma GM65 hay AI.
                    zero_ready = session_zero.check(scale.tracker, time.monotonic(), tof.is_clear())
                    if not zero_ready:
                        anomaly.lock(backend.session, "zero:" + str(backend.session), "session_zero_required")
                        zero_alert = True
                        status = session_zero.status
                    else:
                        if zero_alert:
                            anomaly.unlock()
                        desired = anomaly.desired
                        clear_ack = (desired is None or (not desired[2] and
                                     anomaly.acknowledged == anomaly.revision))
                        status = "ready" if clear_ack else "waiting_frontend"
                    anomaly.poll()
                    if status != zero_status:
                        messages = {
                            "waiting_stable": "Chờ cân ổn định ở 0 g ±10 g; chưa cho mua.",
                            "not_empty": f"Cân {(session_zero.weight_g or 0.):+.1f} g; cần về 0 g ±10 g. Hãy lấy hết hàng khỏi giỏ.",
                            "waiting_clear": "Cân đã về 0 g; hãy bỏ tay khỏi vùng ToF.",
                            "waiting_frontend": "Giỏ đã trống; chờ ứng dụng xác nhận mở khóa.",
                            "ready": "Cân đã về 0 g ±10 g; sẵn sàng mua hàng.",
                        }
                        print("PHIÊN | " + messages[status], flush=True)
                        zero_status = status
                    pending_bursts.clear()
                    deferred_gate_bursts.clear()
                    deferred_exit_bursts.clear()
                    frozen_baselines.clear()
                    frozen_weight_baselines.clear()
                    bursts.drain()
                    bursts.reset_interaction_buffer()
                    if status != "ready":
                        if preview:
                            preview.show(cart_packet, cart_fps, gate_packet, gate_fps,
                                         "Vui lòng dọn giỏ; chờ cân 0 g ±10 g", now)
                            interrupt_requested()
                        time.sleep(.01)
                        continue
                    zero_wait, zero_alert = False, False
                    last_weight_clear = time.monotonic()
                    scale.tracker.last_settled = None
                    scanner.begin_transaction()
                    continue
                if manual_unlock_wait:
                    desired = anomaly.desired
                    clear_ack = (desired is None or (not desired[2] and
                                 anomaly.acknowledged == anomaly.revision))
                    ai_running = (live_cart_preparation.future is not None or
                                  prefetch_future is not None or
                                  cart_future is not None and not cart_future.done())
                    if not clear_ack or not tof.is_clear() or ai_running:
                        time.sleep(.01)
                        continue
                    if cart_future is not None:
                        cart_future.result()  # Thu hoi, khong ap bang chung da huy.
                        cart_future = None
                    basket.detection_cache.clear()
                    manual_unlock_wait = False
                    print("ĐIỀU KHIỂN | Đã mở khóa; sẵn sàng nhận giao dịch mới.", flush=True)
                # Khong them HTTP vao duong AI. Chi ap dung catalog moi khi
                # khong quan sat giao dich/khong co payload da gui cho ACK.
                event = coordinator.event
                catalog_safe = (ready_decision is None and not backend.store.get() and
                                (event is None or event.state in
                                 ("pending_scan", "await_scan_placement")))
                if catalog_safe and catalog_future is not None and catalog_future.done():
                    try:
                        catalog = catalog_future.result()
                        if catalog_session == backend.session:
                            changed = catalog != backend.catalog
                            backend.catalog = catalog
                            coordinator.catalog = catalog.copy()
                            if preview:
                                preview.catalog = catalog
                            if changed:
                                print("CATALOG UPDATED | barcode/classes/SQL weights synchronized",
                                      flush=True)
                        last_catalog_error = None
                    except Exception as exc:
                        if str(exc) != last_catalog_error:
                            print(f"CATALOG UNAVAILABLE | {exc}; keep last catalog, "
                                  "backend still validates at POST", flush=True)
                            last_catalog_error = str(exc)
                    finally:
                        catalog_future = None
                        last_catalog_refresh = time.monotonic()
                if (catalog_safe and catalog_future is None and
                        now - last_catalog_refresh >= args.catalog_refresh_seconds):
                    catalog_session = backend.session
                    last_catalog_refresh = now
                    catalog_future = catalog_executor.submit(backend.fetch_catalog)
                # GM65 van doc khi camera mat ket noi. Can/ToF/camera tiep tuc
                # doc nen, nhung khong AI hay nhan giao dich moi trong luc khoa.
                poll_scanner()
                remove_progress()
                event = coordinator.event
                if (scale is not None and event is not None and coordinator.scan_locked and
                        event.state in ("pending_scan", "await_scan_placement")):
                    placement_delta = scan_placement.check(
                        event, scale.tracker, time.monotonic(), tof.is_clear())
                    if placement_delta is not None:
                        decision = coordinator.scan_placement_confirmed(
                            event.event_id, placement_delta)
                        if decision is not None:
                            ready_decision, ready_session = decision, backend.session
                            last_submit_retry = float("-inf")
                            print(f"EVENT {active_event_id} | GM65 WEIGHT OK | "
                                  f"delta {placement_delta:+.1f}g; về mốc ±10g, ToF CLEAR",
                                  flush=True)
                        else:
                            log_product_weight_rejection()
                # Moi quyet dinh chi gui qua day. GET active truoc POST, retry
                # ca loi GET truoc khi payload duoc luu, khong bo roi await_backend.
                if (ready_decision is not None and not backend.store.get() and
                        time.monotonic() - last_submit_retry >= 2.0):
                    last_submit_retry = time.monotonic()
                    decision = ready_decision
                    is_fast_decision = ("single_cart_before_after" in decision.evidence or
                                        add_strategy is not None and "sql_weight_5g" in decision.evidence)
                    def proof_fresh():
                        stamp = time.monotonic()
                        return (fast_add_proof_is_fresh(coordinator.event, decision, stamp) or
                                add_strategy is not None and add_strategy.proof_is_fresh(
                                    coordinator.event, decision, stamp))
                    try:
                        if decision.verification_mode == "barcode_only" and not direct_scan_post_is_safe():
                            continue
                        if is_fast_decision:
                            reason = ("camera_restarted_during_ai" if restarted else
                                      "camera_unavailable_during_ai" if camera_problem else
                                      "stale_or_wrong_passage_frame" if not proof_fresh() else
                                      fast_post_guard() if fast_post_guard else "missing_hardware_guard")
                            if reason:
                                fast_post_failure(reason, decision)
                                interrupt_requested()
                                time.sleep(.01)
                                continue
                        if (not is_fast_decision and
                                decision.verification_mode == "fusion" and scale is not None):
                            current = coordinator.event
                            reason = ("camera_restarted_during_ai" if restarted else
                                      "camera_unavailable_during_ai" if camera_problem else
                                      "stale_or_wrong_passage_frame" if
                                      "fusion_weight_wait_started" in event_timing and not
                                      fusion_decision_can_wait(current, decision,
                                          event_timing["decision_created"], time.monotonic()) else
                                      hardware_guard(current, coordinator.catalog.get(decision.barcode))
                                      if current is not None else "event_changed_during_ai")
                            if reason:
                                fusion_post_failure(reason, decision)
                                interrupt_requested()
                                time.sleep(.01)
                                continue
                        preflight_started = time.monotonic()
                        backend.require_frontend_session(ready_session)
                        event_timing["backend_preflight_seconds"] = time.monotonic() - preflight_started
                        # Ket qua poll cu khong duoc ghi de kiem tra moi hon nay.
                        if session_poll_future is not None:
                            session_poll_future.cancel()
                            session_poll_future = None
                        last_session_poll = time.monotonic()
                        if decision.verification_mode == "barcode_only" and not direct_scan_post_is_safe():
                            continue
                        if is_fast_decision:
                            reason = fast_post_guard() if fast_post_guard else "missing_hardware_guard"
                            if reason is None and not proof_fresh():
                                reason = "stale_or_wrong_passage_frame"
                            if reason:
                                fast_post_failure(reason, decision)
                                interrupt_requested()
                                time.sleep(.01)
                                continue
                            if "post_weight_wait_started" in event_timing:
                                event_timing["post_weight_wait_seconds"] = (
                                    time.monotonic() - event_timing["post_weight_wait_started"])
                        elif decision.verification_mode == "fusion" and scale is not None:
                            current = coordinator.event
                            reason = ("stale_or_wrong_passage_frame" if
                                      "fusion_weight_wait_started" in event_timing and not
                                      fusion_decision_can_wait(current, decision,
                                          event_timing["decision_created"], time.monotonic()) else
                                      hardware_guard(current, coordinator.catalog.get(decision.barcode))
                                      if current is not None else "event_changed_during_ai")
                            if reason:
                                fusion_post_failure(reason, decision)
                                interrupt_requested()
                                time.sleep(.01)
                                continue
                        # GET co the tre/mat mang: can phai VAN dung ngay truoc POST.
                        if (decision.verification_mode == "barcode_only" and
                                coordinator.recheck_scan_placement()):
                            delta = scan_placement.check(coordinator.event, scale.tracker,
                                                         time.monotonic(), tof.is_clear())
                            if delta is None:
                                ready_decision = ready_session = None
                                blocked = False
                                continue
                            decision = coordinator.scan_placement_confirmed(decision.event_id, delta)
                            if decision is None:
                                log_product_weight_rejection()
                                ready_decision = ready_session = None
                                blocked = False
                                continue
                        event_timing.setdefault("decision_created", time.monotonic())
                        post_started = time.monotonic()
                        result = backend.submit(decision)
                        event_timing["backend_post_seconds"] = time.monotonic() - post_started
                        if result["decision"] == "accepted":
                            coordinator.backend_accepted()
                        else:
                            coordinator.backend_rejected()
                        report_backend_result(decision.action, decision.barcode, result, backend)
                        if result["decision"] == "accepted":
                            log_decision_latency(decision.action,
                                                 event_timing["decision_created"], time.monotonic())
                        if preview:
                            preview.confirmed(decision.action, decision.barcode, result,
                                              source="GM65" if decision.verification_mode ==
                                              "barcode_only" else "AI")
                        ready_decision = ready_session = None
                        blocked = False
                    except FrontendSessionChanged as exc:
                        try:
                            backend.poll_session(exc.active_session)
                            reset_frontend_observations()
                            blocked = False
                        except Exception as sync_exc:
                            blocked = True
                            print(f"SESSION UNAVAILABLE | {sync_exc}; chưa gửi quyết định", flush=True)
                    except Exception as exc:
                        blocked = True
                        if backend.store.get():
                            ready_decision = ready_session = None
                        print(f"BACKEND PENDING | {exc}; giữ khóa, thử lại", flush=True)
                was_scan_held = scan_hold.active
                if scan_hold.update(coordinator.scan_locked, tof.is_clear(),
                                    time.monotonic()):
                    pending_bursts.clear()
                    deferred_gate_bursts.clear()
                    deferred_exit_bursts.clear()
                    frozen_baselines.clear()
                    frozen_weight_baselines.clear()
                    live_gate_frames.clear()
                    bursts.drain()
                    bursts.reset_interaction_buffer()
                    state = ("waiting GM65 - LOCKED" if coordinator.event and
                             coordinator.event.state == "pending_scan" else
                             scan_placement.status + " - LOCKED" if coordinator.event and
                             coordinator.event.state == "await_scan_placement" else
                             "waiting backend - LOCKED" if coordinator.scan_locked else
                             "waiting ToF CLEAR - LOCKED")
                    notice_key = (active_event_id, coordinator.notice, state)
                    if notice_key != last_notice_key:
                        print(f"EVENT {active_event_id} | GM65 LOCK | {state} | "
                              f"{coordinator.notice or 'transaction resolved'} | "
                              "không nhận giao dịch mới; chờ không giới hạn thời gian",
                              flush=True)
                        last_notice_key = notice_key
                    if preview:
                        preview.event_status = state
                    if args.show_ai:
                        preview.show(cart_packet, cart_fps, gate_packet, gate_fps,
                                     state, now)
                        if cv2.waitKey(1) & 255 == ord("q"):
                            break
                    time.sleep(.01)
                    continue
                if was_scan_held:
                    anomaly.unlock()
                    anomaly.poll()
                    # Bo ca burst dang cho va burst den tre co stamp truoc mo khoa.
                    pending_bursts.clear()
                    deferred_gate_bursts.clear()
                    deferred_exit_bursts.clear()
                    frozen_baselines.clear()
                    frozen_weight_baselines.clear()
                    gate_detection_cache.clear()
                    qualified_gate_packets.clear()
                    fast_before_packet = None
                    gate_recovery.reset()
                    scan_placement.reset()
                    bursts.drain()
                    bursts.reset_interaction_buffer()
                    if preview:
                        preview.event_status = ""
                    print("GM65 UNLOCK | backend đã trả lời, ToF CLEAR; "
                          "sẵn sàng cho giao dịch mới", flush=True)
                if camera_problem:
                    if not camera_paused:
                        cart_stop.set()
                        live_cart_preparation.reset()
                        camera_paused = True
                        coordinator.reset_for_session()
                        post_sampled_clear = None
                        post_attempts = 0
                        active_event_id = None
                        last_notice_key = None
                        gate_detection_cache = {}
                        qualified_gate_packets.clear()
                        fast_before_packet = None
                        live_gate_frames.clear()
                        event_timing.clear()
                        pending_bursts.clear()
                        deferred_gate_bursts.clear()
                        deferred_exit_bursts.clear()
                        frozen_baselines.clear()
                        frozen_weight_baselines.clear()
                        gate_recovery.reset()
                        bursts.reset_interaction_buffer()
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
                    qualified_gate_packets.clear()
                    fast_before_packet = None
                    if preview:
                        preview.event_status = ""
                # Both camera workers capture continuously; ToF freezes CAM2
                # exit frames before any inference can slow the main thread.
                pending_bursts.extend(bursts.drain())
                observe_stable_weight()
                if try_early_decision():
                    continue
                while pending_bursts:
                    if interrupt_requested():
                        break
                    kind, edge, stamp, payload = pending_bursts.popleft()
                    if blocked or not scan_hold.accepts(stamp):
                        continue
                    if defer_exit_for_add(kind, coordinator.event, stamp, scale,
                                          weight_baseline, time.monotonic()):
                        # HX711 will choose the direction shortly after CLEAR.
                        # Keep the frozen clip, but let ADD reach CAM0 before
                        # spending seconds on REMOVE-only CAM2 inference.
                        deferred_exit_bursts.append((kind, edge, stamp, payload))
                        continue
                    if kind == "baseline":
                        frozen_baselines[stamp] = payload
                        continue
                    if kind == "weight_baseline":
                        frozen_weight_baselines[stamp] = payload
                        continue
                    if kind == "edge":
                        if edge == "enter" and deferred_exit_bursts:
                            # Preserve evidence from an earlier CLEAR if the
                            # shopper crosses the rim again in one interaction.
                            pending_bursts.appendleft((kind, edge, stamp, payload))
                            pending_bursts.extendleft(
                                reversed([("exit_forced", old_edge, old_stamp, old_payload)
                                          for _, old_edge, old_stamp, old_payload
                                          in deferred_exit_bursts]))
                            deferred_exit_bursts.clear()
                            continue
                        new_event = edge == "enter" and coordinator.event is None
                        if new_event:
                            live_cart_preparation.reset()
                            gate_detection_cache = {}
                            qualified_gate_packets.clear()
                            live_gate_frames.clear()
                            event_timing.clear()
                            event_timing["interaction_start"] = stamp
                            event_timing["cam0_calls_start"] = basket.inference_calls
                            event_timing["cam0_cache_start"] = basket.cache_hits
                            event_timing["cam0_seconds_start"] = basket.inference_seconds
                            event_timing["single_passage"] = True
                            remove_schedule.begin_interaction()
                            deferred_gate_bursts.clear()
                            active_baseline_packets = frozen_baselines.pop(stamp, ())
                            fast_before_packet = (active_baseline_packets[-1]
                                                  if active_baseline_packets else None)
                            baseline_processed = False
                            frozen_weight = frozen_weight_baselines.pop(stamp, None)
                            event_timing["tof_enter_raw"] = (
                                frozen_weight[2] if frozen_weight is not None else stamp)
                            baseline_info = (frozen_weight[0] if frozen_weight is not None
                                             else scale.tracker.before_info(stamp, last_weight_clear)
                                             if scale is not None else None)
                            baseline_diagnostic = (frozen_weight[1] if frozen_weight is not None
                                                   else "no frozen HX711 baseline")
                            weight_baseline = (baseline_info[0]
                                               if baseline_info is not None else None)
                            if preview:
                                preview.begin_event()
                        else:
                            frozen_baselines.pop(stamp, None)
                            frozen_weight_baselines.pop(stamp, None)
                        accepted = coordinator.tof_edge(edge, stamp, None,
                                                         backend.cart_counts())
                        if accepted and edge == "enter" and not new_event:
                            event_timing["single_passage"] = False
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
                                if (parallel_add and not args.no_fast_add and
                                        not args.no_add_prefetch and weight_baseline is not None
                                        and active_baseline_packets and prefetch_future is None):
                                    # Anh da dong bang truoc RAW ENTER, khong phai anh
                                    # tay dang vao. Chi lam nong cache tren worker CAM0.
                                    prefetch_event_id = coordinator.event.event_id
                                    prefetch_future = cart_executor.submit(
                                        sample_single_cart_view, basket,
                                        active_baseline_packets[-1], args.hand_conf)
                                if scale is not None:
                                    if baseline_info is not None:
                                        baseline_text = (
                                            f"{weight_baseline:.0f} raw "
                                            f"(ổn định trước ENTER "
                                            f"{stamp - baseline_info[1]:.2f}s)")
                                    else:
                                        baseline_text = "không ổn định; sẽ không tự sửa giỏ"
                                    print(f"EVENT {active_event_id} | HX711 BEFORE: "
                                          f"{baseline_text}", flush=True)
                                    if weight_baseline is None:
                                        print(f"EVENT {active_event_id} | "
                                              "HX711 DIAGNOSTIC: "
                                              f"{baseline_diagnostic}; "
                                              f"reader_error={scale.last_error or 'none'}; "
                                              f"clock_faults={scale.clock_faults}",
                                              flush=True)
                                        if args.weight_trace_on_failure:
                                            print(f"EVENT {active_event_id} | HX711 TRACE: "
                                                  f"{scale.tracker.trace_before(stamp)}",
                                                  flush=True)
                                print(f"EVENT {active_event_id} | CAM0 trước: "
                                      f"đã lưu {len(active_baseline_packets)} frame; "
                                      f"BEFORE prefetch={'on' if prefetch_future is not None else 'off'}",
                                      flush=True)
                                print(f"EVENT {active_event_id} | GIỎ BACKEND ĐÃ KHÓA: "
                                      f"{describe_cart(backend.cart)}", flush=True)
                            if edge == "clear":
                                event_timing.pop("prepared_live_packet", None)
                                last_weight_clear = stamp
                                event_timing["tof_clear_confirmed"] = stamp
                                post_sampled_clear = None
                                post_attempts = 0
                                last_post_attempt = 0.0
                    elif kind in ("exit", "exit_forced", "exit_cached"):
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
                            max_missing=(0 if kind == "exit_cached" else
                                         min(args.remove_burst_frames, 5)),
                            min_hits=1 if scale is not None else 2,
                            on_progress=remove_progress, should_interrupt=interrupt_requested)
                        if interrupt_requested():
                            break
                        remember_exit_add_hints(
                            coordinator, packets, gate_detection_cache)
                        empty_hand_at = last_empty_hand_return(
                            packets, gate_detection_cache, args.hand_conf,
                            args.hand_gap_fraction)
                        if not coordinator.exit_observation(
                                stamp, {label: choice.supporting
                                        for label, choice in choices.items()}, ambiguous,
                                empty_hand_at=empty_hand_at, raw_clear_at=raw_clear_at):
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
                        observe_stable_weight()
                        if try_early_decision():
                            break
                    else:
                        if (coordinator.event is None or
                                stamp < coordinator.event.started or
                                coordinator.event.state != "observing"):
                            continue
                        current_event = coordinator.event
                        if (parallel_add and current_event.weight_direction == "add"
                                and current_event.clear_at is not None and (
                                    (cart_future is None and not current_event.post_final
                                     and not current_event.post_exhausted)
                                    or (cart_future is not None and
                                        (edge == "clear" or cart_future.done())))):
                            # Return to the main loop so the completed CAM0 future
                            # is consumed before spending seconds on ENTER/CLEAR AI.
                            deferred_gate_bursts.append((kind, edge, stamp, payload))
                            continue
                        if not gate_ai_ready(current_event):
                            deferred_gate_bursts.append((kind, edge, stamp, payload))
                            continue
                        limit = args.gate_burst_frames
                        screen_label = (clean_add_label(current_event, backend.catalog,
                                                        args.cart_conf)
                                        if edge == "clear" else None)
                        original_payload = payload
                        if screen_label is not None:
                            limit = min(limit, args.add_clear_check_frames)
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
                            if (interrupt_requested() or (
                                    parallel_add and cart_future is not None
                                    and cart_future.done() and current_event.weight_direction == "add")):
                                # Nhuong main de nhan CAM0, roi tiep tuc burst tu
                                # cache. CrossingEvidence dedupe theo stamp/label.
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
                            if try_early_decision():
                                break
                            if (screen_label is not None and
                                    (current_event.gate_ambiguous or any(
                                        label != screen_label and score >= args.gate_conf
                                        for label, score in raw_scores.items()))):
                                selected = {item.sequence for item in payload}
                                payload.extend(item for item in original_payload
                                               if item.sequence not in selected)
                                screen_label = None
                        if ready_decision is not None:
                            break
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
                        if edge == "clear":
                            event_timing["cam2_clear_analysis_done"] = time.monotonic()
                event = coordinator.event
                if (not blocked and event and event.state == "observing"
                        and (scale is None or
                             (not parallel_add and event.weight_direction == "add"))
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
                        and (scale is None or weight_baseline is None or (
                            parallel_add and not args.no_fast_add and not args.no_add_prefetch
                            and live_fast_gate_due(gate_packet, live_gate_frames,
                                gate_detection_cache, event_timing["tof_enter_raw"],
                                event_timing.get("cam2_prefetch_seconds", 0.)) and not any(
                                single_gate_observation(p, rows, args.hand_conf,
                                    args.gate_conf, args.hand_gap_fraction)
                                for p, rows in live_gate_frames)))
                        and gate_packet.sequence not in gate_detection_cache
                        and not interrupt_requested()
                        and remove_schedule.allow(time.monotonic(), gate_packet.stamp)):
                    prefetch_started = time.monotonic()
                    detections = infer_gate(gate_packet)
                    live_gate_frames.append((gate_packet, detections))
                    if scale is not None and weight_baseline is not None:
                        event_timing["cam2_prefetch_seconds"] = (
                            event_timing.get("cam2_prefetch_seconds", 0.)
                            + time.monotonic() - prefetch_started)
                        qualified = single_gate_observation(gate_packet, detections,
                            args.hand_conf, args.gate_conf, args.hand_gap_fraction)
                        print(f"EVENT {active_event_id} | CAM2 PREFETCH | "
                              f"{qualified.label if qualified else single_gate_failure(gate_packet, detections, args.hand_conf, args.gate_conf, args.hand_gap_fraction)} | "
                              f"{len(live_gate_frames)}/3 frames | "
                              f"AI {event_timing['cam2_prefetch_seconds']:.3f}s", flush=True)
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
                observe_stable_weight()
                if add_strategy is not None and try_early_decision():
                    continue
                # AI la cong viec chuan bi, khong can doi plateau. Huong tam
                # thoi chi sap lich; duong xac nhan ben duoi van can AFTER on dinh.
                event = coordinator.event
                if (parallel_add and not args.no_fast_add and not args.no_fast_cart_weight
                        and not args.no_add_prefetch and not blocked and cart_future is None
                        and event is not None and event.state == "observing"
                        and event.weight_direction is None and event.clear_at is not None
                        and event.enters == 1 and event_timing.get("single_passage", False)
                        and weight_baseline is not None and fast_before_packet is not None
                        and not pending_bursts and not interrupt_requested()
                        and scale.tracker.provisional_direction(
                            event.clear_at, weight_baseline, post_now) == "add"):
                    if live_cart_preparation.start(event, cart_camera.snapshot()[0],
                            camera_restarts, basket, cart_executor, args.hand_conf, post_now):
                        event_timing["cam0_prepare_started"] = post_now
                if live_cart_preparation.future is not None:
                    # Khong queue them CAM0/fallback sau mot invoke dang chay.
                    # Vong lap van doc ToF, session, camera, can va GM65.
                    time.sleep(.01)
                    continue
                # ADD ưu tiên ảnh LIVE sau cân tăng; không chạy consensus CAM0 3 ảnh.
                # BEFORE vẫn là một ảnh đã chốt trước ENTER để chống cộng món cũ.
                event = coordinator.event
                if (not args.no_fast_add and not args.no_fast_cart_weight
                        and scale is not None and not blocked and cart_future is None
                        and (prefetch_future is None or prefetch_future.done())
                        and event is not None and event.state == "observing"
                        and event.weight_direction == "add" and event.clear_at is not None
                        and event.enters == 1 and event_timing.get("single_passage", False)
                        and post_now - event.clear_at >= policy.settle_seconds
                        and fast_before_packet is not None and not pending_bursts
                        and not interrupt_requested()):
                    cached_after = (event_timing.get("live_weight_retry_packet") or
                                    event_timing.pop("prepared_live_packet", None))
                    if cached_after is not None and post_now - cached_after.stamp > 2.:
                        event_timing.pop("live_weight_retry_packet", None)
                        cached_after = None
                    live_after = cached_after or cart_camera.snapshot()[0]
                    tried = event_timing.setdefault("live_add_frames", set())
                    live_started = event_timing.get("live_add_started", post_now)
                    if (live_after is not None and live_after.stamp > event.clear_at
                            and (cached_after is not None or (live_after.sequence, live_after.stamp) not in tried)
                            and (event.cart_weight_proof is None or
                                 cached_after is not None or live_after.stamp - event.cart_weight_proof.stamp >= .12)
                            and (cached_after is not None or
                                 (len(tried) < 3 and post_now - live_started < 1.25))):
                        event_timing.setdefault("live_add_started", post_now)
                        raw_enter = event_timing["tof_enter_raw"]
                        raw_clear = event_timing.get("tof_clear_raw", event.clear_at)
                        gates = list(gate_camera.window(raw_enter - .35, event.clear_at + .45))
                        gates.extend(p for p, _ in live_gate_frames)
                        gates.extend(qualified_gate_packets)
                        decision, reason, views = attempt_live_cart_add(
                            coordinator, basket, fast_before_packet, live_after,
                            gates, gate_detection_cache, raw_enter, raw_clear,
                            args.hand_conf, args.hand_gap_fraction,
                            lambda: hardware_guard(event), executor=cart_executor,
                            cached_after=cached_after is not None, add_strategy=add_strategy)
                        event_timing["live_add_reason"] = reason
                        log_cart_geometry(views, reason)
                        if views:
                            tried.add((live_after.sequence, live_after.stamp))
                            used = sum(view.used for view in views)
                            cart_ai_count += used
                            event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + used
                            event_timing["cam0_live_after"] = views[-1].completed_at
                            if preview:
                                for view in views:
                                    for p, rows in view.samples:
                                        preview.cart_sample(p, rows)
                            print(f"EVENT {active_event_id} | LIVE ADD | {reason} | CAM0 new AI {used}", flush=True)
                        if (reason == "weight_unstable_or_stale_during_ai" and
                                time.monotonic() - live_after.stamp <= 2.):
                            event_timing["live_weight_retry_packet"] = live_after
                            if not event_timing.get("live_weight_wait_logged"):
                                event_timing["live_weight_wait_logged"] = True
                                print(f"EVENT {active_event_id} | FAST ADD WAIT WEIGHT | "
                                      "chờ cân ổn định; dùng lại ảnh AI còn mới", flush=True)
                                log_weight_wait()
                            # Cache duoc giu, gio chua doi. Vong tiep theo van kiem phien/phan cung.
                            interrupt_requested()
                            time.sleep(.01)
                            continue
                        event_timing.pop("live_weight_retry_packet", None)
                        if decision is not None:
                            cart_stop.set()
                            ready_decision, ready_session = decision, backend.session
                            # Capture this event object, not the next loop's event variable.
                            fast_post_guard = lambda current=event, barcode=decision.barcode: hardware_guard(
                                current, coordinator.catalog.get(barcode))
                            last_submit_retry = float("-inf")
                            event_timing["decision_created"] = time.monotonic()
                            print(f"EVENT {active_event_id} | EARLY ADD | "
                                  f"{backend.catalog[decision.barcode]['name']} | "
                                  f"{decision.evidence if add_strategy is not None else 'CAM0 + CAM2 + SQL' if 'single_gate' in decision.evidence else 'CAM0 + SQL'}", flush=True)
                            continue
                        if views and reason in ("hand_or_clipped_cart_item", "cart_hand_present",
                                                "clipped_cart_item",
                                                "weak_or_different_identity", "waiting_cart_confirmation",
                                                "waiting_distinct_cart_frame") and len(tried) < 3:
                            # Chờ ảnh live tiếp theo; vẫn quay qua session, ToF và cân.
                            continue
                    if (tried and len(tried) < 3 and post_now - live_started < 1.25
                            and event_timing.get("live_add_reason") in (
                                "hand_or_clipped_cart_item", "cart_hand_present",
                                "clipped_cart_item",
                                "weak_or_different_identity", "waiting_cart_confirmation",
                                "waiting_distinct_cart_frame")):
                        # Cùng sequence thì chờ capture kế tiếp, không infer lặp ảnh.
                        continue
                # Duong ADD nhanh chay TRUOC khi submit worker 3 BEFORE + 3 AFTER.
                # Mot lan thu cho moi CLEAR; khong du bang chung thi dung buffer cu.
                if (not args.no_fast_add and scale is not None and not blocked
                        and cart_future is None and event is not None
                        and event.state == "observing" and event.weight_direction == "add"
                        and event.clear_at is not None and event.enters == 1
                        and event_timing.get("single_passage", False)
                        and post_now - event.clear_at >= policy.settle_seconds
                        and fast_add_attempted != (event.event_id, event.clear_at)
                        and active_baseline_packets and not pending_bursts):
                    fast_add_attempted = (event.event_id, event.clear_at)
                    raw_enter = event_timing["tof_enter_raw"]
                    raw_clear = event_timing.get("tof_clear_raw", event.clear_at)
                    gate_packets = list(gate_camera.window(raw_enter - .35,
                                                           min(post_now, event.clear_at + .45)))
                    # Giu tham chieu anh live trong event, ke ca ring 3s da loai anh.
                    gate_packets.extend(packet for packet, _ in live_gate_frames)
                    preferred_gate_packets = []
                    for _, _, stamp, payload in deferred_exit_bursts:
                        if stamp == event.clear_at:
                            exit_packets, raw_clear = payload
                            gate_packets.extend(exit_packets)
                    for _, edge, _, payload in deferred_gate_bursts:
                        gate_packets.extend(payload)
                        if edge == "enter" and payload:
                            count = min(len(payload), args.gate_burst_frames)
                            if count > 1:
                                preferred_gate_packets.extend(
                                    payload[round(i * (len(payload) - 1) / (count - 1))]
                                    for i in range(count))
                            else:
                                preferred_gate_packets.extend(payload)
                    gate_packets = [packet for packet in gate_packets
                                    if packet.stamp > active_baseline_packets[-1].stamp]
                    selected_gates = select_fast_gate_packets(
                        gate_packets, gate_detection_cache, raw_enter, raw_clear,
                        args.hand_conf, args.gate_conf, args.hand_gap_fraction,
                        preferred_gate_packets, args.fast_gate_frames, event.clear_at,
                        weight_candidate_labels(coordinator))
                    after_packets = cart_camera.window(event.clear_at + .01, post_now)
                    if selected_gates and after_packets:
                        fast_event_id, fast_clear = event.event_id, event.clear_at

                        def validate_fast_hardware():
                            product = (coordinator.catalog.get(ready_decision.barcode)
                                       if ready_decision is not None else None)
                            if add_strategy is not None and product is not None:
                                return hardware_guard(event, product)
                            return validate_fusion_hardware(
                                coordinator.event, fast_event_id, fast_clear, "add",
                                event.delta_weight_g, scale, weight_baseline, tof,
                                bursts, pending_bursts, (cart_camera, gate_camera),
                                camera_restarts, args.weight_stable_spread_g,
                                product,
                                lambda fresh: coordinator.weight_observation(fast_clear,
                                    fresh.direction, fresh.delta_g,
                                    fresh.before_raw, fresh.after_raw))

                        gate_calls_before = gate_ai_count
                        attempted_gates = []

                        def next_fast_gate():
                            ranked = select_fast_gate_packets(
                                gate_packets, gate_detection_cache, raw_enter, raw_clear,
                                args.hand_conf, args.gate_conf, args.hand_gap_fraction,
                                preferred_gate_packets, max(1, len(gate_packets)), fast_clear,
                                weight_candidate_labels(coordinator))
                            seen = {packet.sequence for packet in attempted_gates}
                            chosen = next((packet for packet in ranked
                                           if packet.sequence not in seen), None)
                            if chosen is not None:
                                attempted_gates.append(chosen)
                            return chosen

                        decision, reason, views = attempt_fast_add(
                            coordinator, basket, active_baseline_packets[-1],
                            after_packets[-1], selected_gates[0], infer_gate, raw_enter,
                            raw_clear, args.hand_conf, args.hand_gap_fraction,
                            validate_fast_hardware, gate_packets=selected_gates,
                            executor=cart_executor, max_gate_seconds=args.fast_gate_seconds,
                            next_gate_packet=next_fast_gate, add_strategy=add_strategy,
                            strategy_evidence=(gate_packets, gate_detection_cache))
                        log_cart_geometry(views, reason)
                        used = sum(view.used for view in views)
                        cart_ai_count += used
                        event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + used
                        if preview:
                            for view in views:
                                for packet, detections in view.samples:
                                    preview.cart_sample(packet, detections)
                        print(f"EVENT {active_event_id} | FAST ADD | {reason} | "
                              f"CAM0 new AI {used}; CAM2 new AI {gate_ai_count - gate_calls_before}; "
                              f"parallel={parallel_add}", flush=True)
                        if reason == "gate_frame_unconfirmed":
                            failures = Counter(single_gate_failure(
                                packet, gate_detection_cache[packet.sequence],
                                args.hand_conf, args.gate_conf, args.hand_gap_fraction)
                                for packet in attempted_gates if packet.sequence in gate_detection_cache)
                            print(f"EVENT {active_event_id} | FAST ADD GATE | {dict(failures)}",
                                  flush=True)
                        if decision is not None:
                            cart_stop.set()
                            ready_decision, ready_session = decision, backend.session
                            fast_post_guard = validate_fast_hardware
                            last_submit_retry = float("-inf")
                            event_timing["decision_created"] = time.monotonic()
                            print(f"EVENT {active_event_id} | ĐỀ XUẤT THÊM "
                                  f"{backend.catalog[decision.barcode]['name']} "
                                  f"({decision.confidence:.2f}); đang chờ backend", flush=True)
                            continue
                        # Moi edge van duoc xu ly truoc khi luong fallback infer tiep.
                        if pending_bursts:
                            continue
                if cart_future is not None and cart_future.done():
                    before_view, after_view = cart_future.result()
                    cart_future = None
                    event = coordinator.event
                    if (not blocked and event and event.state == "observing" and
                            event.event_id == cart_future_event_id and
                            event.clear_at == cart_future_clear_at):
                        for view in (before_view, after_view):
                            if view is not None and preview:
                                for packet, detections in view.samples:
                                    preview.cart_sample(packet, detections)
                        if before_view is not None:
                            baseline = before_view.counts
                            baseline_processed = True
                            active_baseline_packets = ()
                            coordinator.baseline_observation(baseline, before_view.boxes)
                            cart_ai_count += before_view.used
                            event_timing["cam0_ai_count"] = (
                                event_timing.get("cam0_ai_count", 0) + before_view.used)
                            print(f"EVENT {event.event_id[:8]} | CAM0 BEFORE: "
                                  f"{describe_counts(baseline, backend.catalog) if baseline is not None else 'không ổn định: ' + before_view.failure + '; frames=' + repr(before_view.frame_counts)}",
                                  flush=True)
                        post_attempts += 1
                        cart_ai_count += after_view.used
                        event_timing["cam0_ai_count"] = (
                            event_timing.get("cam0_ai_count", 0) + after_view.used)
                        post = after_view.counts
                        if post is not None:
                            if after_view.locked_wobble:
                                print(f"EVENT {event.event_id[:8]} | CAM0: món cũ "
                                      f"lúc thấy/lúc khuất: {', '.join(after_view.locked_wobble)}; "
                                      "món vượt số lượng backend vẫn khớp cả 3 frame",
                                      flush=True)
                            final_post = (post != event.baseline or
                                          post_attempts >= args.post_max_attempts)
                            coordinator.basket_observation(
                                post, after_view.stamp, after_view.scores,
                                after_view.boxes, final=final_post)
                            event_timing["cam0_post_stable"] = after_view.completed_at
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
                                  f"{after_view.failure}; "
                                  f"frame counts={after_view.frame_counts}; "
                                  "chờ đối soát", flush=True)
                        else:
                            print(f"EVENT {event.event_id[:8]} | CAM0 AFTER "
                                  f"thử {post_attempts}/{args.post_max_attempts}: "
                                  f"{after_view.failure}; "
                                  f"frame counts={after_view.frame_counts}; sẽ thử lại",
                                  flush=True)
                event = coordinator.event
                if try_early_decision():
                    continue
                if (not blocked and parallel_add and cart_future is None and
                        event and event.state == "observing" and
                        event.weight_direction == "add" and event.clear_at is not None and
                        event.clear_at != post_sampled_clear and
                        post_now - event.clear_at >= args.post_first_attempt_delay and
                        post_now - last_post_attempt >= args.post_retry_delay and
                        not interrupt_requested()):
                    sample_end = time.monotonic()
                    after_packets = cart_camera.window(
                        max(event.clear_at + .01, sample_end - 2.0), sample_end)
                    before_packets = (active_baseline_packets
                                      if not baseline_processed else None)
                    if "cam0_post_attempt_start" not in event_timing:
                        print(f"EVENT {active_event_id} | ADD FALLBACK | "
                              f"{event_timing.get('live_add_reason') or coordinator.fast_add_reason or 'fast_evidence_unavailable'}",
                              flush=True)
                    event_timing.setdefault("cam0_post_attempt_start", sample_end)
                    cart_future_event_id = event.event_id
                    cart_future_clear_at = event.clear_at
                    cart_stop.clear()
                    cart_future = cart_executor.submit(
                        sample_add_views, basket, before_packets, after_packets,
                        locked_class_counts(event.cart_before, backend.catalog))
                    last_post_attempt = sample_end
                if (not blocked and event and event.state == "observing"
                        and event.clear_at is not None
                        and (scale is None or
                             (not parallel_add and event.weight_direction == "add"))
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
                        sample_end, locked_counts=(
                            locked_class_counts(event.cart_before, backend.catalog)
                            if scale is not None and event.weight_direction == "add"
                            else None))
                    last_post_attempt = time.monotonic()
                    post_attempts += 1
                    cart_ai_count += used
                    event_timing["cam0_ai_count"] = event_timing.get("cam0_ai_count", 0) + used
                    if post is not None:
                        if basket.last_locked_wobble:
                            print(f"EVENT {event.event_id[:8]} | CAM0: món cũ "
                                  f"lúc thấy/lúc khuất: {', '.join(basket.last_locked_wobble)}; "
                                  "món vượt số lượng backend vẫn khớp cả 3 frame",
                                  flush=True)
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
                event = coordinator.event
                if deferred_exit_bursts and event and event.state == "observing":
                    early_remove = (
                        event.weight_direction is None and scale is not None and
                        event.clear_at is not None and weight_baseline is not None and
                        scale.tracker.provisional_direction(
                            event.clear_at, weight_baseline, time.monotonic()) == "remove")
                    if event.weight_direction == "remove" or early_remove:
                        # Provisional weight only starts CAM2 work; the cart is
                        # still gated by the later stable HX711 result.
                        pending_bursts.extend(deferred_exit_bursts)
                        deferred_exit_bursts.clear()
                    elif (event.weight_direction == "add" and
                          (event.post_final or event.post_exhausted) and
                          not pending_bursts and not deferred_gate_bursts and
                          add_needs_exit_hints(event, policy, backend.catalog) and
                          coordinator.add_without_baseline_label(event) is None):
                        # ADD yeu can them bang chung truoc khi chuyen sang GM65.
                        clip = bursts.interaction_clip(event.clear_at)
                        if (not args.no_adaptive_gate and
                                args.gate_adaptive_max_inferences > 0 and
                                clip is not None and clip.packets and
                                clip.enter_at >= event.started):
                            # Ca ADD yeu: dung AI co ngan sach cho ca passage,
                            # EXIT chi tai su dung cache, tranh hai luot AI bo sung.
                            pending_bursts.extend(("exit_cached", edge, stamp, payload)
                                                 for _, edge, stamp, payload in deferred_exit_bursts)
                        else:
                            pending_bursts.extend(("exit_forced", edge, stamp, payload)
                                                 for _, edge, stamp, payload in deferred_exit_bursts)
                        deferred_exit_bursts.clear()
                # Recheck hardware edges after inference. A second hand pass
                # may have arrived while the models were busy.
                pending_bursts.extend(bursts.drain())
                adaptive_wait = False
                event = coordinator.event
                if (not args.no_adaptive_gate and not blocked and not pending_bursts
                        and event is not None and
                        time.monotonic() - event.started < policy.event_seconds):
                    reason = adaptive_gate_reason(coordinator)
                    if reason is not None:
                        remaining = gate_recovery.remaining(event.event_id, event.clear_at)
                        if remaining > 0:
                            clip = bursts.interaction_clip(event.clear_at)
                            if clip is None:
                                # Chi cho duoi clip co han; thu anh van chay o thread rieng.
                                adaptive_wait = (time.monotonic() < event.clear_at +
                                                 args.gate_tail_max_seconds + .10)
                                if not adaptive_wait:
                                    gate_recovery.finish(event.clear_at, 0, 0.)
                                    print(f"EVENT {active_event_id} | CAM2 BUFFER unavailable; "
                                          "không dùng ảnh của lượt khác", flush=True)
                            elif clip.enter_at >= event.started:
                                if event.weight_direction == "remove":
                                    packets = [p for p in clip.packets
                                               if clip.raw_clear_at - policy.remove_exit_recent_seconds
                                               <= p.stamp <= min(clip.raw_clear_at, clip.clear_at)]
                                    labels = {backend.catalog[barcode]["class"]
                                              for barcode, count in event.cart_before.items()
                                              if count > 0 and barcode in backend.catalog}
                                else:
                                    packets = [p for p in clip.packets
                                               if max(event.started - .5, event.clear_at -
                                                      policy.remove_exit_evidence_max_age_seconds)
                                               <= p.stamp <= clip.end_at]
                                    labels = {item["class"] for item in backend.catalog.values()}
                                seconds_left = min(
                                    gate_recovery.max_seconds - gate_recovery.seconds,
                                    policy.event_seconds - (time.monotonic() - event.started))
                                analyzed, calls, elapsed = analyze_gate_buffer(
                                    packets, gate_detection_cache, infer_gate, labels,
                                    args.hand_conf, args.gate_conf, args.hand_gap_fraction,
                                    max_missing=remaining, max_seconds=max(0., seconds_left),
                                    should_interrupt=lambda: interrupt_requested() or remove_progress(),
                                    preferred_labels=weight_candidate_labels(coordinator),
                                    on_progress=lambda rows: (
                                        apply_gate_buffer(coordinator, clip, rows,
                                            args.hand_conf, args.gate_conf,
                                            args.hand_gap_fraction)
                                        and try_early_decision()))
                                apply_gate_buffer(coordinator, clip, analyzed,
                                                  args.hand_conf, args.gate_conf,
                                                  args.hand_gap_fraction)
                                gate_recovery.finish(event.clear_at, calls, elapsed)
                                event_timing["cam2_buffer_calls"] = gate_recovery.calls
                                event_timing["cam2_buffer_done"] = time.monotonic()
                                span = (clip.packets[-1].stamp - clip.packets[0].stamp
                                        if clip.packets else 0.)
                                print(f"EVENT {active_event_id} | CAM2 BUFFER | {reason} | "
                                      f"saved {len(clip.packets)} frames/{span:.2f}s | "
                                      f"compacted {clip.dropped} | AI cached/new "
                                      f"{len(analyzed) - calls}/{calls} | extra {elapsed:.3f}s",
                                      flush=True)
                                # ToF co the co ENTER moi trong luc AI dang chay.
                                pending_bursts.extend(bursts.drain())
                            else:
                                gate_recovery.finish(event.clear_at, 0, 0.)
                # Giai phong tham chieu anh cua luot AI bo sung sau khi dung xong.
                clip = None
                packets = ()
                analyzed = ()
                if (not blocked and not pending_bursts and not adaptive_wait
                        and not interrupt_requested()):
                    decision = coordinator.tick(time.monotonic())
                    if decision:
                        event_timing["decision_created"] = time.monotonic()
                        if decision.action == "add":
                            event_timing["cam2_exit_skipped"] = len(deferred_exit_bursts)
                        if decision.action == "remove" and coordinator.event:
                            event_timing["cam2_match_frames"] = (
                                coordinator.event.exit_evidence.hits(decision.label))
                        verb = "THÊM" if decision.action == "add" else "XÓA"
                        locked_hidden = (coordinator.event.locked_hidden.copy()
                                         if coordinator.event is not None else Counter())
                        if decision.action == "add" and coordinator.event:
                            accepted_event = coordinator.event
                            effective_labels = {label for label, _ in
                                                basket_changes(accepted_event, backend.catalog)}
                            revealed = Counter({label: accepted_event.post[label] -
                                                accepted_event.baseline[label]
                                                for label in (accepted_event.post or {})
                                                if label not in effective_labels and
                                                accepted_event.post[label] >
                                                accepted_event.baseline[label]})
                            if revealed:
                                print(f"EVENT {decision.event_id[:8]} | CAM0 THẤY LẠI: "
                                      f"{describe_counts(revealed, backend.catalog)}; "
                                      "đã có trong backend", flush=True)
                        print(f"EVENT {decision.event_id[:8]} | ĐỀ XUẤT {verb} "
                              f"{product_name(decision.label, backend.catalog)} "
                              f"({decision.confidence:.2f}); đang chờ backend",
                              flush=True)
                        ready_decision, ready_session = decision, backend.session
                        last_submit_retry = float("-inf")
                        if decision.verification_mode == "barcode_only":
                            scan_hold.update(True, False, time.monotonic())
                        if locked_hidden:
                            print(f"EVENT {decision.event_id[:8]} | GIỎ ĐÃ KHÓA: "
                                  f"{describe_counts(locked_hidden, backend.catalog)}; "
                                  "backend vẫn giữ các món này", flush=True)
                event = coordinator.event
                if coordinator.scan_locked:
                    anomaly.lock(backend.session, event.event_id,
                                 coordinator.notice or "scan_required")
                anomaly.poll()
                if deferred_exit_bursts and (event is None or event.state != "observing"):
                    deferred_exit_bursts.clear()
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
                                  "Hãy quét GM65. HỆ THỐNG ĐÃ KHÓA, "
                                  "chờ quét đúng mã không giới hạn thời gian", flush=True)
                            log_product_weight_rejection()
                            if preview:
                                preview.event_status = "waiting GM65 - LOCKED"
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
                        elif (coordinator.notice == "weight_unavailable" and
                              "tof_clear_confirmed" not in event_timing):
                            print(f"EVENT {active_event_id} | ToF STUCK: đã ENTER "
                                  f"nhưng chưa CLEAR; hiện tại {distance} mm. "
                                  "Một cảm biến có thể đang nhìn thấy vật nằm yên "
                                  "dưới ngưỡng ToF; giỏ không đổi", flush=True)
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


def run(add_strategy=None):
    try:
        if add_strategy is None:
            main()
        else:
            main(add_strategy=add_strategy)
    except Exception as exc:
        if "--technical-log" in sys.argv:
            raise
        report_fatal_error(exc, HERE / "data" / "last_error.log")
        raise SystemExit(1) from None


if __name__ == "__main__":
    run()
