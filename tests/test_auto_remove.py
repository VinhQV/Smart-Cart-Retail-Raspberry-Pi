"""Production REMOVE: outward CAM2 evidence can identify a hidden cart item."""
from runtime_paths import PI_DIR

from collections import Counter
import unittest

import numpy as np

from fusion_core import FusionCoordinator, GateObservation
from fusion_hardware import FramePacket, RangeGate
from gm65_tof_dual_online_v2 import (analyze_remove_exit,
                                     last_empty_hand_return,
                                     remember_exit_add_hints,
                                     select_remove_clip,
                                     summarize_exit_detections)


CATALOG = {"wet": {"class": "giay uot", "name": "Puri"},
           "milk": {"class": "sua Vina", "name": "Vinamilk"}}
HAND = (5, 5, 40, 40)
ITEM = (25, 25, 75, 75)


def event(before, after, exit_labels=(), ambiguous=False):
    engine = FusionCoordinator(CATALOG)
    backend = Counter({"wet": before.get("giay uot", 0),
                       "milk": before.get("sua Vina", 0)})
    engine.tof_edge("enter", 10., Counter(before), backend)
    engine.tof_edge("clear", 10.5, None, None)
    evidence = {label: [GateObservation(10.31, label, .9, True),
                        GateObservation(10.45, label, .92, True)]
                for label in exit_labels}
    engine.exit_observation(10.5, evidence, ambiguous)
    engine.basket_observation(Counter(after), 10.85)
    return engine


