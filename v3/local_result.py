"""Offline, one-item result from passage identity and fresh stable HX711 change."""
from dataclasses import dataclass, field
import json
import math
from pathlib import Path

from gm65_tof_dual_online_v2 import hand_item_gap
from product_labels import CLASS_NAMES_11
from weight_phase import WeightPhase,CaptureWindow
from fusion_weight import WeightResult
from frame_quality import EVIDENCE_GAP


def load_weights(path, class_names=None):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    values = data.get("weights_by_model_class", {})
    products = [name for name in (class_names or CLASS_NAMES_11) if name != "tay"]
    if (not isinstance(values, dict) or data.get("unit") != "g"
            or not set(products) <= set(values)
            or (class_names is None and set(values) != set(products))):
        raise ValueError("Local weights must list all model product classes, unit g")
    if any(isinstance(value, bool) or not isinstance(value, (int, float))
           or not math.isfinite(value) or value <= 0 for value in values.values()):
        raise ValueError("Invalid local product weight")
    return {name: values[name] for name in products}


@dataclass
class Passage:
    number: int
    started: float
    before_raw: float | None
    clear_at: float | None = None
    labels: dict = field(default_factory=dict)
    cameras: set = field(default_factory=set)
    invalid: str | None = None
    support: dict = field(default_factory=dict)
    evidence_floor: float = float('-inf')
    observed_frames: set = field(default_factory=set)
    multi_frames: set = field(default_factory=set)
    capture_focus: object = None


@dataclass(frozen=True)
class LocalOutcome:
    """Typed local evidence. This is NOT a committed server cart mutation."""
    number: int
    started: float
    completed_at: float
    epoch: float
    before_raw: float | None
    after_raw: float | None
    after_stamp: float | None
    clear_at: float | None
    label: str | None
    confidence: float
    direction: str | None
    delta_g: float | None
    identified: bool
    reason: str


