"""GM65 fallback waits indefinitely; resume only after acknowledgement and CLEAR."""
from runtime_paths import PI_DIR

from collections import Counter
from pathlib import Path
import tempfile
import threading
import unittest

from fusion_backend import BackendClient
from fusion_core import FusionCoordinator, GateObservation, Policy, ScanHold
from fusion_hardware import RangeGate, ToFWorker


BARCODE = "8936040077271"
OTHER = "8930000000000"
CATALOG = {BARCODE: {"class": "giay uot", "name": "Puri"},
           OTHER: {"class": "sua Vina", "name": "Milk"}}


def waiting(action="add"):
    engine = FusionCoordinator(CATALOG, Policy(require_weight=True))
    cart = Counter({BARCODE: 1}) if action == "remove" else Counter()
    engine.tof_edge("enter", 10., Counter(), cart)
    engine.tof_edge("clear", 10.3, None, None)
    engine.weight_observation(10.3, action, 90. if action == "add" else -90.)
    engine.exit_observation(10.3, {})
    engine.post_unavailable()
    engine.tick(23.)
    assert engine.event.state == "pending_scan"
    return engine


class GM65LockTest(unittest.TestCase):
    def test_camera_conflict_keeps_event_and_allows_barcode_to_resolve_identity(self):
        catalog = {code: dict(item, expected_weight_g=90., weight_tolerance_g=5.)
                   for code, item in CATALOG.items()}
        for hits in (1, 2):
            with self.subTest(hits=hits):
                engine = FusionCoordinator(catalog, Policy(
                    require_weight=True, require_product_weight=True,
                    require_scan_placement=True))
                engine.tof_edge("enter", 10., Counter(), Counter())
                for index in range(hits):
                    engine.gate_observation(GateObservation(
                        10.1 + index * .1, "sua Vina", .95, True))
                engine.tof_edge("clear", 10.3, None, None)
                engine.weight_observation(10.3, "add", 90., -400000., -418000.)
                engine.gate_batch_processed("clear", 10.3)
                engine.basket_observation(Counter({"giay uot": 1}), 10.7)
                event = engine.event
                self.assertIsNone(engine.tick(11.))
                self.assertIs(engine.event, event)
                self.assertEqual(event.pending_scan,
                                 ("add", None, "multiple_or_conflicting_items"))
                self.assertEqual(engine.notice, "scan_required:multiple_or_conflicting_items")
                self.assertTrue(engine.scan_locked)
                self.assertIsNone(engine.tick(86400.))
                self.assertFalse(engine.tof_edge("enter", 86401., Counter(), Counter()))
                # Neither camera label restricts the barcode after a conflict.
                self.assertIsNone(engine.scan(OTHER, 86402.))
                self.assertEqual(event.state, "await_scan_placement")
                self.assertIsNone(engine.scan_placement_confirmed(event.event_id, 120.))
                self.assertEqual(event.state, "pending_scan")
                self.assertTrue(engine.scan_locked)
                engine.scan(OTHER, 86403.)
                decision = engine.scan_placement_confirmed(event.event_id, 90.)
                self.assertEqual((decision.barcode, decision.verification_mode),
                                 (OTHER, "barcode_only"))
                self.assertTrue(engine.scan_locked)
                engine.backend_accepted()
                self.assertFalse(engine.scan_locked)

    def test_conflicting_cart_changes_with_positive_weight_require_scan(self):
        engine = FusionCoordinator(CATALOG, Policy(require_weight=True))
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.tof_edge("clear", 10.3, None, None)
        engine.weight_observation(10.3, "add", 90.)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1, "sua Vina": 1}), 10.7)
        event = engine.event
        self.assertIsNone(engine.tick(11.))
        self.assertIs(engine.event, event)
        self.assertEqual(event.pending_scan,
                         ("add", None, "multiple_or_conflicting_items"))
        self.assertTrue(engine.scan_locked)

    def test_add_remove_can_wait_hours_and_scan_once(self):
        for action in ("add", "remove"):
            with self.subTest(action=action):
                engine = waiting(action)
                event_id = engine.event.event_id
                for now in (40., 600., 86400.):
                    self.assertIsNone(engine.tick(now))
                    self.assertTrue(engine.scan_locked)
                    self.assertEqual(engine.event.event_id, event_id)
                decision = engine.scan(BARCODE, 86401.)
                self.assertEqual((decision.action, decision.event_id), (action, event_id))
                self.assertEqual(decision.delta_weight_g, 90. if action == "add" else -90.)
                self.assertTrue(engine.scan_locked)
                self.assertIsNone(engine.scan(BARCODE, 86402.))
                self.assertIsNone(engine.tick(86403.))
                engine.backend_accepted()
                self.assertFalse(engine.scan_locked)

    def test_new_crossings_and_observations_do_not_replace_locked_event(self):
        engine = waiting()
        event = engine.event
        self.assertFalse(engine.tof_edge("enter", 100., Counter(), Counter()))
        self.assertFalse(engine.tof_edge("clear", 101., None, None))
        engine.gate_observation(GateObservation(100.1, "sua Vina", .99, True))
        engine.basket_observation(Counter({"sua Vina": 1}), 101.5)
        self.assertFalse(engine.weight_observation(10.3, "remove", -200.))
        self.assertIs(engine.event, event)
        self.assertEqual(engine.event.weight_direction, "add")
        self.assertFalse(engine.event.crossing.rows)
        self.assertIsNone(engine.event.post)

    def test_unknown_barcode_keeps_lock_until_valid_scan(self):
        engine = waiting()
        self.assertIsNone(engine.scan("unknown", 100.))
        self.assertEqual(engine.notice, "scan_class_mismatch")
        engine.tick(10000.)
        self.assertTrue(engine.scan_locked)
        self.assertIsNotNone(engine.scan(BARCODE, 10001.))

    def test_known_wrong_class_keeps_identity_lock(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.7, {"giay uot": .89})
        self.assertIsNone(engine.tick(11.))
        self.assertIsNone(engine.scan(OTHER, 1000.))
        self.assertTrue(engine.scan_locked)
        self.assertIsNotNone(engine.scan(BARCODE, 1001.))

    def test_remove_scan_must_belong_to_locked_cart(self):
        engine = waiting("remove")
        self.assertIsNone(engine.scan(OTHER, 1000.))
        self.assertEqual(engine.notice, "scan_not_in_cart")
        self.assertTrue(engine.scan_locked)
        self.assertEqual(engine.scan(BARCODE, 1001.).action, "remove")

    def test_early_barcode_still_expires_but_pending_scan_does_not(self):
        engine = FusionCoordinator(CATALOG, Policy(require_weight=True))
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.scan(BARCODE, 10.1)
        engine.tof_edge("clear", 30., None, None)
        engine.weight_observation(30., "add", 90.)
        engine.exit_observation(30., {})
        engine.post_unavailable()
        self.assertIsNone(engine.tick(34.))
        self.assertEqual(engine.event.state, "pending_scan")
        self.assertIsNotNone(engine.scan(BARCODE, 10000.))

    def test_lost_backend_ack_keeps_hold_and_retries_same_event(self):
        engine = waiting()
        decision = engine.scan(BARCODE, 600.)
        hold = ScanHold()
        self.assertTrue(hold.update(engine.scan_locked, True, 600.))
        payloads = []

        def request(base, method, path, payload=None):
            payloads.append(dict(payload))
            if len(payloads) == 1:
                raise TimeoutError("ack lost")
            return {"client_event_id": payload["client_event_id"],
                    "decision": "accepted",
                    "cart": {"items": [{"barcode": BARCODE, "quantity": 1}]}}

        with tempfile.TemporaryDirectory() as folder:
            client = BackendClient("http://test", PI_DIR /
                                   "ai_10products_mapping.json",
                                   Path(folder) / "pending.db", request=request)
            try:
                client.session, client.catalog = "original-session", CATALOG
                with self.assertRaises(TimeoutError):
                    client.submit(decision)
                engine.tick(10000.)
                self.assertTrue(hold.update(engine.scan_locked, True, 10000.))
                self.assertEqual(client.store.get()["client_event_id"], decision.event_id)
                self.assertEqual(client.deliver_pending()["decision"], "accepted")
                engine.backend_accepted()
                self.assertFalse(hold.update(engine.scan_locked, True, 10001.))
                self.assertEqual(payloads[0], payloads[1])
                self.assertEqual(client.cart_counts()[BARCODE], 1)
            finally:
                client.close()

    def test_hold_waits_for_clear_then_rejects_late_old_bursts(self):
        hold = ScanHold()
        self.assertTrue(hold.update(True, True, 20.))
        self.assertFalse(hold.accepts(100.))
        self.assertTrue(hold.update(False, False, 100.))
        self.assertFalse(hold.update(False, True, 101.))
        for old_stamp in (20., 100., 101.):
            self.assertFalse(hold.accepts(old_stamp))
        self.assertTrue(hold.accepts(101.1))
        self.assertTrue(hold.update(True, True, 102.))
        self.assertFalse(hold.accepts(103.))

    def test_tof_release_needs_five_clear_samples_not_one(self):
        worker = ToFWorker.__new__(ToFWorker)
        worker.lock = threading.Lock()
        worker.gate = RangeGate(500, 2, 5)
        worker.distance, worker.error = None, None
        self.assertFalse(worker.is_clear())
        worker.gate.update((100, 8191, 8191), 10.)
        worker.gate.update((100, 8191, 8191), 10.1)
        for i in range(5):
            worker.distance = (8191, 8191, 8191)
            worker.gate.update(worker.distance, 11. + i * .1)
            self.assertEqual(worker.is_clear(), i == 4)
        worker.distance = (100, 8191, 8191)
        worker.gate.update(worker.distance, 12.)
        self.assertFalse(worker.is_clear())  # Chua ENTER nhung da co vat o mieng gio.

    def test_definitive_gm65_rejection_keeps_unresolved_product_locked(self):
        engine = waiting()
        engine.scan(BARCODE, 1000.)
        engine.backend_rejected()
        self.assertTrue(engine.scan_locked)
        self.assertEqual(engine.notice, "backend_rejected")
        self.assertEqual(engine.event.state, "pending_scan")
        self.assertIsNone(engine.event.scan_decision)


if __name__ == "__main__":
    unittest.main()
