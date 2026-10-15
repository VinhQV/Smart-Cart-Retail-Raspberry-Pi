"""Barcode thay cho AI dinh danh REMOVE, van giu can/SQL/CLEAR/ACK."""
from runtime_paths import PI_DIR

from collections import Counter
import queue
import unittest

from fusion_core import FusionCoordinator, Policy
from fusion_weight import ScanPlacementGuard, WeightTracker
from test_gm65_placement import plateau
from gm65_tof_dual_online_v2 import TerminalKeys

BARCODE = "8936040077271"
CATALOG = {BARCODE: {"class": "giay uot", "name": "Puri",
                     "expected_weight_g": 97.7, "weight_tolerance_g": 5.}}


def observing(direction="remove", delta=-97.7):
    engine = FusionCoordinator(CATALOG, Policy(require_weight=True,
        require_product_weight=True, require_scan_placement=True))
    engine.tof_edge("enter", 10., None, Counter({BARCODE: 1}))
    engine.tof_edge("clear", 10.5, None, None)
    engine.weight_observation(10.5, direction, delta, -420000., -420000. + delta * -200.)
    return engine


class EarlyRemoveScanTest(unittest.TestCase):
    def test_terminal_interrupt_consumes_c_but_preserves_cart_query_key(self):
        keys = TerminalKeys()
        keys.events = queue.Queue()
        keys.events.put(("s", 10.))
        keys.events.put(("c", 10.1))
        self.assertEqual(keys.poll_interrupt(), (None, None))
        self.assertEqual(keys.read(), ("s", 10.))
        self.assertEqual(keys.poll_interrupt(), ("c", 10.1))
        self.assertEqual(keys.read(), (None, None))
    def test_early_remove_needs_no_exit_ai_and_commits_only_after_scale_and_ack(self):
        engine = observing()
        engine.scan(BARCODE, 11.)
        self.assertTrue(engine.consume_early_remove_scan(11.))
        self.assertFalse(engine.event.exit_processed)
        self.assertIsNone(engine.event.post)
        self.assertEqual(engine.event.state, "await_scan_placement")
        tracker = WeightTracker(-200.)
        plateau(tracker, engine.event.weight_after_raw, 10.6)
        guard = ScanPlacementGuard()
        self.assertIsNone(guard.check(engine.event, tracker, 11.01, False))
        delta = guard.check(engine.event, tracker, 11.01, True)
        self.assertAlmostEqual(delta, -97.7)
        decision = engine.scan_placement_confirmed(engine.event.event_id, delta)
        self.assertEqual((decision.action, decision.verification_mode, decision.evidence),
                         ("remove", "barcode_only", "tof+hx711+gm65"))
        self.assertTrue(engine.scan_locked)
        engine.backend_accepted()
        self.assertIsNone(engine.event)

    def test_scan_before_weight_is_retained_only_for_current_event(self):
        engine = observing()
        engine.event.weight_direction = None
        engine.scan(BARCODE, 10.7)
        self.assertFalse(engine.consume_early_remove_scan(10.8))
        engine.weight_observation(10.5, "remove", -97.7, -420000., -400460.)
        self.assertTrue(engine.consume_early_remove_scan(11.))
        engine.reset_for_session()
        engine.tof_edge("enter", 12., None, Counter({BARCODE: 1}))
        self.assertIsNone(engine.event.early_scan)
        self.assertFalse(engine.consume_early_remove_scan(12.1))

    def test_add_scan_keeps_original_lift_scan_return_path(self):
        engine = observing("add", 97.7)
        engine.scan(BARCODE, 11.)
        self.assertFalse(engine.consume_early_remove_scan(11.))
        self.assertEqual(engine.event.state, "observing")

    def test_wrong_stock_weight_expired_scan_or_multiple_passage_do_not_bypass_ai(self):
        for kind in ("stock", "sql", "expired", "multiple", "missing_before"):
            with self.subTest(kind=kind):
                engine = observing(delta=-50. if kind == "sql" else -97.7)
                if kind == "stock":
                    engine.event.cart_before.clear()
                if kind == "multiple":
                    engine.event.enters = 2
                if kind == "missing_before":
                    engine.event.weight_before_raw = None
                engine.scan(BARCODE, 11.)
                self.assertFalse(engine.consume_early_remove_scan(27. if kind == "expired" else 11.))
                self.assertEqual(engine.event.state, "observing")

    def test_returned_or_noisy_or_stale_scale_keeps_barcode_locked(self):
        for kind in ("returned", "noisy", "stale"):
            with self.subTest(kind=kind):
                engine = observing()
                engine.scan(BARCODE, 11.)
                engine.consume_early_remove_scan(11.)
                tracker = WeightTracker(-200.)
                if kind == "noisy":
                    for i in range(5):
                        tracker.append(-400460 + i * 2000, 10.6 + i * .1)
                else:
                    plateau(tracker, -420000 if kind == "returned" else -400460, 10.6)
                self.assertIsNone(ScanPlacementGuard().check(engine.event, tracker,
                    20. if kind == "stale" else 11.01, True))
                self.assertTrue(engine.scan_locked)


if __name__ == "__main__":
    unittest.main()
