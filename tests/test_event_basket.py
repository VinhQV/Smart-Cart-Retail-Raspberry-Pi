from runtime_paths import PI_DIR
import unittest
from collections import Counter

import numpy as np

from fusion_hardware import FramePacket
from fusion_core import FusionCoordinator
from gm65_tof_dual_online_v2 import (BasketObserver, RemoveInferenceSchedule,
                                     gate_candidate, record_gate_evidence,
                                     select_remove_clip, sample_add_views)
from product_labels import CLASS_NAMES_11


class FakeCamera:
    def __init__(self, values):
        self.packets = [FramePacket(i, stamp, np.full((2, 2, 3), count, np.uint8))
                        for i, (stamp, count) in enumerate(values)]

    def window(self, start, end):
        return [packet for packet in self.packets if start <= packet.stamp <= end]


class FakeDetector:
    def __init__(self):
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return [((0, 0, 1, 1), 4, .95)] * int(frame[0, 0, 0])


class EventBasketTest(unittest.TestCase):
    def test_milk_stays_stable_while_locked_poca_flickers_in_one_frame(self):
        milk = CLASS_NAMES_11.index("sua Vina")
        snack = CLASS_NAMES_11.index("BIMBIMPOCA")

        class Detector:
            def detect(self, frame):
                rows = [((0, 0, 1, 1), milk, .95)] * 2
                if frame[0, 0, 0]:
                    rows.append(((1, 1, 2, 2), snack, .94))
                return rows

        camera = FakeCamera([(1., 0), (1.3, 1), (1.6, 0)])
        basket = BasketObserver(Detector(), .90)
        self.assertIsNone(basket.sample(camera, .9, 1.7)[0])
        counts, _, used = basket.sample(camera, .9, 1.7,
                                        Counter({"sua Vina": 1, "BIMBIMPOCA": 1}))
        self.assertEqual((counts, used), (Counter({"sua Vina": 2}), 0))  # Cached detections.
        self.assertEqual(basket.last_scores, {"sua Vina": .95})
        self.assertEqual(basket.last_locked_wobble, ("BIMBIMPOCA",))
        # Khi Poca chua nam trong backend, dao dong cua no van la xung dot.
        self.assertIsNone(basket.sample(camera, .9, 1.7,
                                        Counter({"sua Vina": 1}))[0])

    def test_new_milk_quantity_must_agree_in_all_three_frames(self):
        milk = CLASS_NAMES_11.index("sua Vina")

        class Detector:
            def detect(self, frame):
                return [((0, 0, 1, 1), milk, .96)] * int(frame[0, 0, 0])

        camera = FakeCamera([(1., 1), (1.3, 2), (1.6, 2)])
        basket = BasketObserver(Detector(), .90)
        self.assertIsNone(basket.sample(camera, .9, 1.7,
                                        Counter({"sua Vina": 1}))[0])

    def test_parallel_add_keeps_before_strict_and_relaxes_only_locked_after(self):
        class Detector:
            def detect(self, frame):
                label = CLASS_NAMES_11.index("sua Vina")
                return [((0, 0, 1, 1), label, .96)] * int(frame[0, 0, 0])

        camera = FakeCamera([(1., 0), (1.3, 1), (1.6, 0)])
        observer = BasketObserver(Detector(), .90)
        before, after = sample_add_views(observer, camera.packets, camera.packets,
                                         Counter({"sua Vina": 1}))
        self.assertIsNone(before.counts)
        self.assertEqual(after.counts, Counter())
        self.assertEqual(after.locked_wobble, ("sua Vina",))

    def test_ai_is_idle_until_event_and_uses_pre_and_post_buffers(self):
        detector = FakeDetector()
        camera = FakeCamera([(1., 0), (1.3, 0), (1.6, 0),
                             (2.2, 1), (2.5, 1), (2.8, 1)])
        basket = BasketObserver(detector, .85)
        self.assertEqual(detector.calls, 0)
        before, _, used = basket.sample(camera, .9, 1.7)
        self.assertEqual((before, used), (Counter(), 3))
        after, _, used = basket.sample(camera, 2.1, 2.9)
        self.assertEqual((after, used), (Counter({"giay uot": 1}), 3))
        self.assertEqual(basket.last_scores, {"giay uot": .95})
        self.assertEqual(len(basket.last_boxes), 3)
        self.assertEqual(basket.last_boxes[0]["giay uot"], ((0, 0, 1, 1),))
        self.assertEqual(detector.calls, 6)

    def test_live_ai_is_rate_limited_without_pausing_capture(self):
        schedule = RemoveInferenceSchedule(5.0)
        self.assertTrue(schedule.allow(10., 10.))
        self.assertFalse(schedule.allow(10.1, 10.1))
        self.assertTrue(schedule.allow(10.21, 10.21))
        schedule.begin_interaction()
        self.assertTrue(schedule.allow(11., 11.))

    def test_interruption_stops_remaining_basket_inference_frames(self):
        detector = FakeDetector()
        camera = FakeCamera([(1., 1), (1.3, 1), (1.6, 1)])
        basket = BasketObserver(detector, .85,
                                should_interrupt=lambda: detector.calls >= 1)
        stable, _, used = basket.sample(camera, .9, 1.7)
        self.assertIsNone(stable)
        self.assertEqual((used, detector.calls), (1, 1))

    def test_missing_or_disagreeing_frames_do_not_claim_stability(self):
        detector = FakeDetector()
        camera = FakeCamera([(1., 0), (1.3, 1), (1.6, 1)])
        basket = BasketObserver(detector, .85)
        self.assertEqual(basket.sample(camera, .9, 1.2)[2], 0)
        self.assertIsNone(basket.sample(camera, .9, 1.7)[0])

    def test_later_post_window_can_detect_item_after_early_empty_view(self):
        detector = FakeDetector()
        camera = FakeCamera([(1.5, 0), (1.7, 0), (1.9, 0),
                             (3.0, 1), (3.2, 1), (3.4, 1)])
        basket = BasketObserver(detector, .85)
        self.assertEqual(basket.sample(camera, 1.4, 2.0)[0], Counter())
        self.assertEqual(basket.sample(camera, 2.7, 3.5)[0],
                         Counter({"giay uot": 1}))

    def test_remove_tracker_ignores_background_product_but_flags_two_near_hand(self):
        engine = FusionCoordinator({"123": {"class": "giay uot", "name": "Khan"},
                                    "456": {"class": "sua Vina", "name": "Sua"}})
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}), Counter({"123": 1}))
        frame = np.zeros((100, 100, 3), dtype=np.uint8)
        hand = ("tay", .95, np.array([10, 10, 40, 40]))
        towel = ("giay uot", .90, np.array([15, 15, 45, 45]))
        background = ("sua Vina", .99, np.array([75, 75, 95, 95]))
        record_gate_evidence(engine, FramePacket(1, 10.1, frame),
                             [hand, towel, background], .55, .80,
                             handheld_only=True)
        self.assertEqual(engine.event.crossing.hits("giay uot"), 1)
        self.assertFalse(engine.event.gate_ambiguous)
        nearby = ("sua Vina", .93, np.array([20, 20, 45, 45]))
        record_gate_evidence(engine, FramePacket(2, 10.2, frame),
                             [hand, towel, nearby], .55, .80,
                             handheld_only=True)
        self.assertTrue(engine.event.gate_ambiguous)

    def test_handheld_gate_candidate_beats_more_confident_background_item(self):
        hand = ("tay", .95, np.array([0, 0, 50, 50]))
        held = ("giay uot", .86, np.array([45, 30, 75, 70]))
        background = ("sua Vina", .99, np.array([250, 250, 300, 300]))
        self.assertEqual(gate_candidate([hand, held, background], 400, 400,
                                        .55, .80), ("giay uot", .86, True))
        separated = ("giay uot", .86, np.array([75, 30, 105, 70]))
        self.assertEqual(gate_candidate([hand, separated], 400, 400,
                                        .55, .80)[2], False)
        self.assertEqual(gate_candidate([hand, separated], 400, 400,
                                        .55, .80, .05)[2], True)

    def test_remove_clip_chooses_supported_best_frame_not_isolated_false_peak(self):
        frame = np.zeros((100, 100, 3), dtype=np.uint8)
        hand = ("tay", .95, np.array([10, 10, 45, 50]))
        wet = np.array([20, 20, 65, 70])
        milk = np.array([20, 20, 65, 70])
        detected = []
        for index in range(51):
            detections = [hand]
            if 20 <= index <= 30:
                detections.append(("giay uot", .96 if index == 25 else .86,
                                   wet))
            if index == 35:
                detections.append(("sua Vina", .99, milk))
            detected.append((FramePacket(index, 10. + index / 26., frame), detections))
        choices = select_remove_clip(detected, {"giay uot", "sua Vina"}, .55, .80)
        self.assertEqual(set(choices), {"giay uot"})
        self.assertEqual(choices["giay uot"].frame_index, 25)
        self.assertGreaterEqual(len(choices["giay uot"].supporting), 2)


if __name__ == "__main__":
    unittest.main()
