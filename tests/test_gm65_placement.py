"""Barcode does not commit before stable physical placement; sessions follow UI."""
from runtime_paths import PI_DIR

from collections import Counter
from pathlib import Path
import tempfile
import unittest

from fusion_backend import BackendClient, FrontendSessionChanged
from fusion_core import Decision, FusionCoordinator, Policy
from fusion_weight import ScanPlacementGuard, WeightTracker
from test_fusion_backend import FakeBackend, BARCODE


CATALOG = {BARCODE: {"class": "giay uot", "name": "Puri"}}


def pending(action="add", factor=-200., change=90.):
    engine = FusionCoordinator(CATALOG, Policy(require_weight=True, require_scan_placement=True))
    before_raw = -400000.
    after_raw = before_raw + (change if action == "add" else -change) * factor
    cart = Counter({BARCODE: 1}) if action == "remove" else Counter()
    engine.tof_edge("enter", 10., Counter(), cart)
    engine.tof_edge("clear", 10.3, None, None)
    engine.weight_observation(10.3, action, change if action == "add" else -change,
                              before_raw, after_raw)
    engine.exit_observation(10.3, {})
    engine.post_unavailable()
    engine.tick(23.)
    tracker = WeightTracker(factor)
    plateau(tracker, after_raw, 23.1)
    guard = ScanPlacementGuard()
    guard.check(engine.event, tracker, 23.5, True)
    return engine, tracker, guard, before_raw, after_raw


def plateau(tracker, raw, first):
    for i in range(5):
        tracker.append(round(raw), first + i * .1)


