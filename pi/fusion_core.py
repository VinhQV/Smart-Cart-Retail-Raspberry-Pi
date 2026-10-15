"""Pure decision logic for V2: two cameras, a three-ToF gate and HX711.

No hardware or network I/O belongs here. A camera detection is evidence, never
an instruction to change the cart. The backend acknowledges every mutation.
"""

from collections import Counter, deque
from dataclasses import dataclass, field, replace
import math
import uuid

from fusion_weight import product_weight_check, weight_matching_barcodes


@dataclass(frozen=True)
class Policy:
    basket_frames: int = 3
    cart_conf: float = .90
    gate_conf: float = .80
    occlusion_hint_conf: float = .60
    gate_hits: int = 1
    settle_seconds: float = .35
    event_seconds: float = 12.0
    scan_seconds: float = 15.0  # Chi gioi han tuoi ma quet SOM, khong timeout cho GM65.
    baseline_wait_seconds: float = 4.0
    remove_post_wait_seconds: float = 1.5
    remove_min_clear_gap_seconds: float = .30
    remove_exit_evidence_max_age_seconds: float = 5.0
    remove_exit_recent_seconds: float = .80
    occlusion_cover_fraction: float = .45
    require_weight: bool = False
    require_scan_placement: bool = False
    require_product_weight: bool = False


@dataclass(frozen=True)
class GateObservation:
    stamp: float
    label: str
    confidence: float
    with_hand: bool


@dataclass(frozen=True)
class Decision:
    event_id: str
    action: str
    barcode: str
    label: str
    confidence: float
    verification_mode: str
    evidence: str
    delta_weight_g: float | None = None
    require_current_session: bool = False


def locked_class_counts(cart, catalog):
    counts = Counter()
    for barcode, count in cart.items():
        if barcode in catalog:
            counts[catalog[barcode]["class"]] += count
    return counts


def basket_changes(event, catalog):
    """Separate newly visible locked stock from an actual ADD candidate."""
    if event.post is None:
        return []
    locked = locked_class_counts(event.cart_before, catalog)
    carried = {row.label for row in event.crossing.rows if row.with_hand}
    changes = []
    for label in set(event.baseline) | set(event.post):
        delta = event.post[label] - event.baseline[label]
        if not delta:
            continue
        if (event.weight_direction == "add" and delta > 0 and
                event.post[label] <= locked[label] and label not in carried):
            # Mon da co trong backend chi vua hien lai sau khi doi vi tri.
            # Van giu ung vien cam tren tay neu them cung SKU bi che.
            continue
        changes.append((label, delta))
    return changes


def _intersection_fraction(old, new):
    """Fraction of an old xywh box hidden by a new xywh box."""
    x1 = max(old[0], new[0])
    y1 = max(old[1], new[1])
    x2 = min(old[0] + old[2], new[0] + new[2])
    y2 = min(old[1] + old[3], new[1] + new[3])
    area = max(0, x2 - x1) * max(0, y2 - y1)
    return area / max(1, old[2] * old[3])


def _iou(first, second):
    intersection = _intersection_fraction(first, second) * max(1, first[2] * first[3])
    union = (max(1, first[2] * first[3]) +
             max(1, second[2] * second[3]) - intersection)
    return intersection / union


class StableBasket:
    """Expose counts only after identical observations repeat on fresh frames."""

    def __init__(self, frames=3):
        self.frames = frames
        self.pending = None
        self.hits = 0
        self.stable = None
        self.stable_at = 0.0

    def observe(self, counts, stamp):
        counts = Counter({key: int(value) for key, value in counts.items() if value > 0})
        if counts == self.pending:
            self.hits += 1
        else:
            self.pending, self.hits = counts, 1
        if self.hits >= self.frames:
            self.stable = counts.copy()
            self.stable_at = stamp
            return self.stable.copy()
        return None


class CrossingEvidence:
    def __init__(self, policy):
        self.policy = policy
        self.rows = deque(maxlen=80)
        self.seen = set()

    def add(self, row):
        key = (row.stamp, row.label)
        if key not in self.seen and row.confidence >= self.policy.gate_conf:
            self.rows.append(row)
            self.seen.add(key)

    def hits(self, label):
        return sum(row.label == label for row in self.rows)

    def hand_hits(self, label):
        return sum(row.label == label and row.with_hand for row in self.rows)

    def hits_since(self, label, stamp):
        return sum(row.label == label and row.stamp >= stamp for row in self.rows)

    def hand_hits_since(self, label, stamp):
        return sum(row.label == label and row.with_hand and row.stamp >= stamp
                   for row in self.rows)

    def confidence(self, label):
        return max((row.confidence for row in self.rows if row.label == label), default=0.0)

    def strongest(self):
        if not self.rows:
            return None
        return max(self.rows, key=lambda row: row.confidence)


@dataclass(frozen=True)
class CartWeightProof:
    event_id: str
    clear_at: float
    sequence: int
    stamp: float
    before: Counter
    counts: Counter
    scores: dict


