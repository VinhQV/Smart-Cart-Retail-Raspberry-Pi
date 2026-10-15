#!/usr/bin/env python3
"""Ban thu ADD: can SQL trong 5g + mot frame CAM0 HOAC CAM2.

Dung chung IO/session/GM65/REMOVE voi V2. Khong sua catalog; khong ep nhan
tu can. Mot frame du confidence co the sai, nen day la entrypoint thu rieng.
"""

from collections import Counter
from dataclasses import dataclass
import math

from fusion_core import Decision, GateObservation, locked_class_counts
from fusion_weight import product_weight_check
from product_labels import CLASS_NAMES_11
import gm65_tof_dual_online_v2 as v2


@dataclass(frozen=True)
class Proof:
    event_id: str
    clear_at: float
    barcode: str
    source: str
    frame_at: float
    decided_at: float


class TwoOfThreeAdd:
    def __init__(self):
        self.proof = None
        self.cart_key = None
        self.cart_labels = set()

    @staticmethod
    def weight_product(product):
        """Chi thu hep check cuc bo; catalog SQL va dung sai goc khong bi ghi."""
        limited = dict(product)
        try:
            if isinstance(product["weight_tolerance_g"], bool):
                return limited
            tolerance = float(product["weight_tolerance_g"])
            if math.isfinite(tolerance) and tolerance >= 0:
                limited["weight_tolerance_g"] = min(5., tolerance)
        except (KeyError, TypeError, ValueError, OverflowError):
            pass  # product_weight_check se tu choi cau hinh thieu/sai.
        return limited

    def proof_is_fresh(self, event, decision, now):
        proof = self.proof
        return bool(proof and event and event.state == "await_backend"
                    and event.enters == 1 and decision.action == "add"
                    and proof.event_id == event.event_id == decision.event_id
                    and proof.clear_at == event.clear_at and proof.barcode == decision.barcode
                    and 0 <= now - proof.decided_at <= 2.
                    and (proof.source != "CAM0" or 0 <= now - proof.frame_at <= 2.))

    def decide(self, coordinator, observer, before_packet, after_packets,
               gate_packets, gate_cache, raw_enter, raw_clear, hand_conf,
               hand_gap_fraction, validate, now):
        def skip(reason):
            coordinator.fast_add_reason = reason
            return None, reason

        event = coordinator.event
        if (event is None or event.state != "observing" or event.clear_at is None
                or event.weight_direction != "add" or event.enters != 1
                or not coordinator.policy.require_weight):
            return skip("event_not_ready")
        if now - event.clear_at < coordinator.policy.settle_seconds:
            return skip("waiting_settle")
        if (event.pending_scan or event.gate_ambiguous or event.exit_ambiguous
                or event.cart_weight_conflict):
            return skip("conflicting_gate_evidence")
        if not raw_enter <= event.started <= raw_clear <= event.clear_at:
            return skip("stale_or_wrong_passage_frame")

        locked = locked_class_counts(event.cart_before, coordinator.catalog)
        key = (event.event_id, event.clear_at)
        if key != self.cart_key:
            self.cart_key, self.cart_labels = key, set()
        gate_candidates = []
        carried_labels = {row.label for row in event.crossing.rows
                          if row.with_hand and math.isfinite(row.confidence)
                          and row.confidence >= coordinator.policy.gate_conf}
        # Product boxes may touch the image edge in this experimental mode.
        # The actual class confidence and same-frame hand proximity stay required.
        for packet in {p.sequence: p for p in gate_packets}.values():
            if not (max(raw_enter - .35, event.started - .5) < packet.stamp
                    <= min(now, event.clear_at + .45)
                    and raw_clear - packet.stamp <= 2.):
                continue
            rows = gate_cache.get(packet.sequence)
            if rows is None:
                continue
            hands = [box for label, score, box in rows
                     if label.casefold() == "tay" and math.isfinite(score) and score >= hand_conf]
            products = [(label, score, box) for label, score, box in rows
                        if label.casefold() != "tay" and math.isfinite(score)
                        and score >= coordinator.policy.gate_conf
                        and any(v2.hand_item_gap(hand, box, packet.frame.shape[1],
                                                packet.frame.shape[0]) <= hand_gap_fraction
                                for hand in hands)]
            if len(products) > 1:
                return skip("multiple_or_conflicting_items")
            if products:
                label, score, _ = products[0]
                carried_labels.add(label)
                gate_candidates.append((label, float(score), packet))
        if len(carried_labels) > 1:
            return skip("different_item_at_gate")

        cart_candidate = None
        cart_view = None
        cached = [p for p in after_packets if event.clear_at < p.stamp <= now
                  and now - p.stamp <= 2.
                  and (p.sequence, p.stamp) in observer.detection_cache]
        if cached and before_packet is not None and (
                event.started - 1.5 <= before_packet.stamp < raw_enter):
            before_rows = observer.detection_cache.get((before_packet.sequence, before_packet.stamp))
            if before_rows is not None:
                after = max(cached, key=lambda p: p.stamp)
                after_rows = observer.detection_cache[(after.sequence, after.stamp)]
                hand = any(class_id == 10 and score >= hand_conf
                           for _, class_id, score in (*before_rows, *after_rows))
                before = Counter(CLASS_NAMES_11[class_id] for _, class_id, score in before_rows
                                 if 0 <= class_id < 10 and math.isfinite(score)
                                 and score >= coordinator.policy.cart_conf)
                counts = Counter(CLASS_NAMES_11[class_id] for _, class_id, score in after_rows
                                 if 0 <= class_id < 10 and math.isfinite(score)
                                 and score >= coordinator.policy.cart_conf)
                # An old SKU reappearing never counts as ADD. Hide/reveal of other
                # locked SKUs does not require three-frame whole-cart consensus.
                surplus = {label: count - locked[label] for label, count in counts.items()
                           if count > locked[label]}
                if len(surplus) > 1 or any(count != 1 for count in surplus.values()):
                    return skip("multiple_or_conflicting_items")
                if not hand and len(surplus) == 1:
                    label = next(iter(surplus))
                    if before[label] == locked[label] and counts[label] - before[label] == 1:
                        self.cart_labels.add(label)
                        if len(self.cart_labels) > 1:
                            return skip("cart_confirmation_disagree")
                        score = min(score for _, class_id, score in after_rows
                                    if 0 <= class_id < 10 and CLASS_NAMES_11[class_id] == label
                                    and math.isfinite(score) and score >= coordinator.policy.cart_conf)
                        cart_candidate = (label, float(score), after)
                        cart_view = (before, counts)
        if cart_candidate and carried_labels and cart_candidate[0] not in carried_labels:
            return skip("different_item_at_gate")

        candidates = ([(*cart_candidate, "CAM0")] if cart_candidate else [])
        # Gate-only proof is bounded to this passage while the scale settles.
        if 0 <= now - event.clear_at <= 2.:
            candidates.extend((*candidate, "CAM2") for candidate in
                              sorted(gate_candidates, key=lambda row: row[2].stamp, reverse=True))
        for label, score, packet, source in candidates:
            barcodes = coordinator._barcodes(label, "add")
            if len(barcodes) != 1:
                continue
            barcode = barcodes[0]
            if not coordinator.catalog[barcode].get("active", True):
                continue
            product = self.weight_product(coordinator.catalog[barcode])
            if product_weight_check(product, "add", event.delta_weight_g, required=True):
                continue
            reason = validate()
            if reason:
                return skip(reason)
            # validate refreshes the scale. Reapply 5g to that fresh value.
            if product_weight_check(product, "add", event.delta_weight_g, required=True):
                return skip("weight_out_of_tolerance")
            if source == "CAM0":
                event.baseline, event.post = cart_view
                event.baseline_valid = event.post_final = True
                event.post_at, event.post_scores = packet.stamp, {label: score}
            else:
                event.crossing.add(GateObservation(packet.stamp, label, score, True))
            event.state = "await_backend"
            self.proof = Proof(event.event_id, event.clear_at, barcode, source, packet.stamp, now)
            coordinator.fast_add_reason = "confirmed"
            return Decision(event.event_id, "add", barcode, label, score, "fusion",
                            f"tof+sql_weight_5g+single_{source.lower()}", event.delta_weight_g), "confirmed"
        return skip("two_of_three_unconfirmed")


if __name__ == "__main__":
    v2.run(add_strategy=TwoOfThreeAdd())
