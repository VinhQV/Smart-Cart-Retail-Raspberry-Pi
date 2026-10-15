"""Continuous acquisition for USB/CSI cameras and the VL53L0X gate."""

from collections import deque
from dataclasses import dataclass
import queue
import statistics
import threading
import time

import cv2

from gate_buffer import GatePassageCapture


@dataclass(frozen=True)
class FramePacket:
    sequence: int
    stamp: float
    frame: object


class CameraWorker:
    def __init__(self, name, source, width, height, fps, ring_frames=1, csi=False,
                 buffer_frames=1):
        if not isinstance(buffer_frames, int) or not 1 <= buffer_frames <= 32:
            raise ValueError("Camera buffer_frames must be an integer from 1 to 32")
        self.name = name
        self.source = source
        self.width = width
        self.height = height
        self.fps_requested = fps
        self.buffer_frames = buffer_frames
        self.csi = csi
        self.lock = threading.Lock()
        self.halt = threading.Event()
        self.latest = None
        self.ring = deque(maxlen=ring_frames)
        self.stamps = deque(maxlen=60)
        self.error = None
        self.sequence = 0
        self.restart_count = 0
        if csi:
            try:
                from picamera2 import Picamera2
            except ImportError as exc:
                raise RuntimeError("CSI needs python3-picamera2") from exc
            camera = Picamera2()
            interval = round(1_000_000 / fps)
            camera.configure(camera.create_video_configuration(
                main={"size": (width, height), "format": "RGB888"},
                controls={"FrameDurationLimits": (interval, interval)}))
            camera.start()
            self.read_frame = lambda: cv2.cvtColor(camera.capture_array(), cv2.COLOR_RGB2BGR)
            self.close_camera = camera.close
        else:
            self._open_usb()
        self.thread = threading.Thread(target=self._run, name=f"capture-{name}", daemon=True)
        self.thread.start()

    def _open_usb(self):
        device = int(self.source) if str(self.source).isdecimal() else str(self.source)
        camera = cv2.VideoCapture(device, cv2.CAP_V4L2)
        if not camera.isOpened():
            camera.release()
            raise RuntimeError(f"Cannot open {self.name} camera: {self.source}")
        camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        camera.set(cv2.CAP_PROP_FPS, self.fps_requested)
        buffers_accepted = camera.set(cv2.CAP_PROP_BUFFERSIZE, self.buffer_frames)
        code = int(camera.get(cv2.CAP_PROP_FOURCC))
        actual_format = "".join(chr((code >> (8 * i)) & 255) for i in range(4))
        print(f"{self.name} camera: requested {self.width}x{self.height}@"
              f"{self.fps_requested}, driver "
              f"{camera.get(cv2.CAP_PROP_FRAME_WIDTH):.0f}x"
              f"{camera.get(cv2.CAP_PROP_FRAME_HEIGHT):.0f}@"
              f"{camera.get(cv2.CAP_PROP_FPS):.1f} {actual_format!r}; "
              f"buffers requested={self.buffer_frames}, "
              f"driver={camera.get(cv2.CAP_PROP_BUFFERSIZE):.0f}, "
              f"accepted={bool(buffers_accepted)}", flush=True)

        def read_usb():
            ok, frame = camera.read()
            if not ok:
                raise RuntimeError(f"{self.name} camera read failed")
            return frame

        self.read_frame = read_usb
        self.close_camera = camera.release

    def _run(self):
        try:
            while not self.halt.is_set():
                try:
                    frame = self.read_frame()
                except Exception as exc:
                    if self.csi:
                        raise
                    self.close_camera()
                    with self.lock:
                        self.restart_count += 1
                        self.latest = None
                        self.ring.clear()
                        self.stamps.clear()
                        self.error = f"{exc}; reconnecting {self.source}"
                    while not self.halt.is_set():
                        try:
                            self._open_usb()
                        except Exception as open_exc:
                            with self.lock:
                                self.error = f"{open_exc}; reconnecting {self.source}"
                            self.halt.wait(1.0)
                        else:
                            with self.lock:
                                self.error = None
                            break
                    continue
                stamp = time.monotonic()
                with self.lock:
                    self.sequence += 1
                    packet = FramePacket(self.sequence, stamp, frame)
                    self.latest = packet
                    self.ring.append(packet)
                    self.stamps.append(stamp)
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
        finally:
            self.close_camera()

    def snapshot(self):
        with self.lock:
            packet = self.latest
            stamps = tuple(self.stamps)
            fps = ((len(stamps) - 1) / (stamps[-1] - stamps[0])
                   if len(stamps) > 1 and stamps[-1] > stamps[0] else 0.0)
            return packet, fps, self.error

    def restarts(self):
        with self.lock:
            return self.restart_count

    def window(self, start, end):
        with self.lock:
            return [packet for packet in self.ring if start <= packet.stamp <= end]

    def close(self):
        self.halt.set()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise RuntimeError(f"{self.name} camera did not stop")