class PlacementTest(unittest.TestCase):
    def lifted(self, engine, tracker, guard, before):
        plateau(tracker, before, 23.6)
        self.assertIsNone(guard.check(engine.event, tracker, 24., True))
        self.assertTrue(guard.lift_seen)

    def test_add_scan_while_outside_does_not_commit_until_returned(self):
        engine, tracker, guard, before, after = pending()
        self.lifted(engine, tracker, guard, before)
        self.assertIsNone(engine.scan(BARCODE, 24.1))
        self.assertEqual(engine.event.state, "await_scan_placement")
        plateau(tracker, before, 24.2)
        self.assertIsNone(guard.check(engine.event, tracker, 24.6, True))
        self.assertTrue(engine.scan_locked)
        plateau(tracker, after, 25.)
        delta = guard.check(engine.event, tracker, 25.4, True)
        decision = engine.scan_placement_confirmed(engine.event.event_id, delta)
        self.assertEqual((decision.action, decision.delta_weight_g), ("add", 90.))
        self.assertTrue(engine.scan_locked)  # Still needs backend ACK.
        self.assertIsNone(engine.scan_placement_confirmed(engine.event.event_id, delta))
        engine.backend_accepted()
        self.assertFalse(engine.scan_locked)

    def test_add_requires_lift_not_just_matching_weight_and_barcode(self):
        engine, tracker, guard, _, after = pending()
        engine.scan(BARCODE, 24.)
        plateau(tracker, after, 24.1)
        self.assertIsNone(guard.check(engine.event, tracker, 24.5, True))
        self.assertFalse(guard.lift_seen)

    def test_return_before_scan_still_requires_fresh_stable_samples_after_scan(self):
        engine, tracker, guard, before, after = pending()
        self.lifted(engine, tracker, guard, before)
        plateau(tracker, after, 24.2)
        engine.scan(BARCODE, 24.7)
        self.assertIsNone(guard.check(engine.event, tracker, 24.71, True))
        plateau(tracker, after, 24.8)
        self.assertEqual(guard.check(engine.event, tracker, 25.2, True), 90.)

    def test_return_tolerance_is_inclusive_ten_grams_for_either_factor_sign(self):
        for factor in (-200., 200.):
            for error in (-10., 10., -10.1, 10.1):
                with self.subTest(factor=factor, error=error):
                    engine, tracker, guard, before, after = pending(factor=factor)
                    self.lifted(engine, tracker, guard, before)
                    engine.scan(BARCODE, 24.1)
                    plateau(tracker, after + error * factor, 24.2)
                    delta = guard.check(engine.event, tracker, 24.6, True)
                    self.assertEqual(delta is not None, abs(error) <= 10.)

    def test_returning_another_load_over_tolerance_keeps_lock(self):
        engine, tracker, guard, before, after = pending()
        self.lifted(engine, tracker, guard, before)
        engine.scan(BARCODE, 24.1)
        plateau(tracker, after + 30. * tracker.factor, 24.2)
        self.assertIsNone(guard.check(engine.event, tracker, 24.6, True))
        self.assertTrue(engine.scan_locked)

    def test_matching_reference_cannot_override_minimum_transaction_delta(self):
        engine, tracker, guard, before, after = pending(change=15.)
        self.lifted(engine, tracker, guard, before)
        engine.scan(BARCODE, 24.1)
        plateau(tracker, after - 10. * tracker.factor, 24.2)
        self.assertIsNone(guard.check(engine.event, tracker, 24.6, True))
        self.assertEqual(guard.status, "weight direction does not match transaction")

    def test_remove_requires_product_to_remain_outside(self):
        engine, tracker, guard, before, after = pending("remove")
        self.assertIsNone(engine.scan(BARCODE, 24.))
        plateau(tracker, before, 24.1)  # Put it back: must not REMOVE.
        self.assertIsNone(guard.check(engine.event, tracker, 24.5, True))
        plateau(tracker, after, 25.)
        delta = guard.check(engine.event, tracker, 25.4, True)
        self.assertEqual(delta, -90.)
        self.assertEqual(engine.scan_placement_confirmed(engine.event.event_id, delta).action,
                         "remove")

    def test_no_clear_no_scale_or_stale_samples_never_confirm(self):
        engine, tracker, guard, _, after = pending("remove")
        engine.scan(BARCODE, 24.)
        self.assertIsNone(guard.check(engine.event, tracker, 24.1, True))
        plateau(tracker, after, 24.2)
        self.assertIsNone(guard.check(engine.event, tracker, 24.6, False))
        self.assertIsNone(guard.check(engine.event, tracker, 10000., True))
        self.assertTrue(engine.scan_locked)

    def test_noisy_scale_does_not_confirm_even_with_matching_median(self):
        engine, tracker, guard, _, after = pending("remove")
        engine.scan(BARCODE, 24.)
        for i in range(5):
            tracker.append(round(after + (2000 if i % 2 else 0)), 24.1 + i * .1)
        self.assertIsNone(guard.check(engine.event, tracker, 24.5, True))

    def test_add_single_bad_sample_is_not_a_lift(self):
        engine, tracker, guard, before, after = pending()
        tracker.append(round(before), 23.6)
        tracker.append(round(after), 23.7)
        guard.check(engine.event, tracker, 23.7, True)
        self.assertFalse(guard.lift_seen)

    def test_missing_weight_reference_and_wrong_event_id_keep_lock(self):
        engine, tracker, guard, _, _ = pending("remove")
        engine.scan(BARCODE, 24.)
        engine.event.weight_after_raw = None
        guard.reset()
        self.assertIsNone(guard.check(engine.event, tracker, 24., True))
        self.assertIsNone(engine.scan_placement_confirmed("another-event", -90.))
        self.assertTrue(engine.scan_locked)

    def test_current_plateau_does_not_change_settled_baseline(self):
        tracker = WeightTracker(-200.)
        tracker.last_settled = (-400000., 22., 21.)
        plateau(tracker, -420000, 24.)
        self.assertEqual(tracker.current(24.4).raw, -420000.)
        self.assertEqual(tracker.last_settled, (-400000., 22., 21.))

    def test_weight_is_rechecked_if_network_delay_changes_final_placement(self):
        engine, tracker, guard, _, after = pending("remove")
        engine.scan(BARCODE, 24.)
        plateau(tracker, after, 24.1)
        delta = guard.check(engine.event, tracker, 24.5, True)
        engine.scan_placement_confirmed(engine.event.event_id, delta)
        self.assertTrue(engine.recheck_scan_placement())
        plateau(tracker, after - 90. * tracker.factor, 26.)  # Put back during GET timeout.
        self.assertIsNone(guard.check(engine.event, tracker, 26.4, True))
        self.assertTrue(engine.scan_locked)
        plateau(tracker, after, 27.)
        delta = guard.check(engine.event, tracker, 27.4, True)
        self.assertEqual(engine.scan_placement_confirmed(engine.event.event_id, delta).action,
                         "remove")

    def test_frontend_reset_cancels_old_unsubmitted_barcode_and_weight_confirmation(self):
        engine, tracker, guard, _, after = pending("remove")
        old_event = engine.event.event_id
        engine.scan(BARCODE, 24.)
        engine.reset_for_session()
        plateau(tracker, after, 25.)
        self.assertIsNone(engine.scan_placement_confirmed(old_event, -90.))
        self.assertFalse(engine.scan_locked)


