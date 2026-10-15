from runtime_paths import PI_DIR
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from fusion_hardware import (BurstCollector, CameraWorker, FramePacket,
                             MultiRangeGate, RangeGate, calibrate_tof_baselines)


class ThreeToFGateTest(unittest.TestCase):
    def test_absolute_gate_any_below_500_and_all_clear(self):
        gate = RangeGate(500, 2, 3)
        self.assertIsNone(gate.update((8191, 8190, 8191), 0))
        self.assertIsNone(gate.update((8191, 155, 8191), .1))
        self.assertEqual(gate.update((8191, 160, 8191), .2), "enter")
        self.assertEqual(gate.last_enter_raw_at, .1)
        self.assertIsNone(gate.update((600, 8191, 700), .3))
        self.assertIsNone(gate.update((8191, 8191, 8191), .4))
        self.assertEqual(gate.update((8191, 8191, 8191), .5), "clear")
        self.assertEqual(gate.last_clear_raw_at, .3)

    def test_empty_third_sensor_below_600_does_not_enter(self):
        gate = MultiRangeGate((690, 650, 480), (100, 70, 100), 2, 3)
        for index in range(20):
            self.assertIsNone(gate.update((680, 635, 475), index * .05))
        self.assertFalse(gate.present)

    def test_one_event_across_overlapping_zones(self):
        gate = MultiRangeGate((690, 650, 480), (100, 70, 100), 2, 3)
        self.assertIsNone(gate.update((500, 640, 470), .0))
        self.assertEqual(gate.update((500, 640, 470), .1), "enter")
        self.assertIsNone(gate.update((500, 510, 470), .2))
        self.assertIsNone(gate.update((680, 510, 470), .3))
        self.assertIsNone(gate.update((680, 640, 470), .4))
        self.assertIsNone(gate.update((680, 640, 470), .5))
        self.assertEqual(gate.update((680, 640, 470), .6), "clear")
        self.assertEqual(gate.last_interaction_seen, (True, True, False))

    def test_startup_rejects_occupied_or_noisy_cart(self):
        self.assertEqual(calibrate_tof_baselines([(690, 650, 480)] * 12,
                         (690, 650, 480)), (690, 650, 480))
        with self.assertRaises(RuntimeError):
            calibrate_tof_baselines([(690, 650, 200)] * 12,
                                    (690, 650, 480))
        with self.assertRaises(RuntimeError):
            calibrate_tof_baselines([(690, 650, 480), (690, 650, 300)],
                                    (690, 650, 480))

    def test_startup_tolerates_occasional_invalid_range(self):
        samples = [(690, 650, 480)] * 20 + [(8191, 650, 480)] * 4
        self.assertEqual(calibrate_tof_baselines(samples, (690, 650, 480)),
                         (690, 650, 480))
        samples = [(690, 650, 480)] * 10 + [(8191, 650, 480)] * 14
        with self.assertRaisesRegex(RuntimeError, "10/24 valid"):
            calibrate_tof_baselines(samples, (690, 650, 480))