class RangeGate:
    """Debounce an occupied signal from one range or several future sensors."""
    def __init__(self, max_mm, hits, clear):
        self.max_mm = max_mm
        self.hits = hits
        self.clear = clear
        self.present_count = 0
        self.absent_count = 0
        self.present = False
        self.clear_candidate_at = None
        self.last_clear_raw_at = None
        self.enter_candidate_at = None
        self.last_enter_raw_at = None

    def update(self, distance, stamp=None):
        ranges = distance if isinstance(distance, (tuple, list)) else (distance,)
        inside = any(value is not None and 0 < value < self.max_mm
                     for value in ranges)
        if inside:
            if self.present_count == 0:
                self.enter_candidate_at = stamp
            self.present_count += 1
            self.absent_count = 0
            self.clear_candidate_at = None
            if not self.present and self.present_count >= self.hits:
                self.present = True
                self.last_enter_raw_at = self.enter_candidate_at
                return "enter"
        else:
            if self.present and self.absent_count == 0:
                self.clear_candidate_at = stamp
            self.absent_count += 1
            self.present_count = 0
            self.enter_candidate_at = None
            if self.present and self.absent_count >= self.clear:
                self.present = False
                self.last_clear_raw_at = self.clear_candidate_at
                return "clear"
        return None


class MultiRangeGate:
    """One basket-rim event from independently calibrated ToF zones."""

    def __init__(self, baselines, trigger_deltas, hits=2, clear=3):
        if (not baselines or len(baselines) != len(trigger_deltas) or
                min(trigger_deltas) <= 0 or hits < 1 or clear < 1 or
                any(base <= delta + 50 for base, delta in
                    zip(baselines, trigger_deltas))):
            raise ValueError("Invalid ToF baseline, trigger deltas or debounce")
        self.baselines = [float(value) for value in baselines]
        self.trigger_deltas = tuple(float(value) for value in trigger_deltas)
        self.hits = hits
        self.clear = clear
        self.states = [False] * len(baselines)
        self.enter_counts = [0] * len(baselines)
        self.clear_counts = [0] * len(baselines)
        self.present = False
        self.raw_clear_candidate_at = None
        self.last_clear_raw_at = None
        self.interaction_seen = [False] * len(baselines)
        self.last_interaction_seen = tuple(self.interaction_seen)

    def update(self, distances, stamp=None):
        if len(distances) != len(self.states):
            raise ValueError("ToF sample count differs from calibrated sensors")
        any_raw_present = False
        for index, value in enumerate(distances):
            baseline = self.baselines[index]
            delta = self.trigger_deltas[index]
            valid = value is not None and 0 < value < 8000
            # Hysteresis: once occupied, require the range to return farther
            # than half the trigger delta before declaring that zone clear.
            threshold = baseline - (delta * (.5 if self.states[index] else 1.0))
            occupied = valid and value < threshold
            any_raw_present |= occupied
            if occupied:
                self.enter_counts[index] += 1
                self.clear_counts[index] = 0
                if self.enter_counts[index] >= self.hits:
                    self.states[index] = True
            else:
                self.clear_counts[index] += 1
                self.enter_counts[index] = 0
                if self.clear_counts[index] >= self.clear:
                    self.states[index] = False
            if self.states[index]:
                self.interaction_seen[index] = True

        if any_raw_present:
            self.raw_clear_candidate_at = None
        elif self.raw_clear_candidate_at is None:
            self.raw_clear_candidate_at = stamp
        present_now = any(self.states)
        if present_now and not self.present:
            self.present = True
            return "enter"
        if not present_now and self.present:
            self.present = False
            self.last_clear_raw_at = self.raw_clear_candidate_at
            self.last_interaction_seen = tuple(self.interaction_seen)
            self.interaction_seen = [False] * len(self.states)
            return "clear"
        return None


