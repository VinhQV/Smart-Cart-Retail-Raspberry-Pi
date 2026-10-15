"""SQL product weights reinforce identity without guessing a SKU from grams."""
from runtime_paths import PI_DIR

from collections import Counter
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from fusion_backend import BackendClient
from fusion_core import Decision, FusionCoordinator, GateObservation, Policy
from fusion_weight import product_weight_check, weight_matching_barcodes
from test_fusion_backend import BARCODE, FakeBackend
from test_gm65_placement import pending


def item(expected=100., tolerance=10., label="giay uot"):
    return {"class": label, "name": label, "expected_weight_g": expected,
            "weight_tolerance_g": tolerance}


class ProductWeightTest(unittest.TestCase):
    def test_matching_barcodes_include_every_sql_tolerance_overlap_without_guessing(self):
        catalog = {"vina": item(197.7, 5., "sua Vina"),
                   "th": item(201.5, 5., "sua TH"),
                   "far": item(39.1, 3., "BIMBIMPOCA"),
                   "missing": {"class": "CAFEG7"},
                   "disabled": dict(item(197.7, 5.), active=False)}
        self.assertEqual(weight_matching_barcodes(catalog, "add", 198.), {"vina", "th"})
        self.assertEqual(weight_matching_barcodes(catalog, "add", 206.5), {"th"})
        self.assertEqual(weight_matching_barcodes(catalog, "add", -198.), set())
        self.assertEqual(weight_matching_barcodes(catalog, "add", float("nan")), set())

    def event(self, action="add", delta=100., product=None):
        engine = FusionCoordinator({BARCODE: item() if product is None else product},
            Policy(require_weight=True, require_product_weight=True,
                   require_scan_placement=True))
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}) if action == "remove"
                        else Counter(), Counter({BARCODE: 1}) if action == "remove" else Counter())
        engine.gate_observation(GateObservation(10.1, "giay uot", .97, True))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.weight_observation(10.3, action, delta, -400000., -400000. - delta * 200.)
        if action == "add":
            engine.basket_observation(Counter({"giay uot": 1}), 10.8, {"giay uot": .95})
        else:
            engine.exit_observation(10.3, {"giay uot": [
                GateObservation(10.2, "giay uot", .96, True)]})
        return engine

    def test_inclusive_tolerance_and_negative_remove(self):
        for action, delta in (("add", 90.), ("add", 110.), ("remove", -90.), ("remove", -110.)):
            with self.subTest(action=action, delta=delta):
                self.assertIsNone(product_weight_check(item(), action, delta))
                decision = self.event(action, delta).tick(11.)
                self.assertEqual(decision.verification_mode, "fusion")
                self.assertEqual(decision.delta_weight_g, delta)

    def test_mismatched_or_double_product_never_becomes_single_add(self):
        for delta in (89.9, 110.1, 200.):
            with self.subTest(delta=delta):
                engine = self.event(delta=delta)
                self.assertIsNone(engine.tick(11.))
                self.assertTrue(engine.scan_locked)
                self.assertEqual(engine.event.pending_scan, ("add", None, "weight_out_of_tolerance"))
                self.assertEqual(engine.event.state, "pending_scan")

    def test_missing_invalid_and_nonfinite_catalog_cannot_pass(self):
        for expected, tolerance in ((None, None), (100, None), (None, 10),
                                    (0, 10), (-100, 10), (100, -1),
                                    (float("nan"), 10), (100, float("inf")),
                                    (True, 10), ("bad", 10)):
            with self.subTest(expected=expected, tolerance=tolerance):
                engine = self.event(product=item(expected, tolerance))
                self.assertIsNone(engine.tick(11.))
                self.assertTrue(engine.scan_locked)

    def test_invalid_delta_and_wrong_sign(self):
        for delta in (None, float("nan"), float("inf"), "bad", True):
            self.assertEqual(product_weight_check(item(), "add", delta), "weight_invalid")
        self.assertEqual(product_weight_check(item(), "add", -100), "weight_direction_mismatch")
        self.assertEqual(product_weight_check(item(), "remove", 100), "weight_direction_mismatch")

    def test_legacy_override_only_allows_both_unset_fields(self):
        self.assertIsNone(product_weight_check(item(None, None), "add", 100, required=False))
        self.assertEqual(product_weight_check(item(100, None), "add", 100, required=False),
                         "product_weight_missing")
        self.assertEqual(product_weight_check(item(100, 10), "add", 200, required=False),
                         "weight_out_of_tolerance")

    def test_gm65_weight_mismatch_keeps_lock_and_allows_correct_barcode(self):
        for action, signed_delta in (("add", 90.), ("remove", -90.)):
            with self.subTest(action=action):
                engine, _, _, _, _ = pending(action=action)
                engine.policy = replace(engine.policy, require_product_weight=True)
                engine.catalog[BARCODE] = item(200., 10.)
                self.assertIsNone(engine.scan(BARCODE, 24.))
                self.assertIsNone(engine.scan_placement_confirmed(engine.event.event_id, signed_delta))
                self.assertTrue(engine.scan_locked)
                self.assertIsNone(engine.event.scan_decision)
                self.assertEqual(engine.event.state, "pending_scan")
                # SQL correction can be synchronized without releasing this event.
                engine.catalog[BARCODE] = item(90., 5.)
                self.assertIsNone(engine.scan(BARCODE, 25.))
                self.assertIsNone(engine.scan_placement_confirmed("stale-event", signed_delta))
                result = engine.scan_placement_confirmed(engine.event.event_id, signed_delta)
                self.assertEqual(result.verification_mode, "barcode_only")
                self.assertTrue(engine.scan_locked)  # Backend ACK still required.

    def test_wrong_ai_label_can_be_corrected_but_weight_never_picks_label(self):
        engine = self.event(delta=200.)
        engine.catalog["milk"] = item(200., 5., "sua Vina")
        self.assertIsNone(engine.tick(11.))
        self.assertIsNone(engine.scan("milk", 12.))
        result = engine.scan_placement_confirmed(engine.event.event_id, 200.)
        self.assertEqual(result.barcode, "milk")

    def test_unconfigured_barcode_does_not_bypass_strict_mode(self):
        engine = self.event(product=item(None, None))
        engine.tick(11.)
        engine.scan(BARCODE, 12.)
        self.assertIsNone(engine.scan_placement_confirmed(engine.event.event_id, 100.))
        self.assertTrue(engine.scan_locked)
        self.assertEqual(engine.notice, "scan_weight_rejected:product_weight_missing")


