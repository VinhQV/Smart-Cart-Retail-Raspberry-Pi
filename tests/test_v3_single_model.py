"""V3 scheduling tests without a camera, GPIO, backend or LiteRT dependency."""
from runtime_paths import PI_DIR
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import sys
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, str(PI_DIR.parent / "v3"))
from single_model import CartAdapter, GateAdapter, SingleModelOwner
from fusion_hardware import FramePacket


class Detector:
    def __init__(self):
        self.input_size = 416
        self.input_info = {"dtype": np.float32}
        self.calls = []

    def detect(self, image):
        self.calls.append((int(image[0, 0, 0]), threading.get_ident()))
        time.sleep(.005)
        if int(image[0, 0, 0]) == 255:
            raise ValueError("bad inference")
        return [([2, 3, 10, 20], 0, .9), ([0, 0, 1, 1], 1, .45)]


class Camera:
    def __init__(self, value, stale=False):
        self.frame = np.full((4, 4, 3), value, np.uint8)
        self.stale = stale
        self.sequence = 0
        self.closed = False

    def snapshot(self):
        self.sequence += 1
        return FramePacket(self.sequence, time.monotonic() - (10 if self.stale else 0),
                           self.frame), 30., None

    def restarts(self):
        return 0


def tof():
    result = SimpleNamespace(lock=threading.Lock(), gate=SimpleNamespace(present=False), error=None)
    result.snapshot = lambda: ((8191, 8191, 8191), result.error)
    return result


def wait_for(predicate):
    deadline = time.monotonic() + 1.
    while not predicate() and time.monotonic() < deadline:
        time.sleep(.005)
    return predicate()