def calibrate_tof_baselines(samples, expected=None, tolerance_mm=120,
                            max_spread_mm=80, min_valid_fraction=.75):
    """Calibrate the empty basket; fail closed if a zone is occupied/noisy."""
    if not samples or not samples[0] or any(len(row) != len(samples[0]) for row in samples):
        raise ValueError("Incomplete ToF baseline samples")
    if expected is not None and len(expected) != len(samples[0]):
        raise ValueError("Expected ToF baseline count mismatch")
    baselines = []
    for index, values in enumerate(zip(*samples), start=1):
        valid = [value for value in values if value is not None and 0 < value < 8000]
        if len(valid) < max(1, len(values) * min_valid_fraction):
            raise RuntimeError(
                f"ToF{index} has only {len(valid)}/{len(values)} valid empty-basket "
                f"readings (raw={tuple(values)}); check sensor angle, power and I2C")
        median = statistics.median(valid)
        if max(valid) - min(valid) > max_spread_mm:
            raise RuntimeError(f"ToF{index} empty-basket baseline is moving/noisy")
        if expected is not None and abs(median - expected[index - 1]) > tolerance_mm:
            raise RuntimeError(
                f"ToF{index} empty baseline {median:.0f} mm differs from expected "
                f"{expected[index - 1]} mm; empty the basket or recalibrate")
        baselines.append(median)
    return tuple(baselines)


