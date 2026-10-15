from runtime_paths import PI_DIR
import io
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from unittest.mock import patch
import sys

import numpy as np

from fusion_core import FusionCoordinator, Policy, GateObservation
from fusion_hardware import FramePacket
from gm65_tof_dual_online_v2 import (BasketObserver, add_needs_exit_hints,
                                     arguments, describe_change,
                                     report_backend_result, sample_add_views)
from product_labels import CLASS_NAMES_11


CATALOG = {"12345678": {"class": "giay uot", "name": "Khăn ướt Puri"}}


class FakeBackend:
    catalog = CATALOG
    cart = {"items": [{"name": "Khăn ướt Puri", "quantity": 1}]}


class MessageTest(unittest.TestCase):
    def test_parallel_cart_views_keep_baseline_and_post_evidence(self):
        class Detector:
            def detect(self, frame):
                return ([((1, 2, 20, 20), 0, .96)]
                        if frame[0, 0, 0] else [])

        def packets(value, start):
            return [FramePacket(index, start + index * .2,
                                np.full((30, 30, 3), value, dtype=np.uint8))
                    for index in range(3)]

        observer = BasketObserver(Detector(), .90, frames=3)
        with ThreadPoolExecutor(max_workers=1) as worker:
            before, after = worker.submit(sample_add_views, observer,
                                          packets(0, 10.),
                                          packets(1, 11.)).result()
        self.assertEqual(before.counts, Counter())
        self.assertEqual(after.counts, Counter({CLASS_NAMES_11[0]: 1}))
        self.assertEqual((before.used, after.used), (3, 3))
        self.assertEqual(len(after.samples), 3)

    def test_scale_add_can_finish_without_remove_clip_but_hidden_add_keeps_hints(self):
        catalog = {"wet": {"class": "giay uot", "name": "Khăn ướt"},
                   "milk": {"class": "sua Vina", "name": "Sữa"}}
        policy = Policy(require_weight=True)
        engine = FusionCoordinator(catalog, policy)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}), Counter({"wet": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.weight_observation(10.5, "add", 180.)
        engine.gate_batch_processed("clear", 10.5)
        engine.basket_observation(Counter({"giay uot": 1, "sua Vina": 1}),
                                  10.9, {"sua Vina": .96})
        self.assertFalse(add_needs_exit_hints(engine.event, policy))
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "milk"))

        engine = FusionCoordinator(catalog, policy)
        engine.tof_edge("enter", 20., Counter({"giay uot": 1}), Counter({"wet": 1}))
        engine.tof_edge("clear", 20.5, None, None)
        engine.weight_observation(20.5, "add", 180.)
        engine.gate_batch_processed("clear", 20.5)
        engine.basket_observation(Counter({"sua Vina": 1}), 20.9,
                                  {"sua Vina": .96})
        self.assertTrue(add_needs_exit_hints(engine.event, policy))
        engine.gate_hint(20.4, "sua Vina", .65)
        self.assertFalse(add_needs_exit_hints(engine.event, policy))
        self.assertEqual(engine.tick(21.).barcode, "milk")

    def test_scale_remove_still_needs_outward_cam2_evidence(self):
        policy = Policy(require_weight=True)
        engine = FusionCoordinator({"wet": {"class": "giay uot", "name": "Khăn ướt"}},
                                   policy)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.weight_observation(10.5, "remove", -20.)
        self.assertIsNone(engine.tick(11.))
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.4, "giay uot", .93, True)]})
        self.assertEqual(engine.tick(11.1).barcode, "wet")

    def test_camera_confidence_defaults(self):
        with patch.object(sys, "argv", ["app", "--backend-url", "http://localhost",
                                        "--vision-only"]), \
                patch("gm65_tof_dual_online_v2.Path.is_file", return_value=True):
            args = arguments()
        self.assertEqual((args.cart_conf, args.gate_conf), (.90, .80))
        self.assertEqual(args.gate_model.name, "gate_v5_candidate.tflite")

    def test_delta_names_direction_and_product(self):
        self.assertEqual(describe_change(Counter(), Counter({"giay uot": 1}),
                                         CATALOG), "+1 Khăn ướt Puri")
        self.assertEqual(describe_change(Counter({"giay uot": 1}), Counter(),
                                         CATALOG), "-1 Khăn ướt Puri")

    def test_confirmation_is_only_printed_after_backend_accepts(self):
        output = io.StringIO()
        with redirect_stdout(output):
            report_backend_result("add", "12345678", {"decision": "accepted"},
                                  FakeBackend())
            report_backend_result("remove", "12345678",
                                  {"decision": "rejected", "reasons": ["cart_mismatch"]},
                                  FakeBackend())
        self.assertIn("ĐÃ THÊM: Khăn ướt Puri", output.getvalue())
        self.assertIn("CHƯA XÁC NHẬN | REMOVE Khăn ướt Puri", output.getvalue())
        self.assertNotIn("ĐÃ XÓA", output.getvalue())


if __name__ == "__main__":
    unittest.main()