class AutoRemoveTest(unittest.TestCase):
    def test_scale_mode_can_use_one_good_cam2_exit_frame(self):
        packet = FramePacket(1, 10.4,
                             np.zeros((100, 100, 3), dtype=np.uint8))
        detected = [(packet, [("tay", .96, HAND),
                              ("giay uot", .93, ITEM)])]
        self.assertEqual(select_remove_clip(detected, {"giay uot"}, .55, .8), {})
        choice = select_remove_clip(detected, {"giay uot"}, .55, .8,
                                    min_hits=1)
        self.assertEqual(len(choice["giay uot"].supporting), 1)

    def test_add_wipes_add_milk_over_wipes_then_remove_hidden_wipes(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.7,
                                  {"giay uot": .95})
        self.assertEqual(engine.tick(11.).barcode, "wet")
        engine.backend_accepted()

        engine.tof_edge("enter", 20., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.gate_hint(20.1, "sua Vina", .65)
        engine.tof_edge("clear", 20.3, None, None)
        engine.gate_batch_processed("clear", 20.3)
        engine.basket_observation(Counter({"sua Vina": 1}), 20.7,
                                  {"sua Vina": .95})
        self.assertEqual(engine.tick(21.).barcode, "milk")
        self.assertEqual(engine.event.locked_hidden, Counter({"giay uot": 1}))
        engine.backend_accepted()

        engine.tof_edge("enter", 30., Counter({"sua Vina": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.tof_edge("clear", 30.5, None, None)
        engine.exit_observation(30.5, {"giay uot": [
            GateObservation(30.31, "giay uot", .91, True),
            GateObservation(30.45, "giay uot", .94, True)]})
        engine.basket_observation(Counter({"sua Vina": 1}), 30.85)
        decision = engine.tick(30.9)
        self.assertEqual((decision.action, decision.barcode), ("remove", "wet"))

    def test_cached_exit_frame_can_supply_incoming_add_hint(self):
        catalog = {**CATALOG, "pho": {"class": "pho goi", "name": "Vifon"}}
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        packet = FramePacket(1, 10.2,
                             np.zeros((100, 100, 3), dtype=np.uint8))
        remember_exit_add_hints(
            engine, [packet], {1: [("tay", .96, HAND),
                                   ("pho goi", .64, ITEM)]})
        self.assertEqual(engine.event.gate_hints, {"pho goi": .64})
        engine.tof_edge("clear", 10.5, None, None)
        engine.gate_batch_processed("clear", 10.5)
        engine.basket_observation(Counter({"pho goi": 1}), 10.9,
                                  {"pho goi": .94})
        self.assertEqual(engine.tick(11.).barcode, "pho")

    def test_matching_exit_and_unique_decrement_remove_once(self):
        engine = event({"giay uot": 1, "sua Vina": 1},
                       {"sua Vina": 1}, ("giay uot",))
        decision = engine.tick(10.9)
        self.assertEqual((decision.action, decision.barcode), ("remove", "wet"))
        self.assertEqual(decision.evidence, "tof+cam2_exit+backend_inventory")
        self.assertIsNone(engine.tick(11.0))
        engine.backend_accepted()
        self.assertIsNone(engine.tick(11.1))

    def test_old_exit_product_cannot_remove_after_later_empty_passage(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1, "sua Vina": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {})
        engine.tof_edge("enter", 10.8, None, None)
        engine.tof_edge("clear", 11.2, None, None)
        engine.exit_observation(11.2, {"giay uot": [
            GateObservation(11.02, "giay uot", .98, True),
            GateObservation(11.15, "giay uot", .99, True)]})
        engine.tof_edge("enter", 11.6, None, None)
        engine.tof_edge("clear", 12.1, None, None)
        engine.exit_observation(12.1, {})
        engine.basket_observation(Counter({"sua Vina": 1}), 12.5)
        self.assertIsNone(engine.tick(12.6))
        self.assertEqual(engine.event.pending_scan[2], "cam2_outward_unconfirmed")

    def test_repeated_tof_clear_with_two_products_requires_scan(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1, "sua Vina": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.31, "giay uot", .91, True),
            GateObservation(10.43, "giay uot", .92, True)]})
        engine.tof_edge("enter", 10.8, None, None)
        engine.tof_edge("clear", 11.2, None, None)
        engine.exit_observation(11.2, {"sua Vina": [
            GateObservation(11.02, "sua Vina", .91, True),
            GateObservation(11.15, "sua Vina", .92, True)]})
        engine.basket_observation(Counter({"sua Vina": 1}), 11.6)
        self.assertIsNone(engine.tick(11.7))
        self.assertEqual(engine.event.state, "pending_scan")

    def test_old_exit_evidence_expires(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.31, "giay uot", .91, True),
            GateObservation(10.43, "giay uot", .92, True)]})
        engine.tof_edge("enter", 11., None, None)
        engine.tof_edge("clear", 16., None, None)
        engine.exit_observation(16., {})
        engine.basket_observation(Counter(), 16.4)
        self.assertIsNone(engine.tick(16.5))
        self.assertEqual(engine.event.pending_scan[2], "cam2_outward_unconfirmed")

    def test_hand_only_and_no_change_end_without_remove(self):
        engine = event({"giay uot": 1}, {"giay uot": 1})
        self.assertIsNone(engine.tick(11.2))
        self.assertIsNone(engine.event)

    def test_unchanged_cam0_does_not_veto_outward_cam2(self):
        engine = event({"giay uot": 1}, {"giay uot": 1}, ("giay uot",))
        self.assertEqual(engine.tick(10.9).barcode, "wet")

    def test_hidden_milk_seen_early_in_exit_clip_can_be_removed(self):
        # A covered carton crosses CAM2 before ToF finally reports CLEAR.
        # CAM0 sees only the covering item both before and after removal.
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.tof_edge("clear", 10.8, None, None)
        engine.exit_observation(10.8, {"sua Vina": [
            GateObservation(10.15, "sua Vina", .88, True),
            GateObservation(10.27, "sua Vina", .93, True)]})
        engine.basket_observation(Counter({"giay uot": 1}), 11.1)
        decision = engine.tick(11.2)
        self.assertEqual((decision.action, decision.barcode),
                         ("remove", "milk"))

    def test_ambiguous_hidden_milk_exit_requests_scan(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.tof_edge("clear", 10.8, None, None)
        engine.exit_observation(10.8, {"sua Vina": [
            GateObservation(10.53, "sua Vina", .9, True),
            GateObservation(10.65, "sua Vina", .94, True)]},
            ambiguous=True)
        engine.basket_observation(Counter({"giay uot": 1}), 11.1)
        self.assertIsNone(engine.tick(11.2))
        self.assertEqual(engine.event.pending_scan,
                         ("remove", None, "cam2_exit_ambiguous"))

    def test_hidden_wipes_removed_while_cam0_only_sees_milk(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"sua Vina": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.31, "giay uot", .91, True),
            GateObservation(10.45, "giay uot", .93, True)]})
        engine.basket_observation(Counter({"sua Vina": 1}), 10.85)
        decision = engine.tick(10.9)
        self.assertEqual((decision.action, decision.barcode), ("remove", "wet"))

    def test_hidden_wipes_rearranged_and_empty_hand_does_not_remove(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"sua Vina": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.tof_edge("clear", 10.8, None, None)
        engine.exit_observation(10.8, {"giay uot": [
            GateObservation(10.31, "giay uot", .91, True),
            GateObservation(10.43, "giay uot", .92, True)]},
            empty_hand_at=10.7)
        engine.basket_observation(Counter({"sua Vina": 1}), 11.1)
        self.assertIsNone(engine.tick(11.2))
        self.assertIsNone(engine.event)

    def test_add_same_class_is_not_mistaken_for_remove_without_empty_hand_frames(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.gate_observation(GateObservation(10.15, "giay uot", .91, True))
        engine.tof_edge("clear", 10.8, None, None)
        engine.exit_observation(10.8, {"giay uot": [
            GateObservation(10.41, "giay uot", .91, True),
            GateObservation(10.53, "giay uot", .92, True)]})
        engine.gate_batch_processed("clear", 10.8)
        engine.basket_observation(Counter({"giay uot": 2}), 11.1,
                                  {"giay uot": .95})
        decision = engine.tick(11.2)
        self.assertEqual((decision.action, decision.barcode), ("add", "wet"))

    def test_cam2_cannot_remove_label_absent_from_backend_cart(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"sua Vina": 1}),
                        Counter({"milk": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.31, "giay uot", .91, True),
            GateObservation(10.45, "giay uot", .92, True)]})
        engine.basket_observation(Counter({"sua Vina": 1}), 10.85)
        self.assertIsNone(engine.tick(10.9))

    def test_rearrangement_empty_hand_after_product_blocks_auto_remove(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.tof_edge("clear", 10.8, None, None)
        engine.exit_observation(10.8, {"giay uot": [
            GateObservation(10.31, "giay uot", .91, True),
            GateObservation(10.43, "giay uot", .92, True)]},
            empty_hand_at=10.7)
        # CAM0 falsely lost the item because it was placed under another.
        engine.basket_observation(Counter(), 11.1)
        self.assertIsNone(engine.tick(11.2))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "rearrangement_empty_hand")

    def test_rearrangement_across_two_tof_clears_keeps_empty_hand_veto(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.31, "giay uot", .91, True),
            GateObservation(10.43, "giay uot", .92, True)]})
        engine.tof_edge("enter", 10.8, None, None)
        engine.tof_edge("clear", 11.3, None, None)
        engine.exit_observation(11.3, {}, empty_hand_at=11.2)
        engine.basket_observation(Counter(), 11.6)
        self.assertIsNone(engine.tick(11.7))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "rearrangement_empty_hand")

    def test_handheld_product_after_empty_hand_can_still_remove(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.tof_edge("clear", 10.8, None, None)
        engine.exit_observation(10.8, {"giay uot": [
            GateObservation(10.61, "giay uot", .91, True),
            GateObservation(10.73, "giay uot", .92, True)]},
            empty_hand_at=10.4)
        engine.basket_observation(Counter(), 11.1)
        self.assertEqual(engine.tick(11.2).action, "remove")

    def test_unknown_exit_requires_scan(self):
        engine = event({"giay uot": 1}, {}, ())
        self.assertIsNone(engine.tick(10.9))
        self.assertEqual(engine.event.state, "pending_scan")
        self.assertEqual(engine.event.pending_scan[2], "cam2_outward_unconfirmed")

    def test_cam2_outward_label_decides_even_when_cam0_disagrees(self):
        engine = event({"giay uot": 1, "sua Vina": 1},
                       {"sua Vina": 1}, ("sua Vina",))
        self.assertEqual(engine.tick(10.9).barcode, "milk")

    def test_two_cam0_decrements_do_not_override_unique_cam2_exit(self):
        engine = event({"giay uot": 1, "sua Vina": 1},
                       {}, ("giay uot",))
        self.assertEqual(engine.tick(10.9).barcode, "wet")

    def test_ambiguous_exit_cannot_remove(self):
        engine = event({"giay uot": 1, "sua Vina": 1},
                       {"sua Vina": 1}, ("giay uot", "sua Vina"))
        self.assertIsNone(engine.tick(10.9))
        self.assertEqual(engine.event.state, "pending_scan")

    def test_missing_cam0_before_still_removes_with_cam2(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., None, Counter({"wet": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.3, "giay uot", .9, True),
            GateObservation(10.42, "giay uot", .92, True)]})
        engine.basket_observation(Counter(), 10.85)
        self.assertEqual(engine.tick(12.1).barcode, "wet")

    def test_missing_cam0_after_still_removes_with_cam2(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.tof_edge("clear", 10.5, None, None)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.3, "giay uot", .9, True),
            GateObservation(10.42, "giay uot", .92, True)]})
        self.assertEqual(engine.tick(12.8).barcode, "wet")

    def test_clip_selector_requires_two_nearby_cam2_frames(self):
        packet = FramePacket(1, 10.4, np.zeros((100, 100, 3), dtype=np.uint8))
        detections = [("tay", .95, HAND), ("giay uot", .95, ITEM)]
        cache = {1: detections}
        choices, ambiguous, analyzed, missing = analyze_remove_exit(
            [packet], cache, lambda _: self.fail("duplicate inference"),
            {"giay uot"}, .55, .8, .03)
        self.assertEqual(choices, {})
        self.assertFalse(ambiguous)
        self.assertEqual((analyzed, missing), (1, 0))

    def test_different_near_hand_classes_across_exit_are_ambiguous(self):
        packets = [FramePacket(index, 10.3 + index * .12,
                               np.zeros((100, 100, 3), dtype=np.uint8))
                   for index in range(2)]
        cache = {0: [("tay", .95, HAND), ("giay uot", .93, ITEM)],
                 1: [("tay", .95, HAND), ("sua Vina", .94, ITEM)]}
        _, ambiguous, _, _ = analyze_remove_exit(
            packets, cache, lambda _: self.fail("duplicate inference"),
            {"giay uot", "sua Vina"}, .55, .8, .03)
        self.assertTrue(ambiguous)

    def test_exit_samples_early_product_and_neighbor_frame(self):
        packets = [FramePacket(index, 10. + index * .04,
                               np.zeros((100, 100, 3), dtype=np.uint8))
                   for index in range(20)]
        cache = {}

        def infer(packet):
            rows = ([("tay", .95, HAND), ("pho goi", .92, ITEM)]
                    if packet.sequence in (4, 5) else [])
            cache[packet.sequence] = rows
            return rows

        choices, ambiguous, analyzed, missing = analyze_remove_exit(
            packets, cache, infer, {"pho goi"}, .55, .8, .03)
        self.assertIn("pho goi", choices)
        self.assertEqual(len(choices["pho goi"].supporting), 2)
        self.assertFalse(ambiguous)
        self.assertLessEqual(missing, 10)
        scores, near, hand_frames, inspected = summarize_exit_detections(
            packets, cache, .55, .03)
        self.assertEqual(scores["pho goi"], .92)
        self.assertEqual(near["pho goi"], 2)
        self.assertEqual(hand_frames, 2)
        self.assertEqual(inspected, analyzed)

    def test_empty_hand_requires_two_late_frames(self):
        packets = [FramePacket(index, 10.2 + index * .12,
                               np.zeros((100, 100, 3), dtype=np.uint8))
                   for index in range(4)]
        cache = {0: [("tay", .95, HAND), ("giay uot", .92, ITEM)],
                 1: [("tay", .95, HAND), ("giay uot", .91, ITEM)],
                 2: [("tay", .95, HAND)],
                 3: [("tay", .95, HAND)]}
        self.assertAlmostEqual(last_empty_hand_return(packets, cache, .55, .03),
                               packets[3].stamp)
        self.assertIsNone(last_empty_hand_return(packets[:-1], cache, .55, .03))

    def test_live_product_still_checks_final_empty_hand_frames(self):
        packets = [FramePacket(index, 10. + index * .04,
                               np.zeros((100, 100, 3), dtype=np.uint8))
                   for index in range(20)]
        cache = {2: [("tay", .95, HAND), ("giay uot", .92, ITEM)],
                 3: [("tay", .95, HAND), ("giay uot", .91, ITEM)]}

        def infer(packet):
            rows = [("tay", .95, HAND)]
            cache[packet.sequence] = rows
            return rows

        choices, _, _, missing = analyze_remove_exit(
            packets, cache, infer, {"giay uot"}, .55, .8, .03)
        self.assertIn("giay uot", choices)
        self.assertEqual(missing, 3)
        self.assertIsNotNone(last_empty_hand_return(packets, cache, .55, .03))

    def test_temporary_tof_clear_keeps_same_interaction(self):
        gate = RangeGate(600, hits=2, clear=3)
        sequence = [400, 400, 8190, 400, 8190, 8190, 8190]
        self.assertEqual([gate.update(distance, index * .05)
                          for index, distance in enumerate(sequence)],
                         [None, "enter", None, None, None, None, "clear"])
        self.assertEqual(gate.last_clear_raw_at, .20)

    def test_range_gate_can_aggregate_future_tof_sensors(self):
        gate = RangeGate(600, hits=2, clear=3)
        self.assertIsNone(gate.update((8190, 350, 8190), 1.))
        self.assertEqual(gate.update((8190, 400, 8190), 1.05), "enter")
        self.assertIsNone(gate.update((8190, 8190, 500), 1.10))
        self.assertTrue(gate.present)


if __name__ == "__main__":
    unittest.main()
