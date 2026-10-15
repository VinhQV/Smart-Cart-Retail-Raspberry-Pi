

# deque la mang hang doi co gioi han; mau cu tu dong bi loai khi day.
from collections import deque
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import statistics
import threading
import time


def product_weight_check(product, action, delta_g, required=True):
    """Doi chieu MOT mon voi catalog SQL; can khong duoc tu doan SKU.

    Tra ve None neu hop le, hoac ma ly do de giu khoa giao dich.
    required=False chi cho phep catalog cu chua khai bao can nang.
    """
    expected = product.get("expected_weight_g")
    tolerance = product.get("weight_tolerance_g")
    if expected is None and tolerance is None and not required:
        return None
    if expected is None or tolerance is None:
        return "product_weight_missing"
    try:
        if isinstance(expected, bool) or isinstance(tolerance, bool):
            return "product_weight_invalid"
        expected, tolerance = float(expected), float(tolerance)
        if (not math.isfinite(expected) or not math.isfinite(tolerance)
                or expected <= 0 or tolerance < 0):
            return "product_weight_invalid"
    except (TypeError, ValueError, OverflowError):
        return "product_weight_invalid"
    try:
        if isinstance(delta_g, bool):
            return "weight_invalid"
        delta_g = float(delta_g)
        if not math.isfinite(delta_g):
            return "weight_invalid"
    except (TypeError, ValueError, OverflowError):
        return "weight_invalid"
    if ((action == "add" and delta_g <= 0) or
            (action == "remove" and delta_g >= 0) or
            action not in ("add", "remove")):
        return "weight_direction_mismatch"
    if abs(abs(delta_g) - expected) > tolerance:
        return "weight_out_of_tolerance"
    return None


def weight_matching_barcodes(catalog, action, delta_g):
    """Tat ca SKU khop mau can theo dung sai SQL; khong suy nhan tu can."""
    return {barcode for barcode, product in catalog.items()
            if product.get("active", True)
            and product_weight_check(product, action, delta_g, required=True) is None}


@dataclass(frozen=True)
class WeightReading:
    # mot mau HX711 va thoi diem doc mau.
    # frozen=True la khong sua cac truong sau khi tao.
    stamp: float
    raw: int


@dataclass(frozen=True)
class WeightResult:
    # Ket qua so sanh can truoc va sau mot lan tay qua mieng gio.
    direction: str  # add=tang, remove=giam, unchanged=khong doi du nguong
    delta_g: float
    before_raw: float
    after_raw: float
    spread_g: float


@dataclass(frozen=True)
class WeightPlateau:
    raw: float
    stamp: float
    spread_g: float


class SessionZeroGuard:
    """Phien moi phai ve moc 0 da hieu chuan; tuyet doi khong tu tare."""

    def __init__(self, calibration_path, tolerance_g=10.):
        calibration = json.loads(Path(calibration_path).read_text(encoding="utf-8"))
        self.offset = float(calibration["zero_offset"])
        self.factor = float(calibration["calibration_factor"])
        if not math.isfinite(self.offset) or not math.isfinite(self.factor) or self.factor == 0:
            raise ValueError("Invalid HX711 zero calibration")
        self.tolerance_g = float(tolerance_g)
        self.session = None
        self.locked = False
        self.since = None
        self.weight_g = None
        self.status = "ready"

    def arm(self, session, since=None):
        self.session = str(session)
        self.since = since
        self.locked = True
        self.weight_g = None
        self.status = "waiting_stable"

    def check(self, tracker, now, tof_clear):
        if self.session is None:
            return True
        plateau = tracker.current(now, since=self.since)
        if plateau is None:
            self.locked = True
            self.weight_g = None
            self.status = "waiting_stable"
            return False
        self.weight_g = (plateau.raw - self.offset) / self.factor
        if abs(self.weight_g) > self.tolerance_g:
            self.locked = True
            self.status = "not_empty"
            return False
        if not tof_clear:
            self.locked = True
            self.status = "waiting_clear"
            return False
        self.locked = False
        self.status = "ready"
        return True