class FrontendSessionTest(unittest.TestCase):
    def client(self, folder, fake):
        return BackendClient("http://test", PI_DIR / "ai_10products_mapping.json",
                             Path(folder) / "pending.db", request=fake)

    def test_changed_frontend_session_is_detected_before_any_post_or_pending_write(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = FakeBackend()
            client = self.client(folder, fake)
            try:
                client.connect()
                old_session = client.session
                fake.active_session = "frontend-new"
                with self.assertRaises(FrontendSessionChanged) as error:
                    client.require_frontend_session(old_session)
                self.assertEqual(error.exception.active_session, "frontend-new")
                self.assertIsNone(client.store.get())
                self.assertEqual(fake.calls, 0)
                self.assertTrue(client.poll_session(error.exception.active_session))
                self.assertEqual(client.session, "frontend-new")
            finally:
                client.close()

    def test_unchanged_frontend_session_allows_submission(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = FakeBackend()
            client = self.client(folder, fake)
            try:
                client.connect()
                client.require_frontend_session("session-1")
                self.assertEqual(client.session, "session-1")
                self.assertEqual(fake.active_reads, 2)
            finally:
                client.close()

    def test_failed_new_cart_fetch_preserves_original_session_and_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = FakeBackend()
            failing = [False]

            def request(base, method, path, payload=None):
                if failing[0] and path == "/api/v1/cart/new-session":
                    raise TimeoutError("snapshot unavailable")
                return fake(base, method, path, payload)

            client = self.client(folder, request)
            try:
                client.connect()
                old_cart, old_catalog = client.cart, client.catalog
                failing[0] = True
                with self.assertRaises(TimeoutError):
                    client.poll_session("new-session")
                self.assertEqual(client.session, "session-1")
                self.assertIs(client.cart, old_cart)
                self.assertIs(client.catalog, old_catalog)
            finally:
                client.close()

    def test_restart_resolves_original_payload_before_following_new_frontend_session(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = FakeBackend()
            posts = []

            def request(base, method, path, payload=None):
                if payload is not None:
                    posts.append(payload["session_id"])
                if path == "/api/v1/cart/frontend-new" and method == "GET":
                    return {"items": [], "total_quantity": 0}
                return fake(base, method, path, payload)

            client = self.client(folder, request)
            client.connect()
            try:
                with self.assertRaises(TimeoutError):
                    client.submit(Decision("event-1", "add", BARCODE, "giay uot", .95,
                                           "ai_only", "test"))
            finally:
                client.close()
            fake.active_session = "frontend-new"
            client = self.client(folder, request)
            try:
                client.connect()
                self.assertEqual(posts, ["session-1", "session-1"])
                self.assertEqual(client.session, "frontend-new")
                self.assertFalse(client.cart_counts())
                self.assertIsNone(client.store.get())
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