@dataclass
class CartEvent:
    event_id: str
    started: float
    baseline: Counter
    cart_before: Counter
    crossing: CrossingEvidence
    baseline_valid: bool = True
    baseline_boxes: tuple = ()
    enters: int = 1
    second_enter_at: float | None = None
    second_enter_prev_clear_at: float | None = None
    clear_at: float | None = None
    exit_anchor_at: float | None = None
    post: Counter | None = None
    post_at: float = 0.0
    post_scores: dict[str, float] = field(default_factory=dict)
    post_boxes: tuple = ()
    occlusion_verified: bool = False
    occluded_add_reject_reason: str | None = None
    locked_hidden: Counter = field(default_factory=Counter)
    lock_mismatch: tuple | None = None  # (label, camera_count, backend_count)
    pending_scan: tuple | None = None  # (action, label, reason)
    early_scan: tuple | None = None  # (barcode, stamp)
    clear_processed: bool = False
    gate_ambiguous: bool = False
    gate_hints: dict[str, float] = field(default_factory=dict)
    exit_evidence: CrossingEvidence | None = None
    exit_processed: bool = False
    exit_ambiguous: bool = False
    exit_empty_hand_at: float | None = None
    post_final: bool = False
    post_exhausted: bool = False
    state: str = "observing"
    weight_direction: str | None = None
    delta_weight_g: float | None = None
    weight_before_raw: float | None = None
    weight_after_raw: float | None = None
    scan_request_at: float | None = None
    scan_at: float | None = None
    scan_decision: Decision | None = None
    immediate_remove_scan: bool = False
    cart_weight_proof: CartWeightProof | None = None
    cart_weight_conflict: bool = False


class ScanHold:
    """Khoa giao dich den khi quet xong va ToF da CLEAR; bo su kien cu."""

    def __init__(self):
        self.active = False
        self.resume_after = float("-inf")

    def update(self, scan_locked, tof_clear, now):
        if scan_locked:
            self.active = True
        elif self.active and tof_clear:
            self.active = False
            self.resume_after = now
        return self.active

    def accepts(self, stamp):
        return not self.active and stamp > self.resume_after