class ScanPlacementGuard:
    """ADD nhac ra -> quet -> dat lai; REMOVE quet va giu ngoai gio."""

    def __init__(self, tolerance_g=10.0):
        self.tolerance_g = float(tolerance_g)
        self.reset()

    def reset(self):
        self.event_id = None
        self.lift_seen = False
        self.lift_start = None
        self.checked_at = float("-inf")
        self.status = "waiting weight reference"
        self.reference_raw = None

    def check(self, event, tracker, now, tof_clear):
        if self.event_id != event.event_id:
            self.reset()
            self.event_id = event.event_id
            self.checked_at = event.scan_request_at or now
            # Mat bang sau cua chinh giao dich, khong lay moc khi vat da nhac ra.
            self.reference_raw = event.weight_after_raw
            current = tracker.current(now)
            if (current is not None and self.reference_raw is not None and
                    abs((current.raw - self.reference_raw) / tracker.factor) <=
                    self.tolerance_g):
                self.reference_raw = current.raw
        if event.weight_before_raw is None or self.reference_raw is None:
            self.status = "waiting weight reference"
            return None
        action = event.pending_scan[0]
        if action == "add" and not self.lift_seen:
            # Hai mau valid cach nhau >=50ms, tranh mot xung rung bi coi la nhac ra.
            for row in tracker.samples_since(self.checked_at, now):
                self.checked_at = row.stamp
                removed_g = (row.raw - self.reference_raw) / tracker.factor
                if removed_g <= -self.tolerance_g:
                    if self.lift_start is None:
                        self.lift_start = row.stamp
                    elif row.stamp - self.lift_start >= .05:
                        self.lift_seen = True
                        break
                else:
                    self.lift_start = None
        if event.state != "await_scan_placement":
            self.status = "waiting GM65"
            return None
        if not tof_clear:
            self.status = "waiting ToF CLEAR"
            return None
        if action == "add" and not self.lift_seen:
            self.status = "lift product, scan, return it"
            return None
        # Quet REMOVE chu dong co the dung plateau sau CLEAR vua xac nhan,
        # mien la van MOI va on dinh. ADD/GM65 fallback van doi mau sau quet.
        since = event.clear_at if event.immediate_remove_scan else event.scan_at
        plateau = tracker.current(now, since=since)
        if plateau is None:
            self.status = "waiting stable scale"
            return None
        error_g = (plateau.raw - self.reference_raw) / tracker.factor
        if abs(error_g) > self.tolerance_g:
            self.status = ("return scanned product to cart" if action == "add" else
                           "keep scanned product outside cart")
            return None
        delta_g = (plateau.raw - event.weight_before_raw) / tracker.factor
        if ((action == "add" and delta_g < tracker.min_change_g) or
                (action == "remove" and delta_g > -tracker.min_change_g)):
            self.status = "weight direction does not match transaction"
            return None
        self.status = "scan placement confirmed"
        return delta_g


