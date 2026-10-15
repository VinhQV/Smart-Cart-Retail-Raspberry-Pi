"""Experimental one-camera ADD stays bound to current scale/event/session."""
from runtime_paths import PI_DIR
from collections import Counter
from copy import deepcopy
import math
import unittest

import gm65_tof_dual_online_v2 as v2
from gm65_tof_fast_add_2of3 import TwoOfThreeAdd
from test_fast_add import BARCODE, CATALOG, GATE, LABEL, CartDetector, engine, packet
import test_fast_add as fixtures


class TwoOfThreePolicyTest(unittest.TestCase):
    def decide(self, *, gate=(), count=1, before_count=0, result=None,
               delta=39.1, guard=lambda: None, clipped=False, now=11.9):
        result = result or engine()
        result.catalog = deepcopy(result.catalog)
        result.catalog[BARCODE]["weight_tolerance_g"] = 15.
        result.event.delta_weight_g = delta
        observer = v2.BasketObserver(CartDetector(), .9)
        before, after = packet(1, 9.8, before_count), packet(2, 11.7, count)
        observer.detect_packet(before)
        observer.detect_packet(after)
        if clipped:
            rows = observer.detection_cache[(after.sequence, after.stamp)]
            observer.detection_cache[(after.sequence, after.stamp)] = [
                ((0, 20, 20, 25), class_id, score) for _, class_id, score in rows]
        strategy = TwoOfThreeAdd()
        decision, reason = strategy.decide(result, observer, before, [after],
            [packet(3, 10.5)], {3: gate}, 9.95, 10.9, .55, .03, guard, now)
        return decision, reason, result, strategy

    def test_single_cart_frame_accepts_sql_overlap_without_second_photo(self):
        result = engine()
        result.catalog = dict(result.catalog, nearby={"class": "CAFEG7", "name": "Near",
                                   "expected_weight_g": 40., "weight_tolerance_g": 5.})
        decision, reason, result, _ = self.decide(result=result)
        self.assertEqual((decision.barcode, decision.confidence, reason), (BARCODE, .95, "confirmed"))
        self.assertIn("single_cam0", decision.evidence)
        self.assertIsNone(result.event.cart_weight_proof)

    def test_single_gate_frame_needs_no_cart_after_or_cart_count_increase(self):
        decision, reason, result, _ = self.decide(gate=GATE, count=0)
        self.assertEqual((decision.barcode, reason), (BARCODE, "confirmed"))
        self.assertIn("single_cam2", decision.evidence)
        self.assertEqual(decision.confidence, .92)
        self.assertIsNone(result.event.post)

    def test_clipped_box_is_explicitly_accepted_in_experimental_mode(self):
        self.assertIsNotNone(self.decide(clipped=True)[0])
        clipped_gate = [(LABEL, .92, (0, 20, 35, 50)), GATE[1]]
        self.assertIsNotNone(self.decide(gate=clipped_gate, count=0)[0])

    def test_weight_is_mandatory_and_bounded_to_five_grams(self):
        for delta in (34.1, 44.1):
            self.assertIsNotNone(self.decide(delta=delta)[0])
        for delta in (34., 44.2, -39.1, 0., math.nan, math.inf, True):
            with self.subTest(delta=delta):
                self.assertIsNone(self.decide(delta=delta)[0])

    def test_sql_narrower_tolerance_and_invalid_configuration_are_preserved(self):
        strategy = TwoOfThreeAdd()
        for tolerance in (2., 0., -1., True, None, math.nan, math.inf, "bad"):
            product = dict(CATALOG[BARCODE], weight_tolerance_g=tolerance)
            limited = strategy.weight_product(product)
            self.assertIs(product["weight_tolerance_g"], tolerance)
            if tolerance is True:
                self.assertIs(limited["weight_tolerance_g"], True)
            elif tolerance == 2.:
                self.assertEqual(limited["weight_tolerance_g"], 2.)
        product = dict(CATALOG[BARCODE], weight_tolerance_g=15.)
        self.assertEqual(strategy.weight_product(product)["weight_tolerance_g"], 5.)
        self.assertEqual(product["weight_tolerance_g"], 15.)

    def test_old_sku_reappearing_is_not_a_cart_only_add(self):
        result = engine()
        result.event.cart_before[BARCODE] = 1
        self.assertIsNone(self.decide(result=result, before_count=0, count=1)[0])
        self.assertIsNotNone(self.decide(result=result, before_count=1, count=2)[0])

    def test_multiple_products_or_disagreeing_cameras_do_not_fast_add(self):
        self.assertIsNone(self.decide(count=2)[0])
        conflicting_gate = [("CAFEG7", .95, GATE[0][2]), GATE[1]]
        self.assertIsNone(self.decide(gate=conflicting_gate)[0])
        self.assertIsNone(self.decide(gate=GATE + [("CAFEG7", .95, GATE[0][2])], count=0)[0])

    def test_occlusion_of_other_locked_products_does_not_require_whole_cart_consensus(self):
        result = engine()
        result.catalog = dict(result.catalog, old={"class": "muoi say iot", "name": "Salt",
                                   "expected_weight_g": 523.1, "weight_tolerance_g": 5.})
        result.event.cart_before["old"] = 1
        observer = v2.BasketObserver(CartDetector(), .9)
        before, after = packet(1, 9.8), packet(2, 11.7, 1)
        observer.detection_cache[(1, 9.8)] = [((0, 60, 20, 25), 5, .95)]
        observer.detect_packet(after)
        decision, _ = TwoOfThreeAdd().decide(result, observer, before, [after], [], {},
                                            9.95, 10.9, .55, .03, lambda: None, 11.9)
        self.assertEqual(decision.barcode, BARCODE)
        self.assertEqual(result.event.cart_before["old"], 1)

    def test_opposing_cart_labels_are_not_cherry_picked_in_same_event(self):
        result = engine()
        result.catalog = dict(result.catalog, other={"class": "CAFEG7", "name": "G7",
                                   "expected_weight_g": 62.5, "weight_tolerance_g": 5.})
        observer = v2.BasketObserver(CartDetector(), .9)
        before, first, second = packet(1, 9.8), packet(2, 11.3), packet(3, 11.7, 1)
        observer.detect_packet(before)
        observer.detection_cache[(2, 11.3)] = [((10, 20, 20, 25), 1, .95)]
        observer.detect_packet(second)
        strategy = TwoOfThreeAdd()
        self.assertIsNone(strategy.decide(result, observer, before, [first], [], {},
                                         9.95, 10.9, .55, .03, lambda: None, 11.5)[0])
        decision, reason = strategy.decide(result, observer, before, [second], [], {},
                                          9.95, 10.9, .55, .03, lambda: None, 11.9)
        self.assertIsNone(decision)
        self.assertEqual(reason, "cart_confirmation_disagree")

    def test_gate_without_hand_or_low_score_cannot_add_by_weight_alone(self):
        for gate in ([GATE[0]], [(LABEL, .79, GATE[0][2]), GATE[1]], [],
                     [(LABEL, math.nan, GATE[0][2]), GATE[1]]):
            self.assertIsNone(self.decide(gate=gate, count=0)[0])

    def test_stale_frame_reentry_remove_and_hardware_guard_reject(self):
        self.assertIsNone(self.decide(now=14.)[0])
        for field, value in (("enters", 2), ("weight_direction", "remove"),
                             ("gate_ambiguous", True), ("exit_ambiguous", True)):
            result = engine()
            setattr(result.event, field, value)
            self.assertIsNone(self.decide(result=result)[0])
        for reason in ("tof_changed_during_ai", "camera_restarted_during_ai",
                       "weight_unstable_or_stale_during_ai"):
            decision, found, result, _ = self.decide(guard=lambda: reason)
            self.assertIsNone(decision)
            self.assertEqual(found, reason)
            self.assertEqual(result.event.state, "observing")

    def test_guard_refresh_cannot_move_delta_outside_five_grams(self):
        result = engine()
        def change_weight():
            result.event.delta_weight_g = 45.
        self.assertIsNone(self.decide(result=result, guard=change_weight)[0])

    def test_waiting_proof_cannot_cross_event_clear_or_expiry_and_never_commits_twice(self):
        decision, _, result, strategy = self.decide()
        self.assertTrue(strategy.proof_is_fresh(result.event, decision, 12.))
        self.assertFalse(strategy.proof_is_fresh(result.event, decision, 14.))
        result.event.clear_at = 11.1
        self.assertFalse(strategy.proof_is_fresh(result.event, decision, 12.))
        result.event.clear_at = 11.
        result.event.event_id = "new-session-event"
        self.assertFalse(strategy.proof_is_fresh(result.event, decision, 12.))


