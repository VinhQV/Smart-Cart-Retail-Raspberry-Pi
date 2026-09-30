"""HX711 direction and two-camera decisions on covered products."""

from collections import Counter
import unittest

from fusion_core import FusionCoordinator, GateObservation, Policy
from fusion_weight import WeightTracker


CATALOG = {
    "wet": {"class": "giay uot", "name": "Puri"},
    "milk": {"class": "sua Vina", "name": "Vinamilk"},
    "pho": {"class": "pho goi", "name": "Vifon"},
}


class WeightTrackerTest(unittest.TestCase):
    def test_negative_calibration_factor_gives_correct_direction(self):
        tracker = WeightTracker(-208.674, min_change_g=10, stable_spread_g=5)
        for index, raw in enumerate((-399105, -399101, -399110, -399107,
                                     -399103, -399105, -399106)):
            tracker.append(raw, 8.8 + index * .1)
        before = tracker.before(9.6)
        self.assertIsNotNone(before)
        for index, raw in enumerate((-419900, -419960, -419950, -419970,
                                     -419955, -419960)):
            tracker.append(raw, 10.8 + index * .1)
        result = tracker.after(10.5, before, 11.4)
        self.assertEqual(result.direction, "add")
        self.assertGreater(result.delta_g, 90)

    def test_unstable_after_does_not_decide(self):
        tracker = WeightTracker(-208.674, stable_spread_g=5)
        for index, raw in enumerate((-401000, -405000, -400000, -408000, -399000)):
            tracker.append(raw, 10.8 + index * .1)
        self.assertIsNone(tracker.after(10.5, -399105, 11.3))


class WeightFusionTest(unittest.TestCase):
    def engine(self, before, cart, after, direction, delta):
        engine = FusionCoordinator(CATALOG, Policy(require_weight=True))
        engine.tof_edge("enter", 10., Counter(before), Counter(cart))
        engine.tof_edge("clear", 10.5, None, None)
        engine.gate_batch_processed("clear", 10.5)
        engine.weight_observation(10.5, direction, delta)
        engine.basket_observation(Counter(after), 10.9,
                                  {label: .95 for label in after})
        return engine

    def test_add_pho_over_wipes_despite_old_item_at_rim(self):
        engine = self.engine({"giay uot": 1, "sua Vina": 1},
                             {"wet": 1, "milk": 1},
                             {"pho goi": 1, "sua Vina": 1}, "add", 65)
        engine.gate_observation(GateObservation(10.2, "pho goi", .91, True))
        engine.gate_observation(GateObservation(10.3, "giay uot", .90, True))
        engine.gate_ambiguity(10.3)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.4, "giay uot", .92, True)]})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))
        self.assertEqual(decision.delta_weight_g, 65)
        self.assertEqual(engine.event.locked_hidden, Counter({"giay uot": 1}))

    def test_cover_add_ignores_third_class_hint_not_carried(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1},
                             {"pho goi": 1}, "add", 79)
        engine.gate_observation(GateObservation(10.2, "pho goi", .94, True))
        engine.gate_observation(GateObservation(10.3, "sua Vina", .84, False))
        engine.gate_hint(10.3, "sua Vina", .84)
        self.assertEqual(engine.tick(11.).barcode, "pho")

    def test_remove_hidden_milk_uses_cam2_not_cam0(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1, "milk": 1},
                             {"giay uot": 1}, "remove", -180)
        engine.exit_observation(10.5, {"sua Vina": [
            GateObservation(10.42, "sua Vina", .93, True)]})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("remove", "milk"))

    def test_negative_scale_keeps_remove_when_hand_exits_empty(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1},
                             {"giay uot": 1}, "remove", -96)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.16, "giay uot", .98, True)]},
            empty_hand_at=10.40)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("remove", "wet"))

    def test_rearrangement_never_changes_cart(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1}, {}, "unchanged", 2)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.42, "giay uot", .95, True)]})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "rearrangement_no_weight_change")

    def test_negative_weight_without_cam2_identity_requires_scan(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1}, {}, "remove", -30)
        engine.exit_observation(10.5, {})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.event.state, "pending_scan")
        self.assertEqual(engine.event.pending_scan[2], "cam2_outward_unconfirmed")

    def test_no_weight_result_cannot_mutate_cart(self):
        engine = self.engine({}, {}, {"pho goi": 1}, "add", 65)
        engine.event.weight_direction = None
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.event.state, "observing")

    def test_two_new_product_classes_are_not_silently_counted_as_one(self):
        engine = self.engine({}, {}, {"pho goi": 1}, "add", 90)
        engine.gate_observation(GateObservation(10.2, "pho goi", .91, True))
        engine.gate_observation(GateObservation(10.3, "sua Vina", .90, True))
        engine.gate_observation(GateObservation(10.4, "sua Vina", .92, True))
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "multiple_or_conflicting_items")

    def test_real_log_pho_add_ignores_wipes_false_hint_without_hand(self):
        engine = self.engine({}, {}, {"pho goi": 1}, "add", 79)
        engine.gate_observation(GateObservation(10.2, "pho goi", .94, True))
        engine.gate_observation(GateObservation(10.3, "giay uot", .83, False))
        engine.gate_hint(10.3, "giay uot", .83)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))

    def test_cam2_can_add_one_item_when_cam0_misses_it(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1},
                             {"giay uot": 1}, "add", 70)
        engine.gate_observation(GateObservation(10.2, "pho goi", .91, True))
        engine.gate_observation(GateObservation(10.3, "pho goi", .92, True))
        engine.exit_observation(10.5, {})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))

    def test_positive_weight_without_identity_requests_scan_at_timeout(self):
        engine = self.engine({}, {}, {}, "add", 97)
        engine.exit_observation(10.5, {})
        engine.event.post_final = False
        self.assertIsNone(engine.tick(22.1))
        self.assertEqual(engine.event.pending_scan,
                         ("add", None, "weight_add_identity_unconfirmed"))

    def test_second_unit_can_be_added_when_first_is_hidden(self):
        engine = self.engine({}, {"milk": 1}, {"sua Vina": 1}, "add", 180)
        engine.gate_observation(GateObservation(10.2, "sua Vina", .91, True))
        self.assertEqual(engine.tick(11.).barcode, "milk")


if __name__ == "__main__":
    unittest.main()