class WeightTracker:
    """Luu mau can theo thoi gian; khong doc GPIO hay camera khi giu khoa."""

    def __init__(self, factor, min_change_g=10.0, stable_spread_g=5.0,
                 sample_count=5):
        factor, min_change_g, stable_spread_g = map(
            float, (factor, min_change_g, stable_spread_g))
        if (not all(math.isfinite(value) for value in
                    (factor, min_change_g, stable_spread_g)) or
                factor == 0 or min_change_g <= 0 or stable_spread_g <= 0 or
                isinstance(sample_count, bool) or int(sample_count) != sample_count or
                sample_count < 5):
            raise ValueError("Invalid HX711 calibration or thresholds")
        self.factor = float(factor)
        self.min_change_g = float(min_change_g)
        self.stable_spread_g = float(stable_spread_g)
        self.sample_count = int(sample_count)
        # Du hon 6 giay o 80 SPS, tranh mat moc truoc khi AI dang ban.
        self.rows = deque(maxlen=512)
        # Thread HX711 ghi mau, thread chinh doc mau: khoa ngan race condition.
        self.lock = threading.Lock()
        # Moc sau cua event truoc da duoc xac nhan on dinh.
        self.last_settled = None
        self.valid_since = float("-inf")

    def mark_discontinuity(self, stamp):
        """ADC vua reset: khong ghep mau truoc/sau reset thanh can on dinh."""
        with self.lock:
            self.valid_since = max(self.valid_since, float(stamp))
            self.last_settled = None

    def append(self, raw, stamp):
        # Duoc HX711Worker goi moi khi doc xong mot mau.
        with self.lock:
            self.rows.append(WeightReading(float(stamp), int(raw)))

    def samples_since(self, since, now):
        with self.lock:
            return tuple(row for row in self.rows
                         if max(since, self.valid_since) < row.stamp <= now)

    def current(self, now, since=None):
        """Mat bang MOI, on dinh; khong doi last_settled cua giao dich."""
        with self.lock:
            rows = [row for row in self.rows if row.stamp <= now and
                    row.stamp >= self.valid_since and
                    (since is None or row.stamp > since)]
        if not rows or now - rows[-1].stamp > .20:
            return None
        stable = self._stable_rows(rows)
        if stable is None:
            return None
        stable_rows, raw = stable
        spread = ((max(row.raw for row in stable_rows) -
                   min(row.raw for row in stable_rows)) / abs(self.factor))
        return WeightPlateau(raw, rows[-1].stamp, spread)

    def _stable_rows(self, rows):
        # Prefer a contiguous, settled tail. Earlier movement inside the
        # rolling window must not delay a new plateau that already has
        # 5 samples spanning 0.35s. Never join across a dropout or a spike.
        if rows:
            tail = []
            low = high = rows[-1].raw
            latest = rows[-1].stamp
            for row in reversed(rows):
                # A loaded Pi can deliver only 4-6 valid samples/s. A clean
                # longer tail still supplies five real samples; never relax
                # freshness, continuity, minimum span or the 5g spread.
                if row.stamp < latest - 1.25:
                    break
                if tail and not 0 < tail[-1].stamp - row.stamp <= .25:
                    break
                low, high = min(low, row.raw), max(high, row.raw)
                if (high - low) / abs(self.factor) > self.stable_spread_g:
                    break
                tail.append(row)
            if (len(tail) >= self.sample_count and
                    tail[0].stamp - tail[-1].stamp >= .35):
                return tuple(reversed(tail)), float(statistics.median(row.raw for row in tail))
        stable = self._stable_window(rows, .55)
        if stable is not None or not rows:
            return stable
        # O toc do doc thuc te 10-13 SPS, mot mau loi co the lam cua so
        # 0.55s thieu mau. Mo rong lich su, KHONG giam so mau/thoi gian hay
        # tang dung sai. Chi cho phep mot mau le, ba mau cuoi phai sach.
        window = [row for row in rows if row.stamp >= rows[-1].stamp - .75]
        stable = self._stable_window(window, .75)
        if stable is None:
            return None
        inliers, _ = stable
        if (len(window) - len(inliers) > 1 or
                len(inliers) < .8 * len(window) or
                any(b.stamp - a.stamp > .25 for a, b in zip(window, window[1:]))):
            return None
        return stable

    def _stable_window(self, rows, seconds):
        """Tra cac mau cua plateau hop le va trung vi raw.

        HX711 co the cho mot mau raw dot bien khi xung SCK bi tre. Khong bo
        qua mot cua so bi rung, va khong lay trung vi cua ca cua so neu co
        nhieu moc can khac nhau. Chi loai mau le khi co du mot cum gan nhau,
        cum do keo dai du thoi gian, va ba mau moi nhat van thuoc cum do.
        Dieu kien mau moi nhat ngan viec giu lai plateau cu trong khi can
        dang doi.
        """
        if not rows:
            return None
        rows = [row for row in rows if row.stamp >= rows[-1].stamp - seconds]
        if any(not 0 < b.stamp - a.stamp <= .25 for a, b in zip(rows, rows[1:])):
            return None
        # Du 5 mau chua du: o 80 SPS chung co the chi dai khoang 50 ms.
        # Can ca so mau lan thoi gian toi thieu 0.35 giay.
        if (len(rows) < self.sample_count or
                rows[-1].stamp - rows[0].stamp < .35):
            return None
        # Lay tam cum tu cac mau moi nhat de true plateau moi, khong phai
        # plateau cu, duoc uu tien khi can vua thay doi.
        tail = rows[-min(3, len(rows)):]
        center = statistics.median(row.raw for row in tail)
        limit_raw = abs(self.factor) * self.stable_spread_g
        inliers = [row for row in rows
                   if abs(row.raw - center) <= limit_raw]
        # Khong chap nhan khi mot trong ba mau moi nhat van dang loi/rung.
        if (len(inliers) < self.sample_count or len(rows) - len(inliers) > 1 or
                len(inliers) < .8 * len(rows) or any(
                    abs(row.raw - center) > limit_raw for row in tail)):
            return None
        if inliers[-1].stamp - inliers[0].stamp < .35:
            return None
        # He so hieu chuan co the am, nen dung abs khi tinh do dao dong.
        spread_g = (max(row.raw for row in inliers) -
                    min(row.raw for row in inliers)) / abs(self.factor)
        if spread_g > self.stable_spread_g:
            return None
        return tuple(inliers), float(statistics.median(row.raw for row in inliers))

    def _stable(self, rows):
        # Tuong thich voi cac caller cu: chi tra trung vi raw.
        stable = self._stable_rows(rows)
        return stable[1] if stable is not None else None

    def before_info(self, enter_at, after_stamp=None):
        """Tim mat bang can on dinh gan nhat truoc ENTER, tra (raw, stamp).

        Tay di nhanh co the lam can rung truoc khi ToF xac nhan ENTER.
        Khong lay lai moc can cu cua event truoc do.
        """
        # Mau o ngay sau CLEAR cu van co the la moc can tot cho event moi.
        # Khong cat them 0.20s, vi thao tac nhanh se lam thieu mau on dinh.
        floor = enter_at - 1.8
        if after_stamp is not None:
            floor = max(floor, after_stamp)
        with self.lock:
            floor = max(floor, self.valid_since)
            rows = [row for row in self.rows
                    if floor <= row.stamp <= enter_at - .10]
            settled = self.last_settled
        # Quet tu mau moi ve mau cu de chon mat bang gan ENTER nhat.
        for end in reversed(rows):
            if enter_at - end.stamp > 1.25:
                break
            window = [row for row in rows
                      if end.stamp - 1.25 <= row.stamp <= end.stamp]
            baseline = self._stable(window)
            if baseline is not None:
                return baseline, end.stamp
        # Hai event gan nhau co the khong du 0.35s mau. Dung moc on dinh
        # cua event truoc neu co mau moi truoc ENTER chung minh can chua doi.
        if (after_stamp is not None and settled is not None and
                settled[2] == after_stamp and rows):
            raw, settled_at, _ = settled
            recent = [row for row in rows
                      if row.stamp >= settled_at and
                      enter_at - row.stamp <= .50]
            # Hai mau gan ENTER nhat phai cung khop; khong lay mot mau khop cu
            # neu mau moi nhat da cho thay tai trong dang doi.
            if (len(recent) >= 2 and
                    all(abs(row.raw - raw) / abs(self.factor) <=
                        self.stable_spread_g for row in recent[-2:])):
                return raw, recent[-1].stamp
        return None

    def before(self, enter_at, after_stamp=None):
        # Ban rut gon chi tra raw, khong tra thoi diem cua mat bang.
        result = self.before_info(enter_at, after_stamp)
        return result[0] if result is not None else None

    def diagnose_before(self, enter_at, after_stamp=None):
        """Giai thich vi sao khong co moc truoc; khong doi quyet dinh gio."""
        with self.lock:
            history = tuple(self.rows)
            valid_since = self.valid_since
        if not history:
            return "no HX711 samples"
        floor = enter_at - 1.8
        if after_stamp is not None:
            floor = max(floor, after_stamp)
        floor = max(floor, valid_since)
        eligible = [row for row in history
                    if floor <= row.stamp <= enter_at - .10]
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
        rate = (len(recent) - 1) / span if span > 0 else 0.0
        return (f"{reason}; latest pre-ENTER age {age:.2f}s; "
                f"{len(recent)} samples/{span:.2f}s; "
                f"observed {rate:.1f} samples/s; "
                f"spread {spread_g:.1f}g (limit {self.stable_spread_g:.1f}g); "
                f"latest sample age {latest_age:.2f}s")

    def trace_before(self, enter_at, max_points=20):
        """In dien bien can quanh ENTER de debug; khong doi quyet dinh."""
        with self.lock:
            rows = [row for row in self.rows
                    if enter_at - 1.8 <= row.stamp <= enter_at + .2]
        if not rows:
            return "no samples near ENTER"
        if len(rows) > max_points:
            indices = sorted({round(i * (len(rows) - 1) / (max_points - 1))
                              for i in range(max_points)})
            rows = [rows[index] for index in indices]
        origin = rows[0].raw
        samples = ", ".join(
            f"{row.stamp - enter_at:+.2f}s:{(row.raw - origin) / self.factor:+.1f}g"
            for row in rows)
        return f"origin {origin:.0f} raw | {samples}"

    def after(self, clear_at, before_raw, now, remember=True):
        # remember=False: thread thu anh chi xem can da on dinh chua,
        # khong duoc thay moc last_settled cua luong quyet dinh gio.
        # Su dung mau MOI sau CLEAR ngay khi du 5 mau/0.35s on dinh.
        # Khong doi them 0.25s co dinh truoc khi bat dau cua so.
        if before_raw is None or now < clear_at + .35:
            return None
        with self.lock:
            rows = [row for row in self.rows
                    if row.stamp > clear_at and self.valid_since <= row.stamp <= now]
        if not rows or rows[-1].stamp < now - .20:
            # Mau qua cu: khong coi la ket qua can hien tai.
            return None
        stable = self._stable_rows(rows)
        if stable is None:
            return None
        stable_rows, after_raw = stable
        spread = (max(row.raw for row in stable_rows) -
                  min(row.raw for row in stable_rows)) / abs(self.factor)
        delta_g = (after_raw - before_raw) / self.factor
        # factor am van dung: chia co dau de tai tang cho delta_g duong.
        direction = ("add" if delta_g >= self.min_change_g else
                     "remove" if delta_g <= -self.min_change_g else "unchanged")
        if remember:
            with self.lock:
                self.last_settled = (after_raw, rows[-1].stamp, clear_at)
        return WeightResult(direction, delta_g, before_raw, after_raw, spread)

    def provisional_direction(self, clear_at, before_raw, now):
        """Doan som huong can de sap lich AI; KHONG dung de sua gio."""
        if before_raw is None or now < clear_at + .20:
            return None
        with self.lock:
            rows = [row for row in self.rows
                    if max(clear_at + .05, self.valid_since) <= row.stamp <= now and
                    row.stamp >= now - .25]
        if len(rows) < 2 or rows[-1].stamp < now - .15:
            return None
        delta_g = (statistics.median(row.raw for row in rows[-3:]) -
                   before_raw) / self.factor
        if delta_g <= -1.5 * self.min_change_g:
            return "remove"
        if delta_g >= 1.5 * self.min_change_g:
            return "add"
        return None

    def healthy(self, now):
        # Co mau moi trong 2 giay gan day thi coi luong doc can con song.
        with self.lock:
            return bool(self.rows and self.rows[-1].stamp >= self.valid_since
                        and now - self.rows[-1].stamp <= 2.0)


