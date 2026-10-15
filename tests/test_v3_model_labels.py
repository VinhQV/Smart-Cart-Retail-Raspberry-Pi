"""Model metadata, subset weights and reordered hand/product IDs for V3."""
from runtime_paths import PI_DIR
from pathlib import Path
import json
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(PI_DIR.parent / "v3"))
from model_labels import load_model_labels
from local_result import LocalResult, load_weights
from passage_buffer import PassageBuffer
from single_model import V3Runtime
from fusion_hardware import FramePacket
from fusion_weight import WeightTracker
from product_labels import CLASS_NAMES_11


NAMES = ["BIMBIMPOCA", "CAFEG7", "giay uot", "sua Vina", "sua dac", "tay"]
MODEL = PI_DIR / "models/gate_v3_5products_320.tflite"


class ModelLabelsTest(unittest.TestCase):
    def metadata(self, names, **kwargs):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "model.tflite"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("metadata.json", json.dumps(dict(task="detect", names=names, **kwargs)))
        return path

    def test_uploaded_model_preserves_six_class_order_and_old_model_still_supported(self):
        self.assertEqual(load_model_labels(MODEL), NAMES)
        self.assertEqual(load_model_labels(self.metadata(CLASS_NAMES_11)), list(CLASS_NAMES_11))

    def test_two_class_and_reordered_hand_are_supported(self):
        self.assertEqual(load_model_labels(self.metadata({"0": "tay", "1": "BIMBIMPOCA"})),
                         ["tay", "BIMBIMPOCA"])

    def test_bad_names_and_unsupported_model_are_rejected(self):
        for names in (["BIMBIMPOCA"], ["tay", "tay"], ["poca", "tay"],
                      {"0": "tay", "2": "BIMBIMPOCA"}, None):
            with self.subTest(names=names), self.assertRaises(ValueError):
                load_model_labels(self.metadata(names))
        with self.assertRaisesRegex(ValueError, "raw output"):
            load_model_labels(self.metadata(NAMES, end2end=True))

    def test_six_class_online_preserves_model_ids_for_final_bridge(self):
        self.assertEqual(load_model_labels(MODEL,online=True),NAMES)

    def test_weights_are_selected_by_label_not_position(self):
        weights = load_weights(PI_DIR.parent / "v3/product_weights.json", NAMES)
        self.assertEqual(list(weights), NAMES[:-1])
        self.assertEqual(weights["giay uot"], 97.7)
        with self.assertRaisesRegex(ValueError, "all model product"):
            load_weights(PI_DIR.parent / "v3/product_weights.json", ["unmapped", "tay"])

    def test_hand_id_five_does_not_become_product_hint(self):
        buffer = PassageBuffer([None, None], class_names=NAMES)
        buffer.token, buffer.started = 1, 10.
        packet = FramePacket(1, 10.2, np.zeros((20, 20, 3), np.uint8))
        buffer.note("cart", packet, [((1, 1, 5, 5), 5, .99)])
        self.assertEqual(buffer.hints, {})
        buffer.note("cart", packet, [((1, 1, 5, 5), 2, .85)])
        self.assertEqual(buffer.hints["cart"], (.85, 10.2))

    def test_id_two_is_wet_tissue_and_scale_confirmation_uses_its_weight(self):
        tracker = WeightTracker(-200)
        for stamp in (8.8, 9., 9.2, 9.4, 9.6, 9.8):
            tracker.append(-400000, stamp)
        result = LocalResult(load_weights(PI_DIR.parent / "v3/product_weights.json", NAMES),
                             class_names=NAMES)
        result.enter(10., tracker)
        frame = np.zeros((480, 640, 3), np.uint8)
        result.observe("cart", FramePacket(1, 10.3, frame),
                       [((100, 100, 100, 100), 2, .9), ((90, 90, 50, 50), 5, .9)], 10.9)
        result.observe("gate", FramePacket(2, 10.5, frame),
                       [("giay uot", .9, (100, 100, 200, 200))], 10.9)
        self.assertEqual(set(result.event.labels), {"giay uot"})
        result.clear(10.8)
        for stamp in (11., 11.1, 11.2, 11.3, 11.4):
            tracker.append(-419540, stamp)
        message = result.tick(tracker, 11.41, True)
        self.assertIn("BỎ VÀO: giay uot", message)
        self.assertIn("+97.7 g", message)

    def test_runtime_passes_model_labels_to_shared_detector(self):
        from types import SimpleNamespace
        detector = SimpleNamespace(input_size=320, input_info={"dtype": np.float32},
                                   detect=lambda image: [])
        runtime = V3Runtime()
        self.addCleanup(runtime.close)
        with patch("cart_detector.ProductDetector", return_value=detector) as factory:
            cart, gate = runtime.start(SimpleNamespace(cart_model=MODEL, threads=3))
        self.assertEqual(factory.call_args.kwargs["class_names"], NAMES)
        self.assertEqual(runtime.owner.names, NAMES)
        self.assertEqual(gate.size, 320)
        self.assertIs(cart.owner, gate.owner)

    def test_preview_uses_uploaded_class_order(self):
        import offline
        frame = np.zeros((480, 640, 3), np.uint8)
        packet = FramePacket(1, 10., frame)
        with patch.object(offline, "put_fitted") as text:
            offline.render("cart", (packet, 30., None),
                           (packet, [((100, 100, 100, 100), 2, .9)]),
                           "TRIGGER", 10.1, .5, class_names=NAMES)
        self.assertIn("giay uot 0.90", [call.args[1] for call in text.call_args_list])


if __name__ == "__main__":
    unittest.main()
