"""Passage capture and bounded AI recovery without Pi hardware or a real model."""
from runtime_paths import PI_DIR

from collections import Counter
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from fusion_core import FusionCoordinator, GateObservation, Policy
from fusion_hardware import BurstCollector, FramePacket
from gate_buffer import (GatePassage, GatePassageCapture, GateRecoveryBudget,
                         PassageFrames, temporal_packets)
from gm65_tof_dual_online_v2 import (adaptive_gate_reason, analyze_gate_buffer,
                                     apply_gate_buffer)


CATALOG = {"g7": {"class": "CAFEG7", "name": "G7"},
           "milk": {"class": "sua Vina", "name": "Milk"}}
HAND = (10, 10, 60, 60)
ITEM = (30, 30, 80, 80)


def packet(index, stamp):
    return FramePacket(index, stamp, np.zeros((100, 100, 3), dtype=np.uint8))


class FakeCamera:
    def __init__(self):
        self.packets = []

    def window(self, first, last):
        return [p for p in self.packets if first <= p.stamp <= last]


class PassageCaptureTest(unittest.TestCase):
    def test_tail_extends_until_stable_but_has_a_deadline(self):
        for stable_at, expected_end in [(10.9, 10.9), (None, 12.0)]:
            camera = FakeCamera()
            camera.packets = [packet(i, 9.5 + i * .05) for i in range(60)]
            capture = GatePassageCapture(tail=.45, tail_max=2.)
            capture.edge("enter", 9.7, camera)
            capture.edge("clear", 10., camera)
            capture.advance(camera, 10.6, tail_complete=False)
            self.assertIsNone(capture.clip(10.))
            if stable_at is not None:
                capture.advance(camera, stable_at, tail_complete=True)
            else:
                capture.advance(camera, 12.1, tail_complete=False)
            clip = capture.clip(10.)
            self.assertEqual(clip.end_at, expected_end)
            self.assertTrue(any(p.stamp > 10.45 for p in clip.packets))
            self.assertTrue(all(p.stamp <= expected_end for p in clip.packets))

    def test_tail_stability_probe_does_not_change_scale_baseline(self):
        from fusion_weight import WeightTracker
        tracker = WeightTracker(-200)
        for index in range(6):
            tracker.append(-404000, 11.3 + index * .1)
        result = tracker.after(11., -400000, 11.8, remember=False)
        self.assertIsNotNone(result)
        self.assertEqual(result.direction, "add")
        self.assertIsNone(tracker.last_settled)
        tracker.after(11., -400000, 11.8)
        self.assertIsNotNone(tracker.last_settled)

    def test_collector_exposes_completed_clip_even_if_main_has_not_drained_edges(self):
        now = time.monotonic()
        camera = FakeCamera()
        camera.packets = [packet(i, now - .7 + i * .04) for i in range(25)]

        class FakeToF:
            def __init__(self):
                self.once = False

            def drain(self):
                if self.once:
                    return []
                self.once = True
                return [("enter", now - .3, 200, None, now - .4),
                        ("clear", now - .1, 8191, now - .2, None)]

        collector = BurstCollector(FakeToF(), camera, adaptive_buffer=True, buffer_tail=.02)
        try:
            deadline = time.monotonic() + .5
            while collector.interaction_clip(now - .1) is None and time.monotonic() < deadline:
                threading.Event().wait(.005)
            clip = collector.interaction_clip(now - .1)
            self.assertIsNotNone(clip)
            self.assertTrue(any(p.stamp < now - .4 for p in clip.packets))
            self.assertTrue(any(now - .3 < p.stamp < now - .1 for p in clip.packets))
            self.assertIn("edge", [row[0] for row in collector.drain()])
            collector.reset_interaction_buffer()
            self.assertIsNone(collector.interaction_clip(now - .1))
        finally:
            collector.close()

    def test_slow_passage_keeps_middle_after_camera_ring_has_expired(self):
        camera = FakeCamera()
        capture = GatePassageCapture(tail=.3)
        camera.packets = [packet(0, 9.7), packet(1, 9.9), packet(2, 10.)]
        capture.edge("enter", 10., camera, raw_enter=9.95)
        for index in range(3, 31):
            stamp = 10. + (index - 2) * .2
            camera.packets = (camera.packets + [packet(index, stamp)])[-3:]
            capture.advance(camera, stamp)
        capture.edge("clear", 15.6, camera, raw_clear=15.3)
        camera.packets = [packet(31, 15.8), packet(32, 15.9), packet(33, 16.1)]
        capture.advance(camera, 16.1)
        clip = capture.clip(15.6)
        self.assertIsNotNone(clip)
        stamps = [p.stamp for p in clip.packets]
        self.assertIn(9.7, stamps)
        self.assertTrue(any(12. < stamp < 14. for stamp in stamps))
        self.assertIn(15.8, stamps)
        self.assertNotIn(16.1, stamps)
        self.assertIsNone(capture.clip(15.7))

    def test_fast_passage_keeps_pre_enter_and_post_clear(self):
        camera = FakeCamera()
        camera.packets = [packet(i, 9.7 + i * .04) for i in range(23)]
        capture = GatePassageCapture(tail=.2)
        capture.edge("enter", 10., camera, raw_enter=9.95)
        capture.edge("clear", 10.1, camera, raw_clear=10.05)
        self.assertIsNone(capture.clip(10.1))
        capture.advance(camera, 10.4)
        clip = capture.clip(10.1)
        self.assertTrue(any(p.stamp < 9.95 for p in clip.packets))
        self.assertTrue(any(10.1 < p.stamp <= 10.3 for p in clip.packets))
        self.assertTrue(all(p.stamp <= 10.3 for p in clip.packets))
        self.assertEqual(len({p.sequence for p in clip.packets}), len(clip.packets))

    def test_new_enter_cuts_old_tail_before_next_passage(self):
        camera = FakeCamera()
        camera.packets = [packet(i, 10. + i * .05) for i in range(20)]
        capture = GatePassageCapture(tail=.8)
        capture.edge("enter", 10., camera)
        capture.edge("clear", 10.2, camera)
        capture.advance(camera, 10.5)
        capture.edge("enter", 10.6, camera, raw_enter=10.4)
        old = capture.clip(10.2)
        self.assertTrue(all(p.stamp < 10.4 for p in old.packets))
        capture.edge("clear", 10.8, camera)
        capture.advance(camera, 11.7)
        self.assertIsNone(capture.clip(10.2))
        new = capture.clip(10.8)
        self.assertTrue(all(p.stamp >= 10.2 for p in new.packets))

    def test_reset_rejects_queued_edges_and_old_clip(self):
        camera = FakeCamera()
        camera.packets = [packet(1, 10.)]
        capture = GatePassageCapture(tail=0.)
        capture.edge("enter", 10., camera)
        capture.edge("clear", 10.2, camera)
        capture.advance(camera, 10.2)
        self.assertIsNotNone(capture.clip(10.2))
        capture.reset(11.)
        capture.edge("enter", 10.5, camera)
        capture.edge("clear", 10.8, camera)
        capture.advance(camera, 12.)
        self.assertIsNone(capture.clip(10.2))
        self.assertIsNone(capture.active)

    def test_frame_and_byte_limits_preserve_time_coverage(self):
        frame = np.zeros((100, 100, 3), dtype=np.uint8)
        buffer = PassageFrames(max_frames=16, max_bytes=frame.nbytes * 12)
        for index in range(1000):
            buffer.append(FramePacket(index, index * .04, frame))
            self.assertLessEqual(len(buffer.packets), 16)
            self.assertLessEqual(buffer.bytes_used, frame.nbytes * 12)
        self.assertEqual(buffer.packets[0].sequence, 0)
        self.assertEqual(buffer.packets[-1].sequence, 999)
        self.assertGreater(buffer.dropped, 0)
        self.assertTrue(any(0 < p.sequence < 999 for p in buffer.packets))

    def test_oversized_frame_is_not_retained(self):
        buffer = PassageFrames(max_bytes=10)
        buffer.append(packet(1, 10.))
        self.assertEqual(buffer.packets, [])
        self.assertEqual(buffer.dropped, 1)

    def test_sampling_covers_time_with_uneven_camera_fps(self):
        packets = [packet(i, stamp) for i, stamp in enumerate(
            [10., 10.01, 10.02, 10.03, 10.04, 10.05, 11., 12., 13.])]
        selected = temporal_packets(packets, 3)
        self.assertEqual([p.stamp for p in selected], [10., 11., 13.])
        selected = temporal_packets(packets, 2, covered=[10., 11.])
        self.assertEqual([p.stamp for p in selected], [12., 13.])