class OwnerTest(unittest.TestCase):
    def test_realtime_requires_accepted_enter_before_inference(self):
        owner, detector, _ = self.owner(appearance_live=True)
        sensor = tof(); sensor.gate.present = True
        owner.bind(Camera(1), Camera(2), sensor)
        time.sleep(.04)
        self.assertEqual(len(detector.calls), 1)  # Warmup only, no accepted turn.
        owner.begin_live(time.monotonic(), 1)
        self.assertTrue(wait_for(lambda: not owner.results.empty()))

    def test_stop_is_latched_even_while_tof_remains_present(self):
        owner, detector, _ = self.owner()
        sensor = tof(); sensor.gate.present = True
        owner.bind(Camera(1), Camera(2), sensor)
        self.assertTrue(wait_for(lambda: len(detector.calls) >= 2))
        owner.stop_live()
        self.assertTrue(wait_for(lambda: not owner.live_inflight))
        owner.drain()
        count = len(detector.calls)
        time.sleep(.04)
        self.assertEqual(len(detector.calls), count)
        self.assertTrue(owner.live_complete())
        owner.begin_live(time.monotonic(), 2)
        self.assertTrue(wait_for(lambda: not owner.results.empty()))

    def test_inflight_previous_turn_result_is_discarded_after_new_enter(self):
        started, release = threading.Event(), threading.Event()
        detector = Detector()
        original = detector.detect
        def blocked(image):
            if int(image[0, 0, 0]) == 7:
                started.set()
                release.wait(1.)
            return original(image)
        detector.detect = blocked
        owner = SingleModelOwner(lambda: detector, ['product', 'tay'])
        self.addCleanup(owner.close)
        self.addCleanup(release.set)
        owner.begin_live(time.monotonic(), 1)
        owner.bind(Camera(7), Camera(8), tof())
        self.assertTrue(started.wait(1.))
        owner.begin_live(time.monotonic(), 2)
        owner.stop_live()
        release.set()
        self.assertTrue(wait_for(lambda: not owner.live_inflight))
        self.assertEqual(owner.drain(), [])

    def test_completed_queued_previous_turn_results_are_discarded_on_drain(self):
        owner, _, _ = self.owner()
        owner.begin_live(time.monotonic(), 1)
        sensor = tof(); sensor.gate.present = True
        owner.bind(Camera(1), Camera(2), sensor)
        self.assertTrue(wait_for(lambda: not owner.results.empty()))
        owner.begin_live(time.monotonic(), 2)
        owner.stop_live()
        self.assertTrue(wait_for(lambda: not owner.live_inflight))
        self.assertFalse(any(row.token != 2 for row in owner.drain()))

    def test_stop_latest_tail_after_clear_does_not_start_extra_empty_invokes(self):
        owner,detector,_ = self.owner(tail_seconds=.5)
        sensor = tof(); sensor.gate.present = True
        owner.bind(Camera(1),Camera(2),sensor)
        self.assertTrue(wait_for(lambda:len(detector.calls) >= 2))
        with sensor.lock:
            sensor.gate.present = False
        owner.stop_live()
        self.assertTrue(wait_for(lambda:not owner.live_inflight))
        owner.drain()
        count = len(detector.calls)
        time.sleep(.03)
        self.assertEqual(len(detector.calls),count)
        self.assertTrue(owner.live_complete())

    def test_live_completion_waits_for_inflight_invoke_and_undrained_result(self):
        started,release = threading.Event(),threading.Event()
        detector = Detector()
        original_detect = detector.detect
        def detect(image):
            if int(image[0,0,0]) != 0:
                started.set()
                release.wait(1.)
            return original_detect(image)
        detector.detect = detect
        owner = SingleModelOwner(lambda:detector,['product','tay'],tail_seconds=.01)
        self.addCleanup(owner.close)
        self.addCleanup(release.set)
        sensor = tof(); sensor.gate.present = True
        owner.bind(Camera(1),Camera(2),sensor)
        self.assertTrue(started.wait(1.))
        with sensor.lock:
            sensor.gate.present = False
        time.sleep(.03)
        self.assertFalse(owner.live_complete())
        release.set()
        self.assertTrue(wait_for(lambda:not owner.live_inflight))
        self.assertFalse(owner.live_complete())
        owner.drain()
        self.assertTrue(owner.live_complete())

    def test_selected_policy_never_infers_unselected_live_frames_even_when_tof_present(self):
        owner,detector,_ = self.owner(selected_only=True,warmup_calls=3)
        sensor = tof(); sensor.gate.present = True
        owner.bind(Camera(1),Camera(2),sensor)
        time.sleep(.03)
        self.assertEqual(len(detector.calls),3)
        packet = FramePacket(1,time.monotonic(),np.full((4,4,3),7,np.uint8))
        owner.submit_buffer(packet).result(timeout=1)
        self.assertEqual([value for value,_ in detector.calls],[0,0,0,7])
        time.sleep(.03)
        self.assertEqual(len(detector.calls),4)

    def owner(self, **kwargs):
        detector = Detector()
        constructed = []

        def factory():
            constructed.append(threading.get_ident())
            return detector

        owner = SingleModelOwner(factory, ["product", "tay"], log_interval=100, **kwargs)
        self.addCleanup(owner.close)
        return owner, detector, constructed

    def test_one_owner_handles_both_adapters_and_parallel_requests(self):
        owner, detector, constructed = self.owner()
        cart, gate = CartAdapter(owner), GateAdapter(owner)
        first = np.full((4, 4, 3), 1, np.uint8)
        second = np.full((4, 4, 3), 2, np.uint8)
        with ThreadPoolExecutor(2) as pool:
            a = pool.submit(cart.detect, first)
            b = pool.submit(gate.detect, second, 416, .4)
            self.assertEqual(len(a.result(timeout=1)), 1)
            rows = b.result(timeout=1)
        self.assertEqual(rows[0][0], "product")
        np.testing.assert_array_equal(rows[0][2], (2, 3, 12, 23))
        self.assertEqual(len(constructed), 1)
        self.assertEqual({thread for _, thread in detector.calls}, set(constructed))
        self.assertEqual(len(detector.calls), 3)  # Warmup + two images.
        gate.detect(first, 416, .4)
        self.assertEqual(len(detector.calls), 3)  # Exact same image is reused.

    def test_no_idle_ai_and_trigger_alternates_latest_cameras(self):
        owner, detector, _ = self.owner(tail_seconds=.03)
        sensor = tof()
        owner.bind(Camera(1), Camera(2), sensor)
        time.sleep(.03)
        self.assertEqual(len(detector.calls), 1)
        with sensor.lock:
            sensor.gate.present = True
        self.assertTrue(wait_for(lambda: {1, 2} <= {value for value, _ in detector.calls}))
        self.assertTrue(wait_for(lambda: owner.results.qsize() >= 2))
        rows = owner.drain()
        self.assertTrue({"cart", "gate"} <= {row.source for row in rows})
        with sensor.lock:
            sensor.gate.present = False
        time.sleep(.08)
        count = len(detector.calls)
        time.sleep(.03)
        self.assertEqual(len(detector.calls), count)

    def test_stale_camera_and_tof_error_are_not_live_inferred(self):
        owner, detector, _ = self.owner()
        sensor = tof()
        sensor.gate.present = True
        owner.bind(Camera(1, stale=True), Camera(2, stale=True), sensor)
        time.sleep(.03)
        self.assertEqual(len(detector.calls), 1)
        sensor.error = "sensor lost"
        owner.bind(Camera(1), Camera(2), sensor)
        time.sleep(.03)
        self.assertEqual(len(detector.calls), 1)

    def test_frozen_transaction_image_is_not_replaced_with_live_frame(self):
        owner, detector, _ = self.owner()
        sensor = tof()
        sensor.gate.present = True
        owner.bind(Camera(1), Camera(2), sensor)
        frozen = np.full((4, 4, 3), 7, np.uint8)
        owner.detect(frozen)
        self.assertIn(7, [value for value, _ in detector.calls])

    def test_failed_inference_releases_caller_and_reports_fatal_error(self):
        owner, _, _ = self.owner()
        with self.assertRaisesRegex(RuntimeError, "bad inference"):
            owner.detect(np.full((4, 4, 3), 255, np.uint8))
        with self.assertRaisesRegex(RuntimeError, "bad inference"):
            owner.drain()

    def test_shutdown_is_idempotent_and_prevents_new_requests(self):
        owner, _, _ = self.owner()
        owner.close()
        owner.close()
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            owner.detect(np.zeros((4, 4, 3), np.uint8))

    def test_startup_failure_propagates(self):
        def bad_factory():
            raise ValueError("invalid model")
        with self.assertRaisesRegex(ValueError, "invalid model"):
            SingleModelOwner(bad_factory, ["product", "tay"])


if __name__ == "__main__":
    unittest.main()