class TwoOfThreeRunnerTest(unittest.TestCase):
    def simulate(self, **kwargs):
        return fixtures.FastRunnerTest().simulate(add_strategy=TwoOfThreeAdd(), live_add=True, **kwargs)

    def test_cam0_only_posts_once_without_consensus_or_second_confirmation(self):
        posts, output, ai0, ai2, fallback = self.simulate(gate_all_missed=True, live_overlap=True)
        self.assertEqual((len(posts), ai0, ai2, fallback), (1, 2, 0, 0))
        self.assertIn("single_cam0", output)
        self.assertNotIn("waiting_cart_confirmation", output)
        self.assertEqual(posts[0]["session_id"], "frontend-1")
        self.assertEqual(posts[0]["verification_mode"], "fusion")

    def test_gate_only_decides_during_weight_settle_without_cart_after_inference(self):
        posts, output, ai0, ai2, fallback = self.simulate(separate_enter=True)
        self.assertEqual((len(posts), ai0, ai2, fallback), (1, 1, 1, 0))
        self.assertIn("EARLY ADD", output)

    def test_prepare_is_reused_without_reinvoke(self):
        posts, output, ai0, ai2, fallback = self.simulate(provisional_prepare=True, gate_all_missed=True)
        self.assertEqual((len(posts), ai0, ai2, fallback), (1, 2, 0, 0))
        self.assertIn("CAM0 PREPARE", output)

    def test_clipped_poca_uses_one_after_instead_of_fallback_worker(self):
        posts, output, ai0, ai2, fallback = self.simulate(gate_all_missed=True, new_clipped_item=True)
        self.assertEqual((len(posts), ai0, ai2, fallback), (1, 2, 0, 0))
        self.assertIn("single_cam0", output)

    def test_preflight_cannot_accept_delta_outside_five_even_when_sql_allows_fifteen(self):
        self.assertFalse(self.simulate(catalog_weight=37.1, catalog_tolerance=15.,
                                      weight_change_before_post=True)[0])

    def test_post_guards_session_motion_camera_and_weight_are_retained(self):
        for failure in ({"change_before_post": True}, {"live_session_change": True},
                        {"stale_camera_before_post": True}, {"weight_change_before_post": True}):
            with self.subTest(failure=failure):
                self.assertFalse(self.simulate(**failure)[0])

    def test_scale_gap_retains_proof_but_stale_or_restarted_proof_never_posts(self):
        posts, output, ai0, _, fallback = self.simulate(weight_gap_at_post=True)
        self.assertEqual((len(posts), ai0, fallback), (1, 2, 0))
        self.assertIn("FAST ADD WAIT WEIGHT", output)
        for recovery in ("expired", "edge", "session", "restart", "delta"):
            with self.subTest(recovery=recovery):
                self.assertFalse(self.simulate(weight_gap_at_post=True, weight_gap_recovery=recovery)[0])

    def test_remove_still_uses_original_exit_policy(self):
        posts, output, ai0, _, fallback = self.simulate(remove_event=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["action"], "remove")
        self.assertIn("CAM2 EXIT", output)
        self.assertEqual((ai0, fallback), (1, 0))


if __name__ == "__main__":
    unittest.main()