class FusionCoordinator:
    """One physical interaction maps to at most one backend decision."""

    def __init__(self, catalog, policy=None):
        self.catalog = {str(k): v for k, v in catalog.items()}
        self.policy = policy or Policy()
        self.event = None
        self.notice = None
        self.notice_detail = None
        self.fast_add_reason = None

    def fast_add_observation(self, event_id, clear_at, now, before, before_at,
                             after, after_at, scores, gate, raw_enter, raw_clear,
                             allow_cart_weight=False, after_sequence=None):
        """ADD nhanh: 1 CAM0 BEFORE + 1 AFTER; CAM2 cung passage neu co.

        Chua du dieu kien thi khong doi gio/trang thai gui; chi cache bang chung
        CAM0 trong event neu can mot anh xac nhan cho can nang chong lan.
        Can SQL bat buoc cho duong nhanh, ke ca catalog legacy duoc cho phep.
        allow_cart_weight chi cho phep CAM2 miss; khong bo qua nhan mau thuan.
        """
        def skip(reason):
            self.fast_add_reason = reason
            return None

        event = self.event
        if (event is None or event.event_id != event_id or event.clear_at != clear_at
                or event.state != "observing" or not self.policy.require_weight
                or event.weight_direction != "add" or event.enters != 1):
            return skip("event_not_ready")
        if now - clear_at < self.policy.settle_seconds:
            return skip("waiting_settle")
        if event.gate_ambiguous or event.exit_ambiguous or event.pending_scan:
            return skip("conflicting_gate_evidence")
        if event.cart_weight_conflict:
            return skip("cart_confirmation_disagree")
        if gate is None and not allow_cart_weight:
            return skip("weak_or_different_identity")
        if (not raw_enter <= event.started or not event.started <= raw_clear <= clear_at
                or not event.started - 1.5 <= before_at < raw_enter
                or not clear_at < after_at <= now or now - after_at > 2.0):
            return skip("stale_or_wrong_passage_frame")
        if gate is not None and (
                # ToF nam tren CAM2: vat co the xuat hien trong anh ngay truoc
                # ENTER hoac trong tail sau CLEAR. ADD dung buffer quanh passage;
                # REMOVE van dung cua so raw CLEAR nghiem ngat nhu cu.
                not max(before_at, raw_enter - .35, event.started - .5) < gate.stamp <= clear_at + .45
                or gate.stamp > now
                or raw_clear - gate.stamp > 2.0):
            return skip("stale_or_wrong_passage_frame")
        labels = set(before) | set(after)
        changes = {name: after.get(name, 0) - before.get(name, 0)
                   for name in labels if after.get(name, 0) != before.get(name, 0)}
        if gate is None:
            if len(changes) != 1 or next(iter(changes.values())) != 1:
                return skip("not_a_clean_single_add")
            label = next(iter(changes))
        else:
            label = gate.label
        if (not math.isfinite(scores.get(label, 0.))
                or scores.get(label, 0.) < self.policy.cart_conf
                or (gate is not None and (not gate.with_hand or not math.isfinite(gate.confidence)
                                          or gate.confidence < self.policy.gate_conf))):
            return skip("weak_or_different_identity")
        if changes != {label: 1}:
            return skip("not_a_clean_single_add")
        locked = locked_class_counts(event.cart_before, self.catalog)
        if (before.get(label, 0) != locked[label] or after.get(label, 0) != locked[label] + 1
                or any(before.get(name, 0) > locked[name] for name in labels if name != label)):
            return skip("before_does_not_match_locked_stock")
        if (any(row.with_hand and row.label != label for row in event.crossing.rows)
                or any(name != label and score >= self.policy.gate_conf
                       for name, score in event.gate_hints.items())):
            return skip("different_item_at_gate")
        barcodes = self._barcodes(label, "add")
        if len(barcodes) != 1:
            return skip("ambiguous_sku")
        weight_reason = product_weight_check(self.catalog[barcodes[0]], "add",
                                             event.delta_weight_g, required=True)
        if weight_reason:
            return skip(weight_reason)
        confirmation = False
        confidence = scores[label]
        if gate is None:
            candidates = weight_matching_barcodes(self.catalog, "add", event.delta_weight_g)
            proof = event.cart_weight_proof
            if proof is not None and (proof.event_id != event.event_id or proof.clear_at != clear_at):
                proof = event.cart_weight_proof = None
            # Dù catalog thay đổi, không bỏ qua nhãn đối lập đã thấy trong event.
            if proof is not None and (proof.before != before or proof.counts != after):
                event.cart_weight_conflict = True
                return skip("cart_confirmation_disagree")
            if len(candidates) > 1:
                if after_sequence is None:
                    return skip("waiting_cart_confirmation")
                if (proof is None or proof.event_id != event.event_id
                        or proof.clear_at != clear_at or now - proof.stamp > 2.):
                    event.cart_weight_proof = CartWeightProof(event.event_id, clear_at,
                        after_sequence, after_at, Counter(before), Counter(after), dict(scores))
                    return skip("waiting_cart_confirmation")
                if proof.sequence == after_sequence or after_at - proof.stamp < .12:
                    return skip("waiting_distinct_cart_frame")
                # Hai ảnh thật, mới, cùng event/CLEAR; không nâng confidence.
                confidence = min(confidence, proof.scores.get(label, 0.))
                if not math.isfinite(confidence) or confidence < self.policy.cart_conf:
                    return skip("weak_or_different_identity")
                confirmation = True
        event.baseline = Counter(before)
        event.baseline_valid = True
        event.post = Counter(after)
        event.post_at = after_at
        event.post_scores = dict(scores)
        event.post_final = True
        if gate is not None:
            event.crossing.add(gate)
        event.state = "await_backend"
        self.fast_add_reason = "confirmed"
        return Decision(event.event_id, "add", barcodes[0], label, confidence,
                        "fusion", ("tof+single_cart_before_after+single_gate+sql_weight" if gate is not None
                                   else "tof+single_cart_before_after+sql_weight" +
                                        ("+cart_confirmation" if confirmation else "")),
                        event.delta_weight_g)

    @property
    def scan_locked(self):
        # Giu khoa ca khi da quet dung nhung backend chua tra loi.
        return bool(self.event and self.event.pending_scan is not None and
                    self.event.state in ("pending_scan", "await_scan_placement", "await_backend"))

    def tof_edge(self, edge, now, basket_counts, cart_counts, basket_boxes=()):
        if edge == "enter":
            if self.event is not None and self.event.state != "observing":
                return False
            if self.event is None:
                self.event = CartEvent(
                    event_id=str(uuid.uuid4()), started=now,
                    baseline=Counter(basket_counts or {}),
                    cart_before=Counter(cart_counts),
                    crossing=CrossingEvidence(self.policy),
                    baseline_valid=basket_counts is not None,
                    baseline_boxes=tuple(basket_boxes or ()))
                self.event.exit_evidence = CrossingEvidence(self.policy)
                self.notice = None
                self.notice_detail = None
            elif self.event.state == "observing":
                previous_clear = self.event.clear_at
                if (previous_clear is not None and
                        now - previous_clear >= self.policy.remove_min_clear_gap_seconds):
                    self.event.enters += 1
                    if self.event.enters == 2:
                        self.event.second_enter_at = now
                        self.event.second_enter_prev_clear_at = previous_clear
                self.event.clear_at = None
                self.event.exit_anchor_at = None
                self.event.clear_processed = False
                self.event.exit_processed = False
                self.event.post_final = False
                self.event.post_exhausted = False
                self.event.weight_direction = None
                self.event.delta_weight_g = None
                self.event.cart_weight_proof = None
                self.event.cart_weight_conflict = False
            return True
        if edge == "clear" and self.event and self.event.state == "observing":
            self.event.clear_at = now
            self.event.exit_anchor_at = None
            self.event.clear_processed = False
            self.event.exit_processed = False
            self.event.post_final = False
            self.event.post_exhausted = False
            self.event.weight_direction = None
            self.event.delta_weight_g = None
            self.event.cart_weight_proof = None
            self.event.cart_weight_conflict = False
            return True
        return False

    def gate_observation(self, row):
        if (self.event and self.event.state == "observing"
                and row.stamp >= self.event.started - .5):
            self.event.crossing.add(row)

    def gate_hint(self, stamp, label, confidence):
        """Keep weaker ToF-synchronized CAM2 evidence for a CAM0-led ADD."""
        if (self.event and self.event.state == "observing"
                and stamp >= self.event.started - .5
                and confidence >= self.policy.occlusion_hint_conf):
            self.event.gate_hints[label] = max(
                self.event.gate_hints.get(label, 0.0), confidence)

    def baseline_observation(self, counts, boxes=()):
        """Attach the frozen pre-event CAM0 view after camera capture is safe."""
        if self.event and self.event.state == "observing":
            self.event.baseline = Counter(counts or {})
            self.event.baseline_valid = counts is not None
            self.event.baseline_boxes = tuple(boxes or ())

    def gate_ambiguity(self, stamp):
        if (self.event and self.event.state == "observing"
                and stamp >= self.event.started - .5):
            self.event.gate_ambiguous = True

    def gate_batch_processed(self, edge, stamp):
        if (self.event and self.event.state == "observing" and edge == "clear"
                and self.event.clear_at == stamp):
            self.event.clear_processed = True

    def exit_observation(self, clear_at, evidence, ambiguous=False,
                         empty_hand_at=None, raw_clear_at=None):
        """Attach only hand-held evidence frozen from before this CLEAR."""
        event = self.event
        if event is None or event.state != "observing" or event.clear_at != clear_at:
            return False
        event.exit_anchor_at = (min(clear_at, max(event.started, raw_clear_at))
                                if raw_clear_at is not None else clear_at)
        combined = CrossingEvidence(self.policy)
        for row in event.exit_evidence.rows:
            if 0 <= clear_at - row.stamp <= self.policy.remove_exit_evidence_max_age_seconds:
                combined.add(row)
        for rows in evidence.values():
            for row in rows:
                if (row.with_hand and
                        0 <= clear_at - row.stamp <=
                        self.policy.remove_exit_evidence_max_age_seconds):
                    combined.add(row)
        event.exit_evidence = combined
        labels = {row.label for row in combined.rows}
        event.exit_ambiguous = (event.exit_ambiguous or ambiguous or
                                len(evidence) > 1 or len(labels) > 1)
        if (event.exit_empty_hand_at is not None and
                clear_at - event.exit_empty_hand_at >
                self.policy.remove_exit_evidence_max_age_seconds):
            event.exit_empty_hand_at = None
        if empty_hand_at is not None and empty_hand_at <= clear_at:
            event.exit_empty_hand_at = max(event.exit_empty_hand_at or 0.,
                                           empty_hand_at)
        event.exit_processed = True
        return True

    def basket_observation(self, counts, now, scores=None, boxes=(), final=True):
        if self.event and self.event.state == "observing" and now > self.event.started:
            self.event.post = Counter(counts)
            self.event.post_at = now
            self.event.post_scores = dict(scores or {})
            self.event.post_boxes = tuple(boxes or ())
            self.event.post_final = final
            self.event.post_exhausted = False

    def post_unavailable(self):
        if self.event and self.event.state == "observing":
            self.event.post = None
            self.event.post_final = True
            self.event.post_exhausted = True

    def weight_observation(self, clear_at, direction, delta_weight_g,
                           before_raw=None, after_raw=None):
        event = self.event
        if (event is None or event.state != "observing" or
                event.clear_at != clear_at or
                direction not in ("add", "remove", "unchanged")):
            return False
        event.weight_direction = direction
        event.delta_weight_g = float(delta_weight_g)
        event.weight_before_raw = before_raw
        event.weight_after_raw = after_raw
        return True

    def _barcodes(self, label, action):
        matches = [barcode for barcode, item in self.catalog.items()
                   if item["class"] == label]
        if action == "remove":
            matches = [barcode for barcode in matches
                       if self.event.cart_before[barcode] > 0]
        return matches

    def _unexpected_gate_items(self, event, added_label):
        """Return other *carried* products, not weak class hints in the scene.

        A different new SKU at the configured confidence is an identity
        conflict even in one hand-associated frame. GM65 must resolve it;
        the scale only establishes direction and weight, not product identity.
        """
        locked_labels = {item["class"] for barcode, item in self.catalog.items()
                         if event.cart_before[barcode] > 0}
        seen = {row.label for row in event.crossing.rows if row.with_hand}
        return seen - {added_label} - locked_labels

    def add_without_baseline_label(self, event):
        """Use independent gate + post-cart evidence when BEFORE is unavailable."""
        if (event.baseline_valid or event.weight_direction != "add" or
                event.post is None or not event.post_final or event.gate_ambiguous or
                event.exit_ambiguous):
            return None
        # ENTER va EXIT co the la cac frame khac nhau cua cung mot lan cam vat.
        # Khi can xac nhan tang, EXIT chi bo sung DANH TINH, khong suy ra REMOVE.
        # Cung frame da duoc infer/cache o hai noi van chi tinh mot lan.
        evidence = {}
        rows = list(event.crossing.rows)
        if event.exit_evidence is not None:
            rows.extend(event.exit_evidence.rows)
        for row in rows:
            if (row.with_hand and row.confidence >= self.policy.gate_conf and
                    row.stamp >= event.started - .5 and
                    (event.clear_at is None or row.stamp >= event.clear_at -
                     self.policy.remove_exit_evidence_max_age_seconds)):
                evidence[(row.stamp, row.label)] = row
        carried = {row.label for row in evidence.values()}
        if len(carried) != 1:
            return None
        label = next(iter(carried))
        hits = sum(row.label == label for row in evidence.values())
        if (hits < max(2, self.policy.gate_hits) or
                event.post_scores.get(label, 0.) < self.policy.cart_conf):
            return None
        locked = locked_class_counts(event.cart_before, self.catalog)
        # Backend la so luong da xac nhan. Mon cu bi che van duoc giu lai.
        # Khong tu tao baseline camera tu backend khi camera BEFORE bi loi.
        growing = {name for name, count in event.post.items()
                   if count > locked[name]}
        if growing != {label} or event.post[label] != locked[label] + 1:
            return None
        return label

    def _occluded_add(self, event, added_label, hidden_labels):
        """Keep confirmed cart items when a new item hides them from CAM0.

        The backend cart is the locked inventory. A disappearing detection is
        not a REMOVE. Require either CAM2 evidence of the incoming product or
        repeated spatial evidence that the new product covers the old one.
        """
        event.occluded_add_reject_reason = None
        locked = Counter()
        for hidden_label in hidden_labels:
            backend_count = sum(
                count for barcode, count in event.cart_before.items()
                if self.catalog.get(barcode, {}).get("class") == hidden_label)
            if not 0 < event.baseline[hidden_label] <= backend_count:
                event.lock_mismatch = (hidden_label, event.baseline[hidden_label],
                                       backend_count)
                event.occluded_add_reject_reason = "hidden_item_not_locked"
                return False
            locked[hidden_label] = backend_count
        event.locked_hidden = locked

        if (len(event.baseline_boxes) >= 2 and
                len(event.baseline_boxes) == len(event.post_boxes)):
            event.occlusion_verified = True
            for hidden_label in hidden_labels:
                covered_frames = 0
                for before, after in zip(event.baseline_boxes, event.post_boxes):
                    # Do not mistake a previously present unit for the new one.
                    fresh_boxes = [box for box in after.get(added_label, ())
                                   if all(_iou(box, old) < .30
                                          for old in before.get(added_label, ()))]
                    remaining = list(after.get(hidden_label, ()))
                    missing = []
                    for old in before.get(hidden_label, ()):
                        matches = [(_iou(old, box), index)
                                   for index, box in enumerate(remaining)]
                        best = max(matches, default=(0.0, -1))
                        if best[0] >= .30:
                            remaining.pop(best[1])
                        else:
                            missing.append(old)
                    if (missing and len(missing) ==
                            event.baseline[hidden_label] - event.post[hidden_label]
                            and all(any(_intersection_fraction(old, box) >=
                                        self.policy.occlusion_cover_fraction
                                        for box in fresh_boxes) for old in missing)):
                        covered_frames += 1
                if covered_frames < 2:
                    event.occlusion_verified = False

        matching_gate = (event.crossing.hits(added_label) >= 1 or
                         event.gate_hints.get(added_label, 0.0) >=
                         self.policy.occlusion_hint_conf)
        if not matching_gate and not event.occlusion_verified:
            event.occluded_add_reject_reason = "new_item_not_seen_at_rim_or_cover"
            return False
        # A camera can see the old, locked item next to the incoming one.
        # Positive scale direction excludes removing that old item.
        locked_labels = {item["class"] for barcode, item in self.catalog.items()
                         if event.cart_before[barcode] > 0}
        genuine_second_item = bool(self._unexpected_gate_items(event, added_label))
        if (event.gate_ambiguous and not event.occlusion_verified and
                (not self.policy.require_weight or genuine_second_item)):
            event.occluded_add_reject_reason = "multiple_products_near_hand"
            return False
        # Enter/CLEAR burst detections can include an old item still sitting
        # under the hand. Only the outward clip can establish its removal.
        if ((self.policy.require_weight and genuine_second_item) or
                (not self.policy.require_weight and
                 any(row.label not in locked_labels and row.label != added_label
                     and row.with_hand for row in event.crossing.rows))):
            event.occluded_add_reject_reason = "different_product_with_hand"
            return False
        if (not self.policy.require_weight and
                any(event.exit_evidence.hand_hits(label) >= self.policy.gate_hits
                    for label in hidden_labels)):
            event.occluded_add_reject_reason = "hidden_item_seen_leaving"
            return False
        return True

    def _resolve(self, action, label, now, reason):
        event = self.event
        if (self.policy.require_weight and
                event.weight_direction != action):
            self.notice = "weight_direction_conflict"
            self.event = None
            return None
        if (self.policy.require_weight and action == "add" and
                self._unexpected_gate_items(event, label)):
            return self._scan_unknown(now, action, "multiple_or_conflicting_items")
        remove_evidence = event.exit_evidence
        confidence = (event.crossing.confidence(label)
                      if reason == "weight_cam2_only" else
                      event.post_scores.get(label, self.policy.cart_conf)
                      if action == "add" else remove_evidence.confidence(label))
        choices = self._barcodes(label, action)
        evidence_ok = ((confidence >= self.policy.gate_conf and
                        event.crossing.hits(label) >= self.policy.gate_hits and
                        (event.crossing.hand_hits(label) >= 2 or
                         confidence >= .95 and
                         event.crossing.hand_hits(label) >= 1) and
                        not event.gate_ambiguous)
                       if reason == "weight_cam2_only" else
                       confidence >= self.policy.cart_conf if action == "add" else
                       confidence >= self.policy.gate_conf
                       and remove_evidence.hits(label) >= self.policy.gate_hits
                       and remove_evidence.hand_hits(label) >= self.policy.gate_hits
                       and not event.exit_ambiguous)
        if len(choices) == 1 and evidence_ok and reason in (
                "automatic", "weight_cam2_only", "weight_cam2_post"):
            if self.policy.require_weight:
                weight_reason = product_weight_check(
                    self.catalog[choices[0]], action, event.delta_weight_g,
                    required=self.policy.require_product_weight)
                if weight_reason:
                    # AI co the nham nhan: GM65 duoc xac dinh lai SKU.
                    self.notice_detail = {"barcode": choices[0], "delta_weight_g":
                                          event.delta_weight_g, "reason": weight_reason}
                    return self._scan_unknown(now, action, weight_reason)
            event.state = "await_backend"
            if reason == "weight_cam2_only":
                source = "tof+cam2_gate+hx711"
            elif reason == "weight_cam2_post":
                source = "tof+cam2+cart_post+backend_inventory"
            elif action == "add":
                if event.locked_hidden:
                    if event.occlusion_verified:
                        source = ("tof+cart+gate+occlusion" if
                                  event.crossing.hits(label) or
                                  event.gate_hints.get(label, 0.0) >=
                                  self.policy.occlusion_hint_conf else
                                  "tof+cart+occlusion+locked_inventory")
                    else:
                        source = "tof+cart+gate+locked_inventory"
                else:
                    source = ("tof+cart+gate" if event.crossing.hits(label)
                              else "tof+cart")
            else:
                source = "tof+cam2_exit+backend_inventory"
            if self.policy.require_weight and reason != "weight_cam2_only":
                source += "+hx711"
            return Decision(event.event_id, action, choices[0], label, confidence,
                            "fusion" if self.policy.require_weight else "ai_only", source,
                            event.delta_weight_g if self.policy.require_weight else None)
        event.pending_scan = (action, label, reason if len(choices) == 1 else "ambiguous_sku")
        event.scan_request_at = now
        event.state = "pending_scan"
        self.notice = "scan_required:" + event.pending_scan[2]
        if event.early_scan and now - event.early_scan[1] <= self.policy.scan_seconds:
            return self.scan(event.early_scan[0], now)
        return None

    def _scan_unknown_remove(self, now, reason):
        return self._scan_unknown(now, "remove", reason)

    def _scan_unknown(self, now, action, reason):
        event = self.event
        event.pending_scan = (action, None, reason)
        event.scan_request_at = now
        event.state = "pending_scan"
        self.notice = "scan_required:" + reason
        if event.early_scan and now - event.early_scan[1] <= self.policy.scan_seconds:
            return self.scan(event.early_scan[0], now)
        return None

    def tick(self, now):
        event = self.event
        if event is None:
            return None
        if event.state == "pending_scan":
            # Cho vo thoi han; chi scan hop le moi tao quyet dinh backend.
            return None
        if event.state != "observing":
            return None
        expired = now - event.started >= self.policy.event_seconds

        if self.policy.require_weight:
            if event.weight_direction is None:
                if expired:
                    self.notice = "weight_unavailable"
                    self.event = None
                return None
            if event.weight_direction == "unchanged":
                self.notice = "rearrangement_no_weight_change"
                self.event = None
                return None
        # The exit object may appear in either ToF burst. Resolve only after
        # the clear burst and, when available, the settled cart view.
        changes = basket_changes(event, self.catalog)
        no_positive_change = (event.baseline_valid and event.post is not None and
                              not any(delta > 0 for _, delta in changes))
        passage_complete = (event.clear_at is not None and
                            (event.clear_processed or
                             (no_positive_change and event.exit_processed and
                              event.post_final))
                            and now - event.clear_at >= self.policy.settle_seconds)
        # REMOVE is decided from the outward CAM2 clip and locked backend cart.
        # A hidden product may be absent from both CAM0 snapshots; a CAM0
        # decrement is therefore not evidence required to remove it.
        if (event.clear_at is not None and event.exit_processed and
                (not self.policy.require_weight or
                 event.weight_direction == "remove") and
                now - event.clear_at >= self.policy.settle_seconds):
            exit_rows = event.exit_evidence.rows
            exit_labels = {row.label for row in exit_rows}
            if len(exit_labels) == 1 and not event.exit_ambiguous:
                label = next(iter(exit_labels))
                latest = max(row.stamp for row in exit_rows)
                empty_after = (event.exit_empty_hand_at is not None and
                               event.exit_empty_hand_at - latest >= .10)
                if (event.exit_evidence.hits(label) >= self.policy.gate_hits and
                        event.exit_evidence.hand_hits(label) >= self.policy.gate_hits and
                        (event.exit_anchor_at if event.exit_anchor_at is not None
                         else event.clear_at) - latest <=
                        self.policy.remove_exit_recent_seconds and
                        (self.policy.require_weight or not empty_after) and
                        self._barcodes(label, "remove")):
                    positive = (
                        [name for name in set(event.baseline) | set(event.post)
                         if event.post[name] > event.baseline[name]]
                        if event.baseline_valid and event.post is not None and
                        event.post_at >= event.clear_at else [])
                    if self.policy.require_weight or not positive:
                        return self._resolve("remove", label, now, "automatic")
                    if positive != [label]:
                        # A different newly visible item beside an outward
                        # product may be a two-item interaction.
                        self.notice = "simultaneous_add_remove_possible"
                        self.event = None
                        return None
                    # The same class grew in CAM0 and agrees with the locked
                    # backend count: let the ADD branch decide this event.
        if self.policy.require_weight and event.weight_direction == "remove":
            if (event.clear_at is not None and event.exit_processed and
                    now - event.clear_at >= self.policy.settle_seconds):
                return self._scan_unknown_remove(now, "cam2_outward_unconfirmed")
            if expired:
                return self._scan_unknown_remove(now, "cam2_exit_unavailable")
            return None
        if (self.policy.require_weight and event.weight_direction == "add" and
                event.clear_at is not None and event.exit_processed and
                (event.post_exhausted or event.post_final) and
                (event.post is None or not any(delta > 0 for _, delta in changes))):
            gate_labels = {row.label for row in event.crossing.rows
                           if row.with_hand and row.confidence >= self.policy.gate_conf}
            if (len(gate_labels) == 1 and not event.gate_ambiguous and
                    now - event.clear_at >= self.policy.settle_seconds):
                return self._resolve("add", next(iter(gate_labels)), now,
                                     "weight_cam2_only")
            if now - event.clear_at >= self.policy.remove_post_wait_seconds:
                return self._scan_unknown(now, "add", "cam2_add_identity_unconfirmed")
            return None
        if (self.policy.require_weight and event.weight_direction == "add"
                and not event.baseline_valid):
            if passage_complete and event.post_final:
                label = self.add_without_baseline_label(event)
                if label is not None:
                    return self._resolve("add", label, now, "weight_cam2_post")
            # Can da xac nhan ADD: neu AI khong du chung cu, quet ADD.
            # Khong ket thuc im lang hoac chuyen sang quet REMOVE.
            if (expired or (passage_complete and
                    (event.post_final or event.post_exhausted) and
                    now - event.clear_at >= self.policy.remove_post_wait_seconds)):
                return self._scan_unknown(now, "add", "cam0_before_unavailable_add")
            return None
        if not event.baseline_valid:
            if (event.clear_at is not None and event.exit_processed and
                    event.exit_evidence.rows and
                    now - event.clear_at >= self.policy.remove_post_wait_seconds):
                return self._scan_unknown_remove(now, "cam0_before_unavailable")
            if expired or (passage_complete and
                           now - event.clear_at >= self.policy.baseline_wait_seconds):
                self.notice = "basket_baseline_unavailable"
                self.event = None
            return None
        if (event.clear_at is not None and event.exit_processed and
                event.post_exhausted and event.exit_evidence.rows):
            return self._scan_unknown_remove(now, "cam0_after_unavailable")
        if passage_complete and event.post is not None and event.post_at >= event.clear_at:
            added = [(label, delta) for label, delta in changes if delta > 0]
            hidden = [(label, delta) for label, delta in changes if delta < 0]
            if (len(added) == 1 and added[0][1] == 1 and hidden
                    and self._occluded_add(event, added[0][0],
                                           [label for label, _ in hidden])):
                label = added[0][0]
                backend_count = sum(
                    count for barcode, count in event.cart_before.items()
                    if self.catalog.get(barcode, {}).get("class") == label)
                if (event.baseline[label] != backend_count and not
                        (self.policy.require_weight and
                         event.crossing.hand_hits(label) >= 1)):
                    self.notice_detail = ("add", label, event.baseline[label],
                                          event.post[label], backend_count)
                    self.notice = ("cart_already_matches_basket"
                                   if event.post[label] == backend_count else
                                   "cart_camera_disagreement")
                    self.event = None
                    return None
                return self._resolve("add", label, now, "automatic")
            if event.lock_mismatch is not None:
                self.notice = "hidden_item_not_locked"
                self.notice_detail = event.lock_mismatch
                self.event = None
                return None
            if len(changes) == 1 and abs(changes[0][1]) == 1:
                label, delta = changes[0]
                action = "add" if delta > 0 else "remove"
                if (action == "add" and self.policy.require_weight and
                        self._unexpected_gate_items(event, label)):
                    self.notice = "multiple_or_conflicting_items"
                    self.notice_detail = (tuple(sorted(changes)),
                                          "different_new_item_at_rim",
                                          dict(event.gate_hints), False)
                    return self._scan_unknown(now, action, "multiple_or_conflicting_items")
                if action == "remove":
                    # CAM0 can lose an item when the customer merely moves it
                    # under another product. Never infer REMOVE from this delta.
                    if (event.exit_empty_hand_at is not None and
                            (not event.exit_evidence.rows or
                             event.exit_empty_hand_at - max(
                                 row.stamp for row in event.exit_evidence.rows)
                             >= .10)):
                        self.notice = "rearrangement_empty_hand"
                        self.event = None
                        return None
                    return self._resolve(action, label, now,
                                         "cam2_outward_unconfirmed")
                backend_count = sum(
                        count for barcode, count in event.cart_before.items()
                        if self.catalog.get(barcode, {}).get("class") == label)
                if (event.baseline[label] != backend_count and not
                        (self.policy.require_weight and
                         event.crossing.hand_hits(label) >= 1)):
                    # A barcode verifies identity, not whether this is a new
                    # unit. Never let GM65 turn a stale camera baseline into a
                    # duplicate cart mutation.
                    self.notice_detail = (action, label, event.baseline[label],
                                          event.post[label], backend_count)
                    self.notice = ("cart_already_matches_basket"
                                   if event.post[label] == backend_count else
                                   "cart_camera_disagreement")
                    self.event = None
                    return None
                if action == "add":
                    if event.post_scores.get(label, self.policy.cart_conf) < self.policy.cart_conf:
                        return self._resolve(action, label, now, "cart_low_confidence")
                return self._resolve(action, label, now, "automatic")
            if len(changes) > 1 or any(abs(delta) > 1 for _, delta in changes):
                self.notice = "multiple_or_conflicting_items"
                self.notice_detail = (tuple(sorted(changes)),
                                      event.occluded_add_reject_reason,
                                      dict(event.gate_hints),
                                      event.occlusion_verified)
                if self.policy.require_weight and event.weight_direction in ("add", "remove"):
                    return self._scan_unknown(now, event.weight_direction,
                                              "multiple_or_conflicting_items")
                self.event = None
                return None
            if not changes and event.post_final:
                if (event.exit_ambiguous and event.exit_evidence.rows and
                        any(self._barcodes(row.label, "remove")
                            for row in event.exit_evidence.rows)):
                    return self._scan_unknown_remove(now, "cam2_exit_ambiguous")
                credible_product = any(
                    event.crossing.hits(label) >= self.policy.gate_hits
                    and event.crossing.hand_hits(label) >= 1
                    for label in {row.label for row in event.crossing.rows})
                self.notice = ("product_at_rim_but_basket_unconfirmed"
                               if credible_product else "empty_or_unconfirmed_tof_event")
                self.event = None
                return None
        if expired:
            if self.policy.require_weight and event.weight_direction == "add":
                return self._scan_unknown(now, "add",
                                          "weight_add_identity_unconfirmed")
            credible_product = any(
                event.crossing.hits(label) >= self.policy.gate_hits
                and event.crossing.hand_hits(label) >= 1
                for label in {row.label for row in event.crossing.rows})
            if credible_product:
                self.notice = "product_at_rim_but_basket_unconfirmed"
            else:
                self.notice = "empty_or_unconfirmed_tof_event"
            self.event = None
        return None

    def scan(self, barcode, now):
        event = self.event
        if not event:
            return None
        if event.state == "observing":
            event.early_scan = (str(barcode), now)
            self.notice = "scan_buffered_for_current_event"
            return None
        if event.state != "pending_scan":
            return None
        barcode = str(barcode)
        item = self.catalog.get(barcode)
        action, label, reason = event.pending_scan
        if item is None or (label is not None and item["class"] != label):
            self.notice = "scan_class_mismatch"
            return None
        if action == "remove" and event.cart_before[barcode] <= 0:
            self.notice = "scan_not_in_cart"
            return None
        if self.policy.require_weight and not self.policy.require_scan_placement:
            weight_reason = product_weight_check(item, action, event.delta_weight_g,
                                                  self.policy.require_product_weight)
            if weight_reason:
                self.notice = "scan_weight_rejected:" + weight_reason
                return None
        # A barcode resolves identity; it does not create a physical event.
        decision = Decision(event.event_id, action, barcode, item["class"],
                        event.crossing.confidence(item["class"]), "barcode_only",
                        "tof+hx711+gm65" if event.immediate_remove_scan else
                        "tof+basket+gm65" if event.post else "tof+outward_crossing+gm65",
                        event.delta_weight_g if self.policy.require_weight else None)
        event.scan_at = now
        event.scan_decision = decision
        if self.policy.require_scan_placement:
            event.state = "await_scan_placement"
            self.notice = "scan_valid_waiting_weight"
            return None
        event.state = "await_backend"
        return decision

    def consume_early_remove_scan(self, now):
        """Ma quet trong chinh event + can giam: bo qua viec cho AI dinh danh.

        Van phai qua ScanPlacementGuard va ACK; khong tu xoa gio tai day.
        """
        event = self.event
        if (event is None or event.state != "observing" or not event.early_scan or
                not self.policy.require_weight or not self.policy.require_scan_placement or
                event.clear_at is None or event.enters != 1 or event.weight_direction != "remove" or
                event.weight_before_raw is None or event.weight_after_raw is None):
            return False
        barcode, stamp = event.early_scan
        if not 0 <= now - stamp <= self.policy.scan_seconds:
            event.early_scan = None
            return False
        item = self.catalog.get(barcode)
        reason = ("scan_not_in_cart" if event.cart_before[barcode] <= 0 else
                  "scan_product_unavailable" if item is None else
                  product_weight_check(item, "remove", event.delta_weight_g,
                                       self.policy.require_product_weight))
        if reason:
            event.early_scan = None
            self.notice = (reason if reason == "scan_not_in_cart" else
                           "scan_weight_rejected:" + reason)
            self.notice_detail = {"barcode": barcode, "delta_weight_g": event.delta_weight_g,
                                  "reason": reason}
            return False
        event.immediate_remove_scan = True
        event.pending_scan = ("remove", None, "barcode_before_ai")
        event.scan_request_at = now
        event.state = "pending_scan"
        self.scan(barcode, now)
        event.early_scan = None
        return event.state == "await_scan_placement"

    def scan_placement_confirmed(self, event_id, delta_weight_g):
        """Barcode da hop le; can da xac nhan lai truoc khi gui backend."""
        event = self.event
        if (event is None or event.event_id != event_id or
                event.state != "await_scan_placement"):
            return None
        action = event.pending_scan[0]
        if ((action == "add" and delta_weight_g < 10.) or
                (action == "remove" and delta_weight_g > -10.)):
            return None
        if self.policy.require_weight:
            item = self.catalog.get(event.scan_decision.barcode)
            weight_reason = (product_weight_check(item, action, delta_weight_g,
                                                  self.policy.require_product_weight)
                             if item is not None else "scan_product_unavailable")
            if weight_reason:
                self.notice_detail = {"barcode": event.scan_decision.barcode,
                                      "delta_weight_g": delta_weight_g,
                                      "reason": weight_reason}
                event.pending_scan = (action, None, weight_reason)
                event.scan_decision = None
                event.scan_at = None
                event.state = "pending_scan"
                self.notice = "scan_weight_rejected:" + weight_reason
                return None
        event.delta_weight_g = float(delta_weight_g)
        event.state = "await_backend"
        self.notice = "scan_weight_confirmed"
        return replace(event.scan_decision, delta_weight_g=float(delta_weight_g))

    def recheck_scan_placement(self):
        """Chua POST: sau khi cho mang phai kiem tra lai can, van giu barcode."""
        event = self.event
        if (event is not None and event.state == "await_backend" and
                event.scan_decision is not None and self.policy.require_scan_placement):
            event.state = "await_scan_placement"
            self.notice = "scan_valid_waiting_weight"
            return True
        return False

    def backend_accepted(self):
        if self.event is None or self.event.state != "await_backend":
            raise RuntimeError("No pending backend decision")
        self.event = None
        self.notice = None

    def backend_rejected(self):
        if self.event:
            self.notice = "backend_rejected"
            if self.scan_locked:
                # Tu choi GM65 khong co nghia san pham da duoc giai quyet.
                # Giu moc can/huong va yeu cau quet lai; khong mo khoa frontend.
                self.event.state = "pending_scan"
                self.event.scan_decision = None
                self.event.scan_at = None
            else:
                self.event = None

    def reset_for_session(self):
        self.event = None
        self.notice = None
        self.notice_detail = None