class CameraRecoveryTest(unittest.TestCase):
    def test_buffer_setting_persists_after_usb_reconnect(self):
        import cv2
        for requested in (None, 4):
            with self.subTest(buffer_frames=requested):
                captures = []

                class FakeCapture:
                    def __init__(self, *_):
                        self.index = len(captures)
                        self.settings = {}
                        self.released = False
                        captures.append(self)

                    def isOpened(self):
                        return True

                    def set(self, prop, value):
                        self.settings[prop] = value
                        return True

                    def get(self, prop):
                        return self.settings.get(prop, 0)

                    def read(self):
                        time.sleep(.005)
                        return (False, None) if self.index == 0 else (True, np.zeros((2, 2, 3), dtype=np.uint8))

                    def release(self):
                        self.released = True

                options = {} if requested is None else {"buffer_frames": requested}
                with patch("fusion_hardware.cv2.VideoCapture", FakeCapture):
                    camera = CameraWorker("test", "0", 640, 480, 30, **options)
                    try:
                        deadline = time.monotonic() + 1
                        while camera.snapshot()[0] is None and time.monotonic() < deadline:
                            time.sleep(.005)
                        self.assertIsNotNone(camera.snapshot()[0])
                        self.assertGreaterEqual(len(captures), 2)
                        self.assertTrue(all(cap.settings[cv2.CAP_PROP_BUFFERSIZE] ==
                                            (1 if requested is None else requested) for cap in captures))
                    finally:
                        camera.close()
                    self.assertTrue(all(cap.released for cap in captures))

    def test_invalid_buffer_setting_does_not_open_camera(self):
        with patch("fusion_hardware.cv2.VideoCapture") as capture:
            for buffers in (0, -1, 33, 1.5):
                with self.assertRaises(ValueError):
                    CameraWorker("test", "0", 640, 480, 30, buffer_frames=buffers)
            capture.assert_not_called()

    def test_clear_freezes_passage_before_raw_clear_despite_long_debounce(self):
        stamp = time.monotonic()
        packets = [FramePacket(index, stamp + offset,
                               np.zeros((2, 2, 3), dtype=np.uint8))
                   for index, offset in enumerate((-1.5, -1.2, -.9, -.6, -.1, .05))]

        class FakeToF:
            def __init__(self):
                self.readings = [("clear", stamp, 8190, stamp - .6)]

            def drain(self):
                readings, self.readings = self.readings, []
                return readings

        class FakeCamera:
            def window(self, first, last):
                return [packet for packet in packets
                        if first <= packet.stamp <= last]

        collector = BurstCollector(FakeToF(), FakeCamera(), exit_window=.8)
        try:
            deadline = time.monotonic() + .5
            rows = []
            while time.monotonic() < deadline and not any(row[0] == "exit" for row in rows):
                rows.extend(collector.drain())
                time.sleep(.01)
            exits = [row for row in rows if row[0] == "exit"]
            self.assertEqual(len(exits), 1)
            self.assertEqual([packet.sequence for packet in exits[0][3][0]],
                             [1, 2, 3])
            self.assertEqual(exits[0][3][1], stamp - .6)
        finally:
            collector.close()

    def test_weight_is_frozen_at_raw_enter_before_main_consumes_queue(self):
        from fusion_weight import WeightTracker
        stamp = time.monotonic()
        tracker = WeightTracker(-200)
        for index in range(8):
            tracker.append(-400000, stamp - 1.2 + index * .1)

        class FakeToF:
            def drain(self):
                if getattr(self, "done", False):
                    return []
                self.done = True
                return [("enter", stamp, (300, 8191, 8191), None, stamp - .2)]

        class FakeCamera:
            def window(self, first, last):
                return []

        collector = BurstCollector(FakeToF(), FakeCamera(), scale_tracker=tracker)
        try:
            deadline = time.monotonic() + .5
            while collector.output.empty() and time.monotonic() < deadline:
                time.sleep(.01)
            # Gia lap AI/main bi cham, cac mau cu da bi day khoi ring.
            for index in range(600):
                tracker.append(-420000, stamp + 1 + index * .0125)
            self.assertIsNone(tracker.before_info(stamp - .2))
            rows = collector.drain()
            baseline = next(row for row in rows if row[0] == "weight_baseline")
            self.assertEqual(baseline[3][0][0], -400000)
            self.assertEqual(baseline[3][2], stamp - .2)
        finally:
            collector.close()

    def test_usb_disconnect_clears_stale_frames_and_recovers(self):
        dropped = threading.Event()
        reconnected = threading.Event()
        opens = []

        class FakeCapture:
            def __init__(self, source, api):
                self.number = len(opens)
                opens.append(self)

            def isOpened(self):
                return self.number == 0 or reconnected.is_set()

            def set(self, *_):
                return True

            def get(self, *_):
                return 30.0

            def read(self):
                time.sleep(.01)
                if self.number == 0 and dropped.is_set():
                    return False, None
                return True, np.zeros((2, 2, 3), dtype=np.uint8)

            def release(self):
                pass

        def until(predicate, timeout=2.5):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if predicate():
                    return True
                time.sleep(.01)
            return False

        with patch("fusion_hardware.cv2.VideoCapture", FakeCapture):
            camera = CameraWorker("gate", "/dev/video2", 640, 480, 30,
                                  ring_frames=5)
            try:
                self.assertTrue(until(lambda: camera.snapshot()[0] is not None))
                dropped.set()
                self.assertTrue(until(lambda: camera.snapshot()[2] is not None))
                packet, _, error = camera.snapshot()
                self.assertIsNone(packet)
                self.assertIn("reconnecting", error)
                self.assertEqual(camera.window(0, time.monotonic()), [])
                reconnected.set()
                self.assertTrue(until(lambda: camera.snapshot()[0] is not None and
                                      camera.snapshot()[2] is None))
                self.assertGreaterEqual(len(opens), 2)
            finally:
                camera.close()


if __name__ == "__main__":
    unittest.main()
