"""HX711 samples and stable before/after weight evidence for a ToF event.

The calibrated factor determines polarity. Item identity is never inferred from
weight magnitude; the scale only chooses ADD, REMOVE or no physical change.
"""

from collections import deque
from dataclasses import dataclass
import json
from pathlib import Path
import statistics
import threading
import time


@dataclass(frozen=True)
class WeightReading:
    stamp: float
    raw: int


@dataclass(frozen=True)
class WeightResult:
    direction: str  # add, remove, unchanged
    delta_g: float
    before_raw: float
    after_raw: float
    spread_g: float


class WeightTracker:
    """Time-stamped samples; no GPIO or camera work under its lock."""

    def __init__(self, factor, min_change_g=10.0, stable_spread_g=5.0,
                 sample_count=5):
        if factor == 0 or min_change_g <= 0 or stable_spread_g <= 0:
            raise ValueError("Invalid HX711 calibration or thresholds")
        self.factor = float(factor)
        self.min_change_g = float(min_change_g)
        self.stable_spread_g = float(stable_spread_g)
        self.sample_count = int(sample_count)
        self.rows = deque(maxlen=160)
        self.lock = threading.Lock()

    def append(self, raw, stamp):
        with self.lock:
            self.rows.append(WeightReading(float(stamp), int(raw)))

    def _stable(self, rows):
        if not rows:
            return None
        rows = [row for row in rows if row.stamp >= rows[-1].stamp - .55]
        # Five samples at 80 SPS span only ~50 ms. Demand settled time as well
        # as a count, regardless of the HX711 RATE pin configuration.
        if (len(rows) < self.sample_count or
                rows[-1].stamp - rows[0].stamp < .35):
            return None
        values = [row.raw for row in rows]
        spread_g = (max(values) - min(values)) / abs(self.factor)
        if spread_g > self.stable_spread_g:
            return None
        return float(statistics.median(values))

    def before(self, enter_at):
        # Leave a short margin for the ToF debounce: pressure can begin before
        # the confirmed ENTER edge reaches the application.
        with self.lock:
            rows = [row for row in self.rows
                    if enter_at - 1.8 <= row.stamp <= enter_at - .10]
        if not rows or rows[-1].stamp < enter_at - .50:
            return None
        return self._stable(rows)

    def diagnose_before(self, enter_at):
        """Explain a missing pre-event baseline without changing the decision."""
        with self.lock:
            history = tuple(self.rows)
        if not history:
            return "no HX711 samples"
        eligible = [row for row in history
                    if enter_at - 1.8 <= row.stamp <= enter_at - .10]
        latest_age = enter_at - history[-1].stamp
        if not eligible:
            return (f"no pre-ENTER samples; latest sample age "
                    f"{latest_age:.2f}s")
        recent = [row for row in eligible
                  if row.stamp >= eligible[-1].stamp - .55]
        spread_g = ((max(row.raw for row in recent) -
                     min(row.raw for row in recent)) / abs(self.factor))
        span = recent[-1].stamp - recent[0].stamp
        age = enter_at - eligible[-1].stamp
        if age > .50:
            reason = "stale pre-ENTER samples"
        elif len(recent) < self.sample_count:
            reason = "too few samples"
        elif span < .35:
            reason = "sample window too short"
        elif spread_g > self.stable_spread_g:
            reason = "scale moving/noisy"
        else:
            reason = "stable"
        return (f"{reason}; latest pre-ENTER age {age:.2f}s; "
                f"{len(recent)} samples/{span:.2f}s; "
                f"spread {spread_g:.1f}g (limit {self.stable_spread_g:.1f}g); "
                f"latest sample age {latest_age:.2f}s")

    def after(self, clear_at, before_raw, now):
        if before_raw is None or now < clear_at + .70:
            return None
        with self.lock:
            rows = [row for row in self.rows
                    if clear_at + .25 <= row.stamp <= now]
        if not rows or rows[-1].stamp < now - .55:
            return None
        after_raw = self._stable(rows)
        if after_raw is None:
            return None
        stable_rows = [row for row in rows if row.stamp >= rows[-1].stamp - .55]
        spread = (max(row.raw for row in stable_rows) -
                  min(row.raw for row in stable_rows)) / abs(self.factor)
        delta_g = (after_raw - before_raw) / self.factor
        direction = ("add" if delta_g >= self.min_change_g else
                     "remove" if delta_g <= -self.min_change_g else "unchanged")
        return WeightResult(direction, delta_g, before_raw, after_raw, spread)

    def healthy(self, now):
        with self.lock:
            return bool(self.rows and now - self.rows[-1].stamp <= 2.0)


class HX711Worker:
    def __init__(self, calibration_path, min_change_g=10.0,
                 stable_spread_g=5.0):
        calibration = json.loads(Path(calibration_path).read_text(encoding="utf-8"))
        self.dt_pin = int(calibration["dt_pin"])
        self.sck_pin = int(calibration["sck_pin"])
        if self.dt_pin == self.sck_pin:
            raise ValueError("HX711 DT and SCK must use different GPIO pins")
        self.tracker = WeightTracker(calibration["calibration_factor"],
                                     min_change_g, stable_spread_g)
        # Import lazily so pure logic tests also run on Windows.
        import RPi.GPIO as GPIO
        self.gpio = GPIO
        GPIO.setwarnings(False)
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(self.dt_pin, GPIO.IN)
        GPIO.setup(self.sck_pin, GPIO.OUT, initial=GPIO.LOW)
        self.stopping = threading.Event()
        self.last_error = None
        self.thread = threading.Thread(target=self._run, name="hx711", daemon=True)
        self.thread.start()

    def _read_one(self):
        gpio = self.gpio
        gpio.output(self.sck_pin, gpio.LOW)
        deadline = time.monotonic() + 1.0
        while gpio.input(self.dt_pin) == gpio.HIGH:
            if self.stopping.is_set():
                return None
            if time.monotonic() >= deadline:
                raise TimeoutError("HX711 DOUT did not become ready")
            time.sleep(.001)
        value = 0
        try:
            for _ in range(24):
                gpio.output(self.sck_pin, gpio.HIGH)
                value = (value << 1) | gpio.input(self.dt_pin)
                gpio.output(self.sck_pin, gpio.LOW)
            gpio.output(self.sck_pin, gpio.HIGH)
            gpio.output(self.sck_pin, gpio.LOW)
        finally:
            gpio.output(self.sck_pin, gpio.LOW)
        return value - (1 << 24) if value & 0x800000 else value

    def _run(self):
        while not self.stopping.is_set():
            try:
                value = self._read_one()
                if value is not None:
                    self.tracker.append(value, time.monotonic())
                    self.last_error = None
            except Exception as exc:
                self.last_error = str(exc)
                self.stopping.wait(.10)

    def close(self):
        self.stopping.set()
        self.thread.join(timeout=2.0)
        self.gpio.output(self.sck_pin, self.gpio.LOW)
        self.gpio.cleanup((self.dt_pin, self.sck_pin))
