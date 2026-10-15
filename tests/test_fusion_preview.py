from runtime_paths import PI_DIR
import unittest

import numpy as np

from fusion_hardware import FramePacket
from fusion_preview import PreviewState


class PreviewTest(unittest.TestCase):
    def test_boxes_use_exact_event_frames_without_new_inference(self):
        preview = PreviewState({}, .85, .85)
        packet = FramePacket(1, 10.0, np.zeros((480, 640, 3), np.uint8))
        preview.begin_event()
        preview.event_id = "event123"
        preview.cart_sample(packet, [((100, 100, 100, 100), 4, .95)])
        frame = preview.render("cart", packet, 15.2, "observing", 11.0)
        self.assertEqual(frame.shape, (480, 1120, 3))
        self.assertEqual(tuple(frame[75, 715]), (0, 220, 0))
        self.assertEqual(preview.samples["cart"][1], packet.stamp)

    def test_gate_keeps_best_frame_and_only_accepted_result(self):
        catalog = {"123": {"name": "Sữa TH"}}
        preview = PreviewState(catalog, .85, .85)
        packet = FramePacket(1, 10.0, np.zeros((480, 640, 3), np.uint8))
        preview.gate_sample(packet, [("sua TH", .92, np.array([20, 30, 100, 120]))])
        weaker = FramePacket(2, 10.2, packet.frame)
        preview.gate_sample(weaker, [("sua TH", .65, np.array([20, 30, 100, 120]))])
        self.assertEqual(preview.samples["gate"][1], 10.0)
        preview.confirmed("add", "123", {"decision": "rejected"})
        self.assertIsNone(preview.last_action)
        preview.confirmed("remove", "123", {"decision": "accepted"})
        self.assertEqual((preview.last_action, preview.last_name), ("REMOVE", "Sữa TH"))
        preview.event_status = "already in cart x1"
        preview.begin_event()
        self.assertEqual(preview.event_status, "")
        self.assertEqual(preview.last_action, "REMOVE")


if __name__ == "__main__":
    unittest.main()