class LocalResult:
    def __init__(self, weights, confidence=.8, tolerance_g=10., timeout=8., class_names=None,
                 max_duration=12., trace=False, pre_seconds=.35, identity_max_clear_age=None,
                 transient_clear_seconds=0., weight_guided=False, product_only=False,
                 confirm_while_trigger=False, verify_product_weight=True,
                 min_identity_frames=2, require_both_views=True,
                 retain_add_candidates=False, reuse_confirmed_baseline=False,
                 recovery_grace=None):
        if isinstance(min_identity_frames,bool) or min_identity_frames not in (1,2):
            raise ValueError('Identity frames must be 1 or 2')
        self.weights, self.confidence = weights, confidence
        self.names = list(class_names or CLASS_NAMES_11)
        self.tolerance_g, self.timeout = tolerance_g, timeout
        self.max_duration = max_duration
        self.trace = trace
        self.pre_seconds = pre_seconds
        self.identity_max_clear_age = identity_max_clear_age
        self.transient_clear_seconds = transient_clear_seconds
        self.weight_phase = WeightPhase() if weight_guided else None
        self.product_only = product_only
        self.confirm_while_trigger = confirm_while_trigger
        self.verify_product_weight = verify_product_weight
        self.min_identity_frames = min_identity_frames
        self.require_both_views = require_both_views
        self.retain_add_candidates = retain_add_candidates
        self.reuse_confirmed_baseline = reuse_confirmed_baseline
        self.recovery_grace = recovery_grace
        self.committed_baseline = None
        self.await_clear = False
        self.event = None
        self.number = 0
        self.confirmed_actions = {'add':0,'remove':0}
        self.status = "Chờ bỏ hàng qua ToF"
        self.ready_plateau = None
        self.last_clear_at = None
        self.last_outcome = None

    def take_outcome(self):
        outcome, self.last_outcome = self.last_outcome, None
        return outcome

    def reset_context(self):
        """Discard visual/scale proofs across sessions or an online hold.

        Keep the monotonically increasing passage number: an in-flight worker
        must never collide with a new passage's buffer token.
        """
        self.event = None
        self.await_clear = False
        self.committed_baseline = self.ready_plateau = None
        self.last_clear_at = None
        self.last_outcome = None

    def _outcome(self, event, tracker, now, reason, identified=False, reading=None):
        plateau = tracker.current(now, since=event.started)
        epoch = getattr(tracker, 'valid_since', float('-inf'))
        valid = (plateau is not None and event.before_raw is not None
                 and epoch <= event.started and tracker.healthy(now))
        if reading is None and valid:
            delta = (plateau.raw-event.before_raw)/tracker.factor
            direction = ('add' if delta >= tracker.min_change_g else
                         'remove' if delta <= -tracker.min_change_g else 'unchanged')
            reading = WeightResult(direction,delta,event.before_raw,plateau.raw,plateau.spread_g)
        label = next(iter(event.labels)) if len(event.labels) == 1 else None
        self.last_outcome = LocalOutcome(event.number,event.started,now,epoch,
            event.before_raw, reading.after_raw if reading else None,
            plateau.stamp if valid else None,event.clear_at,label,
            event.labels.get(label,0.), reading.direction if reading else None,
            reading.delta_g if reading else None,identified,reason)
        labels = ', '.join(f'{name}:{score:.3f}' for name, score in event.labels.items()) or 'none'
        print(f'V3 LOCAL | #{event.number} | elapsed={now-event.started:.3f}s | '
              f'identified={identified} | labels={labels} | reason={reason}', flush=True)

    def remember_ready(self, tracker, now):
        plateau = tracker.current(now)
        if plateau:
            self.ready_plateau = (plateau, getattr(tracker, "valid_since", float('-inf')))

    def enter(self, stamp, tracker, baseline_override=None):
        if self.await_clear:
            return 'V3 PASSAGE | Đã chốt lượt; chờ ToF nhả để mở lượt tiếp theo'
        previous_message = None
        if self.event is not None:
            if self.event.clear_at is None:
                return None  # duplicate ENTER without a debounced CLEAR
            # A short ToF gap while the load is moving is not a new baseline.
            # Keep the original BEFORE/identity only when no fresh plateau
            # separates actions, the transport epoch is unchanged, and there
            # is no invalid evidence. Never extend the absolute deadline.
            gap = stamp-self.event.clear_at
            late_resume = False
            if (self.confirm_while_trigger and self.weight_phase is not None
                    and self.event.before_raw is not None and self.event.invalid is None
                    and getattr(tracker,'valid_since',float('-inf')) <= self.event.started
                    and tracker.healthy(stamp) and 0 <= gap <= 1.25
                    and stamp-self.event.started < self.max_duration
                    and tracker.before_info(stamp,self.event.clear_at) is None):
                self.weight_phase.observe(tracker,stamp)
                late_resume = any(mark[1] > self.event.clear_at for mark in self.weight_phase.marks)
            if late_resume:
                self.event.clear_at = None
                self.status = 'Đang nhận diện và đo cân'
                return f"V3 PASSAGE | #{self.event.number} | RESUME | cân đổi sau CLEAR sớm {gap:.3f}s; giữ BEFORE"
            if (0 <= gap <= self.transient_clear_seconds and self.transient_clear_seconds > 0
                    and self.event.before_raw is not None and self.event.invalid is None
                    and getattr(tracker,'valid_since',float('-inf')) <= self.event.started
                    and tracker.healthy(stamp)
                    and tracker.before_info(stamp,self.event.clear_at) is None
                    and tracker.after(self.event.clear_at,self.event.before_raw,stamp,remember=False) is None):
                self.event.clear_at = None
                self.status = 'Đang nhận diện và đo cân'
                return f"V3 PASSAGE | #{self.event.number} | RESUME | transient CLEAR {gap:.3f}s; giữ mốc BEFORE"
            old_number = self.event.number
            previous_message = self.tick(tracker, stamp-.05, True, recovery_complete=True)
            if self.event is not None:
                previous_message = (f"CHƯA XÁC NHẬN #{old_number} | "
                                    "ENTER mới trước khi đủ bằng chứng; đã đóng lượt cũ")
                self._outcome(self.event,tracker,stamp,'new_enter_before_completion')
                self.event = None
        self.number += 1
        baseline = tracker.before_info(stamp, self.last_clear_at)
        if baseline is None and self.reuse_confirmed_baseline:
            baseline = self._verified_committed_before(tracker,stamp)
        if baseline is None and baseline_override is not None:
            raw, before_stamp, epoch = baseline_override
            if (epoch == getattr(tracker,'valid_since',float('-inf'))
                    and .10-1e-6 <= stamp-before_stamp <= 1.25
                    and (self.last_clear_at is None or before_stamp > self.last_clear_at)):
                baseline = (raw,before_stamp)
        if baseline is None and self.ready_plateau is not None:
            plateau, epoch = self.ready_plateau
            rows = tracker.samples_since(plateau.stamp - .5, stamp - .1)
            if (0 <= stamp-plateau.stamp <= 1.25
                    and (self.last_clear_at is None or plateau.stamp > self.last_clear_at)
                    and epoch == getattr(tracker, "valid_since", float('-inf'))
                    and len(rows) >= 2 and stamp-rows[-1].stamp <= .5
                    and all(abs(row.raw-plateau.raw)/abs(tracker.factor) <= tracker.stable_spread_g
                            for row in rows[-2:])):
                baseline = (plateau.raw, plateau.stamp)
        self.event = Passage(self.number, stamp, baseline[0] if baseline else None)
        self.event.evidence_floor = max(stamp-self.pre_seconds,
                                       getattr(tracker,'valid_since',float('-inf')),
                                       self.last_clear_at if self.last_clear_at is not None else float('-inf'))
        if self.weight_phase is not None:
            self.weight_phase.begin(self.number,stamp,self.event.before_raw,
                                    getattr(tracker,'valid_since',float('-inf')),
                                    capture_floor=self.event.evidence_floor if baseline_override is not None else stamp)
        self.status = "Đang nhận diện và đo cân"
        if self.trace:
            print(f"V3 PASSAGE | #{self.number} | ENTER {stamp:.3f} | "
                  f"baseline={'OK' if baseline else 'MISSING'} | "
                  f"before_stamp={baseline[1] if baseline else None}", flush=True)
        return previous_message

    def clear(self, stamp):
        self.await_clear = False
        self.last_clear_at = stamp
        if self.event:
            self.event.clear_at = stamp

    def _verified_committed_before(self,tracker,stamp):
        if self.committed_baseline is None or self.last_clear_at is None:
            return None
        raw,settled_at,epoch = self.committed_baseline
        if (epoch != tracker.valid_since or not 0 <= stamp-settled_at <= 1.25
                or not tracker.healthy(stamp)):
            return None
        rows = tracker.samples_since(settled_at,stamp-.10)
        recent = [row for row in rows if row.stamp > self.last_clear_at]
        if (len(recent) < 2 or stamp-recent[-1].stamp > .50
                or not 0 < rows[0].stamp-settled_at <= .25
                or any(not 0 < b.stamp-a.stamp <= .25 for a,b in zip(rows,rows[1:]))
                or any(abs(row.raw-raw)/abs(tracker.factor) > tracker.stable_spread_g for row in rows)):
            return None
        if self.trace:
            print(f'V3 BASELINE | reused confirmed AFTER | {len(recent)} fresh matching samples after CLEAR',flush=True)
        return raw,recent[-1].stamp

    def capture_window(self, tracker, now):
        if self.event is None or self.weight_phase is None:
            return None
        self.weight_phase.observe(tracker,now)
        window = self.weight_phase.window(tracker,now,self.event.clear_at)
        if window is not None:
            if self.retain_add_candidates and window.direction == 'add':
                # Above-camera ToF sees the object before it lands. A delayed
                # load change must not erase its earlier moving-object image.
                window = CaptureWindow(window.direction,window.anchor,self.event.started,window.end)
            self.event.capture_focus = window
            self._refresh_evidence()
        return window

    def _inside_focus(self, key):
        focus = self.event.capture_focus
        return focus is None or focus.start <= key[2] <= focus.end

    def eligible_support(self, label):
        return {key:score for key,score in self.event.support.get(label,{}).items()
                if self._inside_focus(key)} if self.event else {}

    def _refresh_evidence(self):
        event = self.event
        event.cameras = {key[0] for key in event.observed_frames if self._inside_focus(key)}
        event.labels = {label:max(eligible.values()) for label in event.support
                        if (eligible := self.eligible_support(label)) and max(eligible.values()) >= self.confidence}
        multi_reason = 'Có nhiều sản phẩm trong cùng lượt'
        conflict_reason = 'Hai góc/khung hình nhận diện khác sản phẩm'
        if event.invalid in (multi_reason,conflict_reason):
            event.invalid = None
        if event.invalid is None:
            if any(self._inside_focus(key) for key in event.multi_frames):
                event.invalid = multi_reason
            elif len(event.labels) > 1:
                event.invalid = conflict_reason

    def observe(self, source, packet, rows, now, buffer_token=None):
        event = self.event
        if (event is None or packet.stamp < event.started - (self.pre_seconds if buffer_token is not None else .15)
                or packet.stamp <= event.evidence_floor
                or (buffer_token is not None and buffer_token != event.number)
                or (buffer_token is None and not 0 <= now - packet.stamp <= 2.)
                or packet.stamp > now
                or (event.clear_at is not None and packet.stamp > event.clear_at + 1.5)):
            return
        frame_key = (source,packet.sequence,packet.stamp)
        event.observed_frames.add(frame_key)
        self._refresh_evidence()
        if source == "cart":
            detections = [(self.names[class_id], score, (x, y, x+w, y+h))
                          for (x, y, w, h), class_id, score in rows]
        else:
            detections = rows
        hands = [box for label, score, box in detections if label == "tay" and score >= .55]
        support_threshold = min(.65, self.confidence)
        if self.trace:
            for label, score, box in detections:
                if label in self.weights and .5 <= score < support_threshold:
                    print(f"V3 REJECT | #{event.number} | {source} frame={packet.sequence} | "
                          f"{label} score={score:.5f} < support={support_threshold:.2f}",flush=True)
        products = [(label, score, box) for label, score, box in detections
                    if label in self.names and label != "tay" and score >= support_threshold]
        if hands and not self.product_only:
            height, width = packet.frame.shape[:2]
            if self.trace:
                for label, score, box in products:
                    gap = min(hand_item_gap(hand, box, width, height) for hand in hands)
                    if gap > .05:
                        print(f"V3 REJECT | #{event.number} | {source} frame={packet.sequence} | "
                              f"{label} score={score:.5f} | hand/item gap={gap:.3f} > .05",flush=True)
            products = [(label, score, box) for label, score, box in products
                        if any(hand_item_gap(hand, box, width, height) <= .05 for hand in hands)]
        elif not self.product_only and event.labels and event.clear_at is not None and packet.stamp > event.clear_at:
            # After passage, an old item visible at the bottom is not new evidence.
            if self.trace and products:
                print(f"V3 REJECT | #{event.number} | {source} frame={packet.sequence} | "
                      "no hand after CLEAR; cannot use static basket item as second evidence",flush=True)
            return
        strong = [(label, score, box) for label, score, box in products if score >= self.confidence]
        if len(strong) > 1:
            event.multi_frames.add(frame_key)
        for label, score, _ in products:
            support = event.support.setdefault(label, {})
            key = (source, packet.sequence, packet.stamp)
            added = key not in support
            support[key] = max(support.get(key, 0), score)
            if score >= self.confidence:
                event.labels[label] = max(event.labels.get(label, 0), score)
            if added and self.trace:
                print(f"V3 EVIDENCE | #{event.number} | {source} | {label} {score:.2f} | "
                      f"{'BUFFER' if buffer_token is not None else 'LIVE'} | "
                      f"frame={packet.sequence} | t={packet.stamp-event.started:+.3f}s | "
                      f"hits={self.identity_hits(label)}", flush=True)
        self._refresh_evidence()
        if event.invalid:
            self.status = "CHƯA XÁC NHẬN: " + event.invalid
        elif event.labels:
            label = next(iter(event.labels))
            self.status = f"ỨNG VIÊN: {label} {event.labels[label]:.2f} | chờ cân ổn định"

    def invalidate(self, reason):
        if self.event:
            self.event.invalid = reason

    def identity_hits(self, label):
        if self.event is None:
            return 0
        accepted = []
        for (source, sequence, stamp), score in sorted(self.eligible_support(label).items(),
                                                      key=lambda row: row[0][2]):
            if all(other_source != source or abs(stamp-other_stamp) >= EVIDENCE_GAP-1e-6
                   for other_source, _, other_stamp in accepted):
                accepted.append((source, sequence, stamp))
        return len(accepted)

    def identity_ready(self):
        event = self.event
        if (event is None or event.invalid is not None or len(event.labels) != 1
                or not self.views_ready()
                or self.identity_hits(next(iter(event.labels))) < self.min_identity_frames):
            return False
        if self.identity_max_clear_age is not None and event.clear_at is not None:
            if (self.retain_add_candidates and event.capture_focus is not None
                    and event.capture_focus.direction == 'add'):
                return True  # Same bounded turn; the image can precede a slow landing.
            label = next(iter(event.labels))
            newest = max((key[2] for key in self.eligible_support(label)),default=float('-inf'))
            reference = event.capture_focus.anchor if event.capture_focus is not None else event.clear_at
            return newest >= reference-self.identity_max_clear_age
        return True

    def views_ready(self):
        return bool(self.event and (self.event.cameras == {'cart','gate'} if self.require_both_views
                                   else self.event.cameras))

    def tick(self, tracker, now, tof_clear, recovery_complete=False):
        event = self.event
        if event is None or event.clear_at is None and not self.confirm_while_trigger:
            if event is None or now-event.started < self.max_duration:
                return None
        if now-event.started >= self.max_duration:
            self.status = f"CHƯA XÁC NHẬN #{event.number} | Quá thời gian một lượt; cần thực hiện lại"
            self._outcome(event,tracker,now,'passage_timeout')
            self.event = None
            return self.status
        if self.weight_phase is not None:
            self.capture_window(tracker,now)
        reason = event.invalid
        terminal_weight_fault = False
        reading = None
        if reason is None:
            if event.before_raw is None:
                reason = "Thiếu mốc cân ổn định trước khi bỏ hàng"
                terminal_weight_fault = True
            elif getattr(tracker, "valid_since", float('-inf')) > event.started:
                reason = "Cân bị gián đoạn/reset ADC trong lượt; cần thực hiện lại"
                terminal_weight_fault = True
            elif not tracker.healthy(now):
                reason = "Chưa có tín hiệu cân mới"
            elif not tof_clear and not self.confirm_while_trigger:
                reason = "Chờ tay/hàng rời vùng ToF"
            else:
                if self.confirm_while_trigger:
                    plateau = tracker.current(now,since=event.started)
                    if plateau is not None:
                        delta = (plateau.raw-event.before_raw)/tracker.factor
                        direction = ('add' if delta >= tracker.min_change_g else
                                     'remove' if delta <= -tracker.min_change_g else 'unchanged')
                        reading = WeightResult(direction,delta,event.before_raw,plateau.raw,plateau.spread_g)
                else:
                    reading = (self.weight_phase.settled_after_clear(tracker,event.clear_at,now)
                               if self.weight_phase is not None else None)
                    reading = reading or tracker.after(event.clear_at, event.before_raw, now, remember=False)
                if reading is None:
                    reason = "Chờ cân ổn định"
        if reading is not None and reading.direction == "unchanged":
            # Seeing a product before it lands must not finalize a zero delta.
            if (event.clear_at is not None and tof_clear and not event.support
                    and event.cameras == {"cart", "gate"} and recovery_complete):
                self.status = f"KHÔNG THAY ĐỔI | cân {reading.delta_g:+.1f} g"
                self._outcome(event,tracker,now,'unchanged',reading=reading)
                self.event = None
                return self.status
            reason = "Chờ hàng đặt xuống cân hoặc được lấy ra"
        if reading is not None and reason is None:
            if not self.views_ready():
                reason = "Chờ kết quả góc camera còn lại"
            elif len(event.labels) != 1:
                reason = "Chưa nhận diện rõ sản phẩm"
            elif self.identity_hits(next(iter(event.labels))) < self.min_identity_frames:
                reason = "Chờ ảnh thứ hai xác nhận cùng sản phẩm (live/buffer)"
            elif not self.identity_ready():
                reason = "Chờ ảnh sản phẩm gần cuối lượt chậm"
            else:
                label = next(iter(event.labels))
                expected = self.weights.get(label)
                if self.verify_product_weight and (expected is None or abs(abs(reading.delta_g) - expected) > self.tolerance_g):
                    reason = f"Cân {reading.delta_g:+.1f} g không khớp {label} ({expected} g)"
                else:
                    action = "BỎ VÀO" if reading.direction == "add" else "LẤY RA"
                    self.confirmed_actions[reading.direction] += 1
                    if self.reuse_confirmed_baseline and self.confirm_while_trigger:
                        self.committed_baseline = (reading.after_raw,plateau.stamp,tracker.valid_since)
                    self.await_clear = not tof_clear
                    self._outcome(event,tracker,now,'local_identity_and_weight',True,reading)
                    self.status = (f"KẾT QUẢ #{event.number} | {action}: {label} | "
                                   f"{reading.delta_g:+.1f} g | AI {event.labels[label]:.2f} | "
                                   f"{'bằng chứng' if self.min_identity_frames == 1 else 'khớp'} "
                                   f"{self.identity_hits(label)} ảnh | "
                                   f"ENTER→kết quả {now-event.started:.2f}s")
                    self.event = None
                    return self.status
        candidate = (f"{next(iter(event.labels))} | " if len(event.labels) == 1 else "")
        self.status = "CHƯA XÁC NHẬN: " + candidate + (reason or "Chờ dữ liệu")
        # Once every bounded recovery job has finished, an additional fixed
        # eight-second wait cannot create visual evidence. Do not cut short a
        # pending invoke, unstable load, late landing, or an obstructed ToF.
        exhausted = (self.recovery_grace is not None and recovery_complete
                     and event.clear_at is not None and tof_clear
                     and now-event.clear_at >= self.recovery_grace
                     and tracker.healthy(now)
                     and tracker.current(now, since=event.started) is not None
                     and reading is not None and reading.direction in ('add', 'remove'))
        if (terminal_weight_fault and tof_clear) or exhausted or (event.clear_at is not None and now-event.clear_at >= self.timeout):
            self._outcome(event,tracker,now,reason or 'insufficient_evidence',reading=reading)
            self.event = None
            return self.status
        return None