class AdaptiveInferenceTest(unittest.TestCase):
    def test_cache_only_exit_does_not_spend_a_second_ai_budget_for_weak_add(self):
        from gm65_tof_dual_online_v2 import analyze_remove_exit
        packets = [packet(i, 11.5 + i * .04) for i in range(8)]
        rows = [("tay", .95, HAND), ("sua Vina", .93, ITEM)]
        cache = {packets[0].sequence: rows, packets[1].sequence: rows}
        choices, ambiguous, analyzed, calls = analyze_remove_exit(
            packets, cache, lambda _: self.fail("unbudgeted extra inference"),
            {"sua Vina"}, .55, .8, .03, max_missing=0)
        self.assertIn("sua Vina", choices)
        self.assertFalse(ambiguous)
        self.assertEqual((analyzed, calls), (2, 0))

    def test_weak_held_anchor_recovers_two_neighbor_frames_and_reuses_cache(self):
        packets = [packet(i, 10. + i * .04) for i in range(20)]
        cache = {10: [("tay", .79, HAND), ("CAFEG7", .53, ITEM)]}
        calls = []

        def infer(p):
            self.assertNotIn(p.sequence, calls)
            calls.append(p.sequence)
            return ([("tay", .95, HAND), ("CAFEG7", .92, ITEM)]
                    if p.sequence in (9, 11) else [])

        analyzed, used, _ = analyze_gate_buffer(
            packets, cache, infer, {"CAFEG7"}, .55, .80, max_missing=4)
        self.assertIn(9, calls)
        self.assertIn(11, calls)
        self.assertNotIn(10, calls)
        self.assertEqual(used, len(calls))
        self.assertLessEqual(used, 4)
        self.assertEqual(len({p.sequence for p, _ in analyzed}), len(analyzed))

    def test_budget_is_shared_across_repeated_clear_in_one_event(self):
        budget = GateRecoveryBudget(6, 2.5)
        self.assertEqual(budget.remaining("event1", 10.), 6)
        budget.finish(10., 4, 1.)
        self.assertEqual(budget.remaining("event1", 10.), 0)
        self.assertEqual(budget.remaining("event1", 11.), 2)
        budget.finish(11., 2, .8)
        self.assertEqual(budget.remaining("event1", 12.), 0)
        self.assertEqual(budget.remaining("event2", 20.), 6)

    def test_time_limit_stops_between_model_calls(self):
        packets = [packet(i, 10. + i * .1) for i in range(20)]
        clock = [0.]

        def infer(_):
            clock[0] += .7
            return []

        with patch("gm65_tof_dual_online_v2.time.monotonic", side_effect=lambda: clock[0]):
            _, calls, seconds = analyze_gate_buffer(
                packets, {}, infer, {"CAFEG7"}, .55, .8, max_seconds=.5)
        self.assertEqual(calls, 1)
        self.assertEqual(seconds, .7)

    def test_cached_only_and_interrupted_work_do_not_invoke_model(self):
        packets = [packet(i, 10. + i * .1) for i in range(3)]
        cache = {p.sequence: [] for p in packets}
        _, calls, _ = analyze_gate_buffer(packets, cache,
            lambda _: self.fail("duplicate inference"), {"CAFEG7"}, .55, .8)
        self.assertEqual(calls, 0)
        _, calls, _ = analyze_gate_buffer(packets, {},
            lambda _: self.fail("interrupted"), {"CAFEG7"}, .55, .8,
            should_interrupt=lambda: True)
        self.assertEqual(calls, 0)

    def engine(self, action="add", baseline=None):
        engine = FusionCoordinator(CATALOG, Policy(require_weight=True))
        engine.tof_edge("enter", 10., baseline, Counter({"milk": 1}) if action == "remove" else Counter())
        engine.tof_edge("clear", 12., None, None)
        engine.weight_observation(12., action, 60. if action == "add" else -190.)
        engine.gate_batch_processed("clear", 12.)
        engine.exit_observation(12., {}, raw_clear_at=11.8)
        return engine

    def test_middle_and_tail_can_supply_add_identity_without_baseline(self):
        engine = self.engine()
        engine.basket_observation(Counter({"CAFEG7": 1}), 12.4, {"CAFEG7": .95})
        self.assertEqual(adaptive_gate_reason(engine), "add_identity_weak")
        packets = [packet(1, 10.8), packet(2, 12.3)]
        clip = GatePassage(10., 9.9, 12., 11.8, 12.45, tuple(packets), 0)
        rows = [(p, [("tay", .95, HAND), ("CAFEG7", .92, ITEM)]) for p in packets]
        self.assertTrue(apply_gate_buffer(engine, clip, rows, .55, .8))
        self.assertIsNone(adaptive_gate_reason(engine))
        decision = engine.tick(12.6)
        self.assertEqual((decision.action, decision.barcode), ("add", "g7"))
        self.assertIsNone(engine.tick(12.7))

    def test_clean_add_and_confirmed_remove_skip_extra_ai(self):
        engine = self.engine(baseline=Counter())
        engine.basket_observation(Counter({"CAFEG7": 1}), 12.4, {"CAFEG7": .95})
        self.assertIsNone(adaptive_gate_reason(engine))
        engine = self.engine("remove")
        engine.exit_observation(12., {"sua Vina": [GateObservation(11.7, "sua Vina", .95, True)]},
                                raw_clear_at=11.8)
        self.assertIsNone(adaptive_gate_reason(engine))

    def test_old_and_post_clear_product_cannot_supply_remove_evidence(self):
        engine = self.engine("remove")
        packets = [packet(1, 10.3), packet(2, 10.4), packet(3, 12.2), packet(4, 12.3)]
        clip = GatePassage(10., 9.9, 12., 11.8, 12.45, tuple(packets), 0)
        rows = [(p, [("tay", .95, HAND), ("sua Vina", .99, ITEM)]) for p in packets]
        apply_gate_buffer(engine, clip, rows, .55, .8)
        self.assertEqual(list(engine.event.exit_evidence.rows), [])
        self.assertIsNone(engine.tick(12.6))
        self.assertEqual(engine.event.pending_scan[2], "cam2_outward_unconfirmed")

    def test_recent_two_frames_can_recover_remove_but_unlocked_label_cannot(self):
        for label, expected in [("sua Vina", "milk"), ("CAFEG7", None)]:
            engine = self.engine("remove")
            packets = [packet(1, 11.6), packet(2, 11.7)]
            clip = GatePassage(10., 9.9, 12., 11.8, 12.45, tuple(packets), 0)
            rows = [(p, [("tay", .95, HAND), (label, .92, ITEM)]) for p in packets]
            apply_gate_buffer(engine, clip, rows, .55, .8)
            decision = engine.tick(12.6)
            self.assertEqual(decision.barcode if decision else None, expected)

    def test_conflicting_held_classes_force_scan(self):
        engine = self.engine()
        engine.basket_observation(Counter({"CAFEG7": 1}), 12.4, {"CAFEG7": .95})
        packets = [packet(1, 11.5), packet(2, 11.6)]
        clip = GatePassage(10., 9.9, 12., 11.8, 12.45, tuple(packets), 0)
        rows = [(p, [("tay", .95, HAND), ("CAFEG7", .92, ITEM),
                     ("sua Vina", .93, ITEM)]) for p in packets]
        apply_gate_buffer(engine, clip, rows, .55, .8)
        self.assertTrue(engine.event.gate_ambiguous)
        self.assertIsNone(engine.tick(14.))
        self.assertNotEqual(engine.event.state, "await_backend")

    def test_low_confidence_or_missing_hand_cannot_recover_add(self):
        for detections in [[("tay", .95, HAND), ("CAFEG7", .53, ITEM)],
                           [("CAFEG7", .99, ITEM)]]:
            engine = self.engine()
            engine.basket_observation(Counter({"CAFEG7": 1}), 12.4, {"CAFEG7": .95})
            packets = [packet(1, 11.5), packet(2, 11.6)]
            clip = GatePassage(10., 9.9, 12., 11.8, 12.45, tuple(packets), 0)
            apply_gate_buffer(engine, clip, [(p, detections) for p in packets], .55, .8)
            self.assertIsNone(engine.add_without_baseline_label(engine.event))

    def test_clip_from_other_passage_and_foreign_frames_are_ignored(self):
        engine = self.engine()
        own = packet(1, 11.5)
        clip = GatePassage(9., 8.9, 11., 10.8, 11.45, (own,), 0)
        rows = [(own, [("tay", .95, HAND), ("CAFEG7", .99, ITEM)])]
        self.assertFalse(apply_gate_buffer(engine, clip, rows, .55, .8))
        clip = GatePassage(10., 9.9, 12., 11.8, 12.45, (own,), 0)
        foreign = packet(2, 12.2)
        apply_gate_buffer(engine, clip, [(foreign, rows[0][1])], .55, .8)
        self.assertEqual(list(engine.event.crossing.rows), [])


if __name__ == "__main__":
    unittest.main()
