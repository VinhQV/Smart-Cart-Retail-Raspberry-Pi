from runtime_paths import PI_DIR
from concurrent.futures import Future
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import sys
import time
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(PI_DIR.parent / "v3"))
from passage_buffer import PassageBuffer
from single_model import SingleModelOwner
from fusion_hardware import FramePacket
from product_labels import CLASS_NAMES_11
import test_v3_local_result as local_tests
LABEL, FRAME = local_tests.LABEL, local_tests.FRAME


class Camera:
    def __init__(self, packets):
        self.packets = packets
        self.restart = 0
    def window(self, start, end):
        return [packet for packet in self.packets if start <= packet.stamp <= end]
    def restarts(self):
        return self.restart


def packets():
    return [FramePacket(index, 10. + index*.1, np.full((20, 20, 3), index, np.uint8))
            for index in range(10)]


class Runtime:
    def __init__(self):
        self.owner = SimpleNamespace(names=CLASS_NAMES_11)
        self.requests = []
    def submit_buffer(self, packet):
        future = Future()
        self.requests.append((packet, future))
        return future


class BufferTest(unittest.TestCase):
    def test_failure_dump_is_bounded_and_preserves_frame_images_and_reason(self):
        result, _ = self.buffer()
        with tempfile.TemporaryDirectory() as directory:
            result.save_debug(directory,"CHƯA XÁC NHẬN: thiếu ảnh")
            result.save_debug(directory,"duplicate")
            folders = list(Path(directory).glob("passage_*"))
            self.assertEqual(len(folders),1)
            report = json.loads((folders[0]/"event.json").read_text(encoding="utf-8"))
            self.assertEqual(report["reason"],"CHƯA XÁC NHẬN: thiếu ảnh")
            self.assertLessEqual(len(report["frames"]),24)
            self.assertEqual({row["source"] for row in report["frames"]},{"cart","gate"})
            self.assertTrue(all((folders[0]/row["file"]).is_file() for row in report["frames"]))

    def test_scheduling_only_poll_does_not_drop_ready_future_result(self):
        result, _ = self.buffer()
        runtime = Runtime()
        result.advance(runtime, 11.3)
        runtime.requests[-1][1].set_result([((1,1,5,5),0,.9)])
        self.assertEqual(result.advance(runtime, 11.4, poll=False), [])
        self.assertIsNotNone(result.pending)
        completed = result.advance(runtime, 11.5, need_more=False)
        self.assertEqual(len(completed), 1)

    def test_motion_prefers_changed_foreground_to_empty_sharp_background(self):
        result, cameras = self.buffer()
        foreground = cameras[0].packets[5]
        foreground.frame[2:18, 2:18] = 200
        candidate = result.choose()
        self.assertEqual(candidate, ("cart", foreground))

    def test_product_hint_can_recover_second_view_before_clear_with_two_call_limit(self):
        result, cameras = self.buffer()
        result.clear_at = None
        result.note("cart", cameras[0].packets[4], [((1,1,5,5),0,.9)])
        runtime = Runtime()
        result.advance(runtime, 10.9, allow_active=True)
        self.assertIsNotNone(result.pending)
        self.assertEqual(result.pending[1], "gate")
        self.assertIsNone(result.recovery_started)

    def buffer(self, **kwargs):
        cameras = [Camera(packets()), Camera(packets())]
        result = PassageBuffer(cameras, **kwargs)
        with patch("passage_buffer.time.monotonic", return_value=10.9):
            result.begin(10., 1)
        result.clear(10.9)
        return result, cameras

    def test_bounded_capture_retains_detection_neighbors_early_and_tail(self):
        cameras = [Camera(packets()), Camera(packets())]
        result = PassageBuffer(cameras, max_frames=16)
        with patch("passage_buffer.time.monotonic", return_value=10.9):
            result.begin(10., 1)
        hint = cameras[0].packets[4]
        result.note("cart", hint, [((1, 1, 2, 2), 0, .77)])
        cameras[0].packets.extend(FramePacket(i, 10.+i*.11, FRAME) for i in range(10, 80))
        result.collect(19.)
        stored = list(result.frames["cart"].values())
        self.assertLessEqual(len(stored), 16)
        self.assertIn(hint.sequence, [packet.sequence for packet in stored])
        self.assertEqual(stored[0].sequence, 0)
        self.assertEqual(stored[-1].sequence, 79)

    def test_hint_selects_different_neighbor_and_alternates_recovery_views(self):
        result, cameras = self.buffer()
        result.note("cart", cameras[0].packets[4], [((1, 1, 2, 2), 0, .77)])
        result.note("gate", cameras[1].packets[4], [])
        runtime = Runtime()
        with patch("passage_buffer.sharpness", return_value=1):
            result.advance(runtime, 11.3)
            self.assertEqual(result.pending[1], "cart")
            self.assertNotEqual(result.pending[2].sequence, 4)
            self.assertGreaterEqual(abs(result.pending[2].stamp-10.4), .12)
            runtime.requests[-1][1].set_result([((1, 1, 2, 2), 0, .9)])
            rows = result.advance(runtime, 11.8)
            self.assertEqual(len(rows), 1)
            self.assertEqual(result.pending[1], "gate")

    def test_restart_discards_clip_and_old_result_cannot_cross_new_passage(self):
        result, cameras = self.buffer()
        runtime = Runtime()
        result.advance(runtime, 11.3)
        old_future = runtime.requests[-1][1]
        old_future.set_running_or_notify_cancel()
        with patch("passage_buffer.time.monotonic", return_value=11.4):
            result.begin(11.4, 2)
        old_future.set_result([((1, 1, 2, 2), 0, .99)])
        self.assertEqual(result.advance(runtime, 11.5), [])
        cameras[0].restart = 1
        result.collect(11.6)
        self.assertIsNone(result.token)

    def test_budget_and_early_success_stop_scheduling_extra_model_calls(self):
        result, _ = self.buffer(max_calls=1, max_seconds=.5)
        runtime = Runtime()
        result.advance(runtime, 11.3, need_more=False)
        self.assertFalse(runtime.requests)
        result.advance(runtime, 11.3)
        runtime.requests[-1][1].set_result([])
        result.advance(runtime, 12.)
        self.assertEqual(len(runtime.requests), 1)

    def test_buffer_recovers_subthreshold_live_detection_with_independent_support(self):
        result, tracker = local_tests.LocalResultTest().prepare()
        first = FramePacket(1, 10.4, FRAME)
        result.observe("cart", first, [((100, 100, 100, 100), 0, .77)], 10.9)
        result.observe("gate", first, [], 10.9)
        result.clear(10.8)
        self.assertFalse(result.event.labels)
        recovered = FramePacket(2, 10.6, FRAME)
        result.observe("cart", recovered, [((100, 100, 100, 100), 0, .91)], 13., buffer_token=1)
        self.assertEqual(result.identity_hits(LABEL), 2)
        # Supply a fresh plateau at the time buffered AI completes.
        for stamp in (12.6, 12.7, 12.8, 12.9, 13.):
            tracker.append(-407820, stamp)
        message = result.tick(tracker, 13.01, True)
        self.assertIn("BỎ VÀO", message)
        self.assertIn("khớp 2 ảnh", message)

    def test_duplicate_buffer_frame_and_wrong_passage_token_do_not_add_support(self):
        result, _ = local_tests.LocalResultTest().prepare()
        frame = FramePacket(1, 10.4, FRAME)
        for token in (1, 1, 1, 2):
            result.observe("cart", frame, [((1, 1, 50, 50), 0, .9)], 13., buffer_token=token)
        self.assertEqual(result.identity_hits(LABEL), 1)

    def test_one_owner_invokes_live_and_buffer_requests_on_same_thread(self):
        import threading
        invoked = []
        class Detector:
            input_size, input_info = 416, {}
            def detect(self, frame):
                invoked.append(threading.get_ident())
                return [((1, 1, 2, 2), 0, .9)]
        owner = SingleModelOwner(Detector, CLASS_NAMES_11)
        try:
            frame = FramePacket(1, time.monotonic()-3, FRAME)
            future = owner.submit_buffer(frame)
            self.assertEqual(future.result(timeout=1)[0][2], .9)
            owner.detect(FRAME)
            self.assertEqual(len(invoked), 2)  # Warmup + exact buffered image, cached request.
            self.assertEqual(len(set(invoked)), 1)
        finally:
            owner.close()


if __name__ == "__main__":
    unittest.main()
