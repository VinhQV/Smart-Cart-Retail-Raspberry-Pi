"""Continuous acquisition for USB/CSI cameras and the VL53L0X gate."""

from collections import deque
from dataclasses import dataclass
import queue
import threading
import time

import cv2


@dataclass(frozen=True)
class FramePacket:
    sequence: int
    stamp: float
    frame: object


class CameraWorker:
    def __init__(self, name, source, width, height, fps, ring_frames=1, csi=False):
        self.name = name
        self.source = source
        self.width = width
        self.height = height
        self.fps_requested = fps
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
        camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        code = int(camera.get(cv2.CAP_PROP_FOURCC))
        actual_format = "".join(chr((code >> (8 * i)) & 255) for i in range(4))
        print(f"{self.name} camera: requested {self.width}x{self.height}@"
              f"{self.fps_requested}, driver "
              f"{camera.get(cv2.CAP_PROP_FRAME_WIDTH):.0f}x"
              f"{camera.get(cv2.CAP_PROP_FRAME_HEIGHT):.0f}@"
              f"{camera.get(cv2.CAP_PROP_FPS):.1f} {actual_format!r}", flush=True)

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

    def update(self, distance, stamp=None):
        ranges = distance if isinstance(distance, (tuple, list)) else (distance,)
        inside = any(value is not None and 0 < value < self.max_mm
                     for value in ranges)
        if inside:
            self.present_count += 1
            self.absent_count = 0
            self.clear_candidate_at = None
            if not self.present and self.present_count >= self.hits:
                self.present = True
                return "enter"
        else:
            if self.present and self.absent_count == 0:
                self.clear_candidate_at = stamp
            self.absent_count += 1
            self.present_count = 0
            if self.present and self.absent_count >= self.clear:
                self.present = False
                self.last_clear_raw_at = self.clear_candidate_at
                return "clear"
        return None


class ToFWorker:
    def __init__(self, max_mm=8000, hits=2, clear=3, poll=.05, timeout=5.):
        try:
            import board
            import adafruit_bitbangio as bitbangio
            import adafruit_vl53l0x
        except ImportError as exc:
            raise RuntimeError("Install Blinka, bitbangio and adafruit_vl53l0x") from exc
        self.i2c = bitbangio.I2C(board.SCL, board.SDA)
        try:
            self.sensor = adafruit_vl53l0x.VL53L0X(self.i2c, io_timeout_s=timeout)
        except Exception:
            self.i2c.deinit()
            raise
        self.gate = RangeGate(max_mm, hits, clear)
        self.poll = poll
        self.events = queue.Queue(maxsize=32)
        self.lock = threading.Lock()
        self.halt = threading.Event()
        self.error = None
        self.distance = None
        self.thread = threading.Thread(target=self._run, name="tof-gate", daemon=True)
        self.thread.start()

    def _run(self):
        errors = 0
        while not self.halt.is_set():
            started = time.monotonic()
            try:
                distance = self.sensor.range
                errors = 0
                with self.lock:
                    self.distance = distance
                stamp = time.monotonic()
                edge = self.gate.update(distance, stamp)
                if edge:
                    try:
                        self.events.put_nowait((edge, stamp, distance,
                                                self.gate.last_clear_raw_at
                                                if edge == "clear" else None))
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

    def close(self):
        self.halt.set()
        self.thread.join(timeout=6)
        if self.thread.is_alive():
            raise RuntimeError("ToF thread did not stop")
        self.i2c.deinit()


class BurstCollector:
    """Freeze gate-camera frames around each ToF edge while AI is busy."""

    def __init__(self, tof, camera, before=.4, after=.45, max_frames=6,
                 cart_camera=None, exit_window=.8):
        self.tof = tof
        self.camera = camera
        self.cart_camera = cart_camera
        self.before = before
        self.after = after
        self.max_frames = max_frames
        self.exit_window = exit_window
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
        while not self.halt.is_set():
            for reading in self.tof.drain():
                edge, stamp, distance = reading[:3]
                raw_clear_at = reading[3] if len(reading) > 3 else None
                if edge == "enter" and self.cart_camera is not None:
                    # Freeze the pre-event CAM0 view without running AI while
                    # the hand is crossing the rim.
                    baseline = self.cart_camera.window(stamp - 1.0, stamp - .15)
                    self._emit(("baseline", edge, stamp, baseline))
                self._emit(("edge", edge, stamp, distance))
                if edge == "clear":
                    # The camera ring is copied immediately; AI runs elsewhere.
                    packets = self.camera.window(stamp - self.exit_window, stamp)
                    self._emit(("exit", edge, stamp, (packets, raw_clear_at)))
                pending.append((stamp + self.after, edge, stamp))
            now = time.monotonic()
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

    def close(self):
        self.halt.set()
        self.thread.join(timeout=2)
