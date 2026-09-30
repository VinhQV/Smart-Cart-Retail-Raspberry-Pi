import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from fusion_hardware import BurstCollector, CameraWorker, FramePacket


class CameraRecoveryTest(unittest.TestCase):
    def test_clear_freezes_only_frames_before_confirmed_clear(self):
        stamp = time.monotonic()
        packets = [FramePacket(index, stamp + offset,
                               np.zeros((2, 2, 3), dtype=np.uint8))
                   for index, offset in enumerate((-.9, -.7, -.4, -.1, .05))]

        class FakeToF:
            def __init__(self):
                self.readings = [("clear", stamp, 8190, stamp - .1)]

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
            self.assertEqual(exits[0][3][1], stamp - .1)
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