class ToFWorker:
    def __init__(self, max_mm=8000, hits=2, clear=3, poll=.05, timeout=5.,
                 xshut_gpios=None, trigger_deltas_mm=None,
                 expected_baselines_mm=None, baseline_tolerance_mm=120,
                 use_absolute_gate=False):
        try:
            import board
            import adafruit_bitbangio as bitbangio
            import adafruit_vl53l0x
            if xshut_gpios is not None:
                import digitalio
        except ImportError as exc:
            raise RuntimeError("Install Blinka, bitbangio and adafruit_vl53l0x") from exc

        if xshut_gpios is not None and (not xshut_gpios or
                                        len(set(xshut_gpios)) != len(xshut_gpios)):
            raise ValueError("XSHUT needs distinct BCM GPIO pins")
        self.xshut_pins = []
        self.i2c = None
        try:
            if xshut_gpios is not None:
                for gpio in xshut_gpios:
                    self.xshut_pins.append(
                        digitalio.DigitalInOut(getattr(board, f"D{gpio}")))
                for pin in self.xshut_pins:
                    pin.switch_to_output(value=False)
                time.sleep(.05)
            self.i2c = bitbangio.I2C(board.SCL, board.SDA)
            self.sensors = []
            if xshut_gpios is None:
                self.sensors.append(
                    adafruit_vl53l0x.VL53L0X(self.i2c, io_timeout_s=timeout))
            else:
                for number, (gpio, pin) in enumerate(
                        zip(xshut_gpios, self.xshut_pins), start=1):
                    pin.value = True
                    time.sleep(.05)
                    sensor = adafruit_vl53l0x.VL53L0X(
                        self.i2c, io_timeout_s=timeout)
                    address = 0x2F + number
                    sensor.set_address(address)
                    self.sensors.append(sensor)
                    print(f"ToF{number}: XSHUT BCM{gpio}, I2C 0x{address:02X} OK",
                          flush=True)
            self.sensor = self.sensors[0]
            self._configure_sensors()
        except Exception:
            for pin in self.xshut_pins:
                try:
                    pin.value = False
                    pin.deinit()
                except Exception:
                    pass
            if self.i2c is not None:
                self.i2c.deinit()
            raise
        try:
            if len(self.sensors) > 1 and not use_absolute_gate:
                deltas = trigger_deltas_mm or [100] * len(self.sensors)
                if len(deltas) != len(self.sensors):
                    raise ValueError("One ToF trigger delta is required per sensor")
                samples = []
                for _ in range(24):
                    samples.append(tuple(sensor.range for sensor in self.sensors))
                    time.sleep(.05)
                baselines = calibrate_tof_baselines(
                    samples, expected_baselines_mm, baseline_tolerance_mm)
                self.gate = MultiRangeGate(baselines, deltas, hits, clear)
                for index, (base, delta) in enumerate(zip(baselines, deltas), start=1):
                    print(f"ToF{index}: empty {base:.0f} mm, ENTER below "
                          f"{base-delta:.0f} mm", flush=True)
            else:
                self.gate = self._create_range_gate(max_mm, hits, clear)
                if len(self.sensors) > 1:
                    print(f"ToF gate: any of {len(self.sensors)} sensors < "
                          f"{max_mm} mm; all clear after {clear} samples", flush=True)
        except Exception:
            for pin in self.xshut_pins:
                pin.value = False
                pin.deinit()
            self.i2c.deinit()
            raise
        self.poll = poll
        self.events = queue.Queue(maxsize=32)
        self.lock = threading.Lock()
        self.halt = threading.Event()
        self.error = None
        self.distance = None
        self.thread = threading.Thread(target=self._run, name="tof-gate", daemon=True)
        self.thread.start()

    def _configure_sensors(self):
        """Optional V3 setup hook; V2 keeps single-shot measurements."""

    def _create_range_gate(self, max_mm, hits, clear):
        return RangeGate(max_mm,hits,clear)

    def _read_ranges(self):
        return (self.sensor.range if len(self.sensors) == 1
                else tuple(sensor.range for sensor in self.sensors))

    def _run(self):
        errors = 0
        while not self.halt.is_set():
            started = time.monotonic()
            try:
                distance = self._read_ranges()
                if distance is None:
                    self.halt.wait(max(.002, self.poll - (time.monotonic()-started)))
                    continue
                errors = 0
                stamp = time.monotonic()
                with self.lock:
                    self.distance = distance
                    edge = self.gate.update(distance, stamp)
                if edge:
                    try:
                        self.events.put_nowait((edge, stamp, distance,
                                                self.gate.last_clear_raw_at
                                                if edge == "clear" else None,
                                                getattr(self.gate, "last_enter_raw_at", None)
                                                if edge == "enter" else None))
                    except queue.Full:
                        with self.lock:
                            self.error = "ToF event queue overflow"
                        return
            except Exception as exc:
                errors += 1
                if errors >= 5:
                    with self.lock:
                        self.error = f"ToF failed five times: {exc}"
                    return
            self.halt.wait(max(0, self.poll - (time.monotonic() - started)))

    def drain(self):
        result = []
        while True:
            try:
                result.append(self.events.get_nowait())
            except queue.Empty:
                return result

    def snapshot(self):
        with self.lock:
            return self.distance, self.error

    def is_clear(self):
        """Chi mo khoa sau du so mau CLEAR, ke ca chua co ENTER moi."""
        with self.lock:
            if self.error or self.distance is None or self.gate.present:
                return False
            if isinstance(self.gate, RangeGate):
                return self.gate.absent_count >= self.gate.clear
            return all(count >= self.gate.clear for count in self.gate.clear_counts)

    def close(self):
        self.halt.set()
        self.thread.join(timeout=6)
        if self.thread.is_alive():
            raise RuntimeError("ToF thread did not stop")
        for pin in self.xshut_pins:
            pin.value = False
            pin.deinit()
        self.i2c.deinit()