class CatalogPayloadTest(unittest.TestCase):
    def test_refresh_is_read_only_until_main_applies_it_and_fusion_has_ai_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = FakeBackend()
            weights = [100., 10.]
            posts = []

            def request(base, method, path, payload=None):
                if path == "/api/v1/products":
                    return [{"barcode": BARCODE, "name": "Puri", "vision_class": "Puri backend",
                             "expected_weight_g": weights[0], "weight_tolerance_g": weights[1]}]
                if method == "POST":
                    posts.append(dict(payload))
                    return {"decision": "accepted", "client_event_id": payload["client_event_id"],
                            "cart": fake.cart}
                return fake(base, method, path, payload)

            client = BackendClient("http://test", PI_DIR / "ai_10products_mapping.json",
                                   Path(folder) / "pending.db", request=request)
            try:
                client.connect()
                weights[:] = [110., 5.]
                updated = client.fetch_catalog()
                self.assertEqual(updated[BARCODE]["expected_weight_g"], 110.)
                self.assertEqual(client.catalog[BARCODE]["expected_weight_g"], 100.)
                self.assertEqual(client.session, "session-1")
                for index, mode in enumerate(("fusion", "ai_only")):
                    client.submit(Decision(f"event-{index}", "add", BARCODE, "giay uot", .96,
                                           mode, "hx711", 100.))
                    self.assertEqual(posts[-1]["verification_mode"], "fusion")
                    self.assertEqual(posts[-1]["ai_class"], "Puri backend")
                    self.assertEqual(posts[-1]["ai_confidence"], .96)
                    self.assertEqual(posts[-1]["weight_source"], "hx711")
                    self.assertEqual(posts[-1]["session_id"], "session-1")
            finally:
                client.close()