class HX711Worker:
    # Lop nay moi truy cap GPIO that. WeightTracker phia tren chi xu ly so lieu.
    def __init__(self, calibration_path, min_change_g=10.0,
                 stable_spread_g=5.0, start_thread=True, sample_callback=None,
                 status_callback=None, frame_clock=None):
        calibration = json.loads(Path(calibration_path).read_text(encoding="utf-8"))
        self.dt_pin = int(calibration["dt_pin"])
        self.sck_pin = int(calibration["sck_pin"])
        if self.dt_pin == self.sck_pin:
            raise ValueError("HX711 DT and SCK must use different GPIO pins")
        self.tracker = WeightTracker(calibration["calibration_factor"],
                                     min_change_g, stable_spread_g)
        self.gpio_lock = None
        if os.name == "posix":
            import fcntl
            pins = sorted((self.dt_pin, self.sck_pin))
            lock_path = Path(calibration_path).resolve().parent / f".hx711_bcm{pins[0]}_bcm{pins[1]}.lock"
            lock = lock_path.open("a+", encoding="ascii")
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                lock.seek(0)
                owner = lock.read().strip()
                lock.close()
                raise RuntimeError(f"HX711 GPIO already owned by another reader (pid {owner}); stop it first") from exc
            lock.seek(0)
            lock.truncate()
            lock.write(str(os.getpid()))
            lock.flush()
            self.gpio_lock = lock
        # Chi import tren Pi; test logic WeightTracker van chay duoc tren Windows.
        try:
            import RPi.GPIO as GPIO
            self.gpio = GPIO
            GPIO.setwarnings(False)
            GPIO.setmode(GPIO.BCM)
            GPIO.setup(self.dt_pin, GPIO.IN)
            GPIO.setup(self.sck_pin, GPIO.OUT, initial=GPIO.LOW)
        except BaseException:
            if self.gpio_lock is not None:
                self.gpio_lock.close()
            raise
        self.stopping = threading.Event()
        self.last_error = None
        self.clock_faults = 0
        self.ready_timeouts = 0
        self.adc_resets = 0
        self.saturated_samples = 0
        self.settle_until = float("-inf")
        self.discarded_settling = 0
        self.sample_callback, self.status_callback = sample_callback, status_callback
        self.frame_clock = frame_clock
        self.thread = None
        # Thread rieng doc can lien tuc, khong chan vong xu ly camera/ToF.
        if start_thread:
            self.thread = threading.Thread(target=self._run, name="hx711", daemon=True)
            self.thread.start()

    def _reset_adc(self):
        """Re-enter channel A/128 and invalidate samples until ADC settles."""
        try:
            self.gpio.output(self.sck_pin, self.gpio.HIGH)
            time.sleep(.0001)
        finally:
            self.gpio.output(self.sck_pin, self.gpio.LOW)
        self.adc_resets = getattr(self, "adc_resets", 0) + 1
        # 400ms is required at 10 SPS; do not infer RATE from host timings.
        self.settle_until = time.monotonic() + .40
        if hasattr(self, "tracker"):
            self.tracker.mark_discontinuity(self.settle_until)

    def _clock(self, read_bit):
        # HX711: SCK HIGH toi da 50 us; tren 60 us co the vao power-down.
        # Linux co the tam dung thread giua xung khi AI/I2C dang ban.
        # Do ca lenh GPIO de co gioi han bao thu, khong tin mau bi tre.
        gpio = self.gpio
        started = time.perf_counter_ns()
        try:
            gpio.output(self.sck_pin, gpio.HIGH)
        finally:
            gpio.output(self.sck_pin, gpio.LOW)
        elapsed = time.perf_counter_ns() - started
        if elapsed > 50_000:
            self.clock_faults += 1
            # Bo frame dang doc va reset gain/channel ve A/128.
            # Khong tiep tuc dich bit vi ADC co the da reset giua frame.
            self._reset_adc()
            raise TimeoutError(f"HX711 clock overrun {elapsed / 1000:.0f}us; sample discarded")
        # Lay bit khi SCK da LOW: DOUT van giu bit den xung tiep theo.
        # Giam thoi gian HIGH va cho du lieu co thoi gian truyen qua day GPIO.
        # Linux drivers/iio/adc/hx711.c cung lay mau sau canh xuong nay.
        return gpio.input(self.dt_pin) if read_bit else 0

    def _read_one(self):
        # HX711 keo DOUT xuong LOW khi co du lieu; cho toi da 1 giay.
        gpio = self.gpio
        gpio.output(self.sck_pin, gpio.LOW)
        deadline = time.monotonic() + 1.0
        while gpio.input(self.dt_pin) == gpio.HIGH:
            if self.stopping.is_set():
                return None
            if time.monotonic() >= deadline:
                self.ready_timeouts = getattr(self, "ready_timeouts", 0) + 1
                self._reset_adc()
                raise TimeoutError("HX711 DOUT did not become ready; ADC reset")
            if self.stopping.wait(.001):
                return None
        value = 0
        try:
            frame_clock = getattr(self, "frame_clock", None)
            if frame_clock is not None:
                try:
                    value = frame_clock.read_frame()
                except TimeoutError:
                    self.clock_faults += 1
                    self._reset_adc()
                    raise
                if value is None:
                    return None
            else:
                # Legacy Python clock for V2 and explicit diagnostic mode.
                for _ in range(24):
                    value = (value << 1) | self._clock(True)
                self._clock(False)
        finally:
            gpio.output(self.sck_pin, gpio.LOW)
        # Chuyen so 24-bit co dau sang int Python (tuong tu sign extension C).
        if value in (0x7fffff, 0x800000):
            self.saturated_samples = getattr(self, "saturated_samples", 0) + 1
            if hasattr(self, "tracker"):
                self.tracker.mark_discontinuity(time.monotonic())
            raise ValueError("HX711 ADC saturated; check load cell and wiring")
        return value - (1 << 24) if value & 0x800000 else value

    def _run(self):
        # Resume promptly after a reset to drain settling conversions. GPIO
        # errors retain a bounded retry delay to avoid a busy error loop.
        while not self.stopping.is_set():
            retry_delay = 0.
            try:
                value = self._read_one()
                if value is not None:
                    frame_clock = getattr(self, "frame_clock", None)
                    stamp = getattr(frame_clock, "last_sample_stamp", None)
                    if stamp is None:
                        stamp = time.monotonic()
                    if not isinstance(stamp, (int,float)) or not math.isfinite(stamp):
                        raise ValueError("Invalid HX711 capture timestamp")
                    if stamp >= self.settle_until:
                        self.tracker.append(value, stamp)
                        self.last_error = None
                        callback = getattr(self, "sample_callback", None)
                        if callback:
                            callback(value, stamp, self.tracker.valid_since)
                    else:
                        self.discarded_settling += 1
            except TimeoutError as exc:
                self.last_error = str(exc)
                retry_delay = .005
            except Exception as exc:
                self.last_error = str(exc)
                if hasattr(self, "tracker"):
                    self.tracker.mark_discontinuity(time.monotonic())
                retry_delay = .10
            callback = getattr(self, "status_callback", None)
            if callback:
                callback(self)
            if retry_delay:
                self.stopping.wait(retry_delay)

    def close(self):
        # Dung thread truoc, sau do tra GPIO ve trang thai an toan.
        self.stopping.set()
        if self.thread is not None:
            self.thread.join(timeout=2.0)
        try:
            self.gpio.output(self.sck_pin, self.gpio.LOW)
            frame_clock = getattr(self, "frame_clock", None)
            if frame_clock is not None:
                frame_clock.close()
            self.gpio.cleanup((self.dt_pin, self.sck_pin))
        finally:
            if getattr(self, "gpio_lock", None) is not None:
                self.gpio_lock.close()
                self.gpio_lock = None