class BurstCollector:
    """Freeze gate-camera frames around each ToF edge while AI is busy."""

    def __init__(self, tof, camera, before=.4, after=.45, max_frames=6,
                 cart_camera=None, exit_window=.8, scale_tracker=None,
                 adaptive_buffer=False, buffer_frames=96, buffer_bytes=96 * 1024 * 1024,
                 buffer_tail=.45, buffer_tail_max=2.0):
        self.tof = tof
        self.camera = camera
        self.cart_camera = cart_camera
        self.before = before
        self.after = after
        self.max_frames = max_frames
        self.exit_window = exit_window
        self.scale_tracker = scale_tracker
        self.last_clear_at = None
        self.passage_capture = (GatePassageCapture(
            before, buffer_tail, buffer_frames, buffer_bytes,
            tail_max=buffer_tail_max) if adaptive_buffer else None)
        self.output = queue.Queue(maxsize=64)
        self.halt = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._run, name="gate-burst", daemon=True)
        self.thread.start()

    def _emit(self, value):
        try:
            self.output.put_nowait(value)
        except queue.Full:
            self.error = "Gate burst queue overflow"
            self.halt.set()

    def _run(self):
        pending = []
        passage_weight_baseline = None
        while not self.halt.is_set():
            for reading in self.tof.drain():
                edge, stamp, distance = reading[:3]
                raw_clear_at = reading[3] if len(reading) > 3 else None
                raw_enter_at = reading[4] if len(reading) > 4 else None
                enter_anchor = (raw_enter_at if raw_enter_at is not None else stamp)
                if self.passage_capture is not None:
                    self.passage_capture.edge(edge, stamp, self.camera,
                                              raw_enter=raw_enter_at,
                                              raw_clear=raw_clear_at)
                if edge == "enter" and self.scale_tracker is not None:
                    info = self.scale_tracker.before_info(enter_anchor, self.last_clear_at)
                    passage_weight_baseline = info[0] if info is not None else None
                    diagnostic = (self.scale_tracker.diagnose_before(
                        enter_anchor, self.last_clear_at) if info is None else "stable")
                    self._emit(("weight_baseline", edge, stamp,
                                (info, diagnostic, enter_anchor)))
                if edge == "enter" and self.cart_camera is not None:
                    # Freeze the pre-event CAM0 view without running AI while
                    # the hand is crossing the rim.
                    baseline = self.cart_camera.window(enter_anchor - 1.0,
                                                       enter_anchor - .15)
                    self._emit(("baseline", edge, stamp, baseline))
                self._emit(("edge", edge, stamp, distance))
                if edge == "clear":
                    self.last_clear_at = stamp
                    # The camera ring is copied immediately; AI runs elsewhere.
                    # Three sequential ToF reads add substantial debounce delay.
                    # Capture the passage before RAW clear, plus its short tail.
                    anchor = raw_clear_at if raw_clear_at is not None else stamp
                    packets = self.camera.window(anchor - self.exit_window,
                                                  min(stamp, anchor + .15))
                    self._emit(("exit", edge, stamp, (packets, raw_clear_at)))
                pending.append((stamp + self.after, edge, stamp))
            now = time.monotonic()
            if self.passage_capture is not None:
                clear_at = self.passage_capture.pending_clear()
                tail_complete = (self.scale_tracker is None or
                                 (clear_at is not None and passage_weight_baseline is not None and
                                  self.scale_tracker.after(clear_at, passage_weight_baseline, now,
                                                           remember=False)
                                  is not None))
                self.passage_capture.advance(self.camera, now, tail_complete=tail_complete)
            for due, edge, stamp in list(pending):
                if now < due:
                    continue
                packets = self.camera.window(stamp - self.before, stamp + self.after)
                # Sample the entire edge window. The carried object can appear
                # after the first empty-hand frames, not exactly at the edge.
                if len(packets) > self.max_frames:
                    indices = [round(i * (len(packets) - 1) / (self.max_frames - 1))
                               for i in range(self.max_frames)] if self.max_frames > 1 else [len(packets) // 2]
                    packets = [packets[i] for i in indices]
                self._emit(("burst", edge, stamp, packets))
                pending.remove((due, edge, stamp))
            self.halt.wait(.01)

    def drain(self):
        result = []
        while True:
            try:
                result.append(self.output.get_nowait())
            except queue.Empty:
                return result

    def interaction_clip(self, clear_at):
        return self.passage_capture.clip(clear_at) if self.passage_capture else None

    def reset_interaction_buffer(self):
        if self.passage_capture is not None:
            self.passage_capture.reset(time.monotonic())

    def close(self):
        self.halt.set()
        self.thread.join(timeout=2)
