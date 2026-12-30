import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from runtime_paths import PI_DIR

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from replay_clips import images, main


class ReplayImagesTest(unittest.TestCase):
    def test_replay_uses_current_final_model_and_reports_inference_latency(self):
        import cv2
        import numpy as np
        calls = []
        class Detector:
            def __init__(self, model, threads, *args, **kwargs):
                calls.append((Path(model).name, threads))
            def detect(self, image):
                return [((1, 2, 3, 4), 0, .91)]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cv2.imwrite(str(root/'frame.jpg'), np.full((120, 160, 3), 100, np.uint8))
            (root/'event.json').write_text(json.dumps({'frames': [{'file': 'frame.jpg', 'source': 'cart'}]}))
            output = root/'report.json'
            with patch.dict(sys.modules, {
                'cart_detector': SimpleNamespace(ProductDetector=Detector),
                'model_labels': SimpleNamespace(load_model_labels=lambda path: ['BIMBIMPOCA', 'tay'])
            }), patch.object(sys, 'argv', ['replay_clips.py', str(root), '--threads', '1', '--output', str(output)]):
                main()
            report = json.loads(output.read_text(encoding='utf-8'))
        self.assertEqual(calls, [('gate_v3_final_320.tflite', 1)])
        self.assertEqual(report['frames'][0]['detections'][0]['label'], 'BIMBIMPOCA')
        self.assertGreaterEqual(report['latency']['p50_ms'], 0.)
        self.assertEqual(len(report['frames']), 1)

    def test_only_recorded_existing_local_frames_are_read_and_limit_is_respected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            event = root/'passage_1'
            event.mkdir()
            (root/'escape.jpg').write_bytes(b'image')
            (event/'frame.jpg').write_bytes(b'image')
            (event/'other.jpg').write_bytes(b'image')
            (event/'event.json').write_text(json.dumps(dict(frames=[
                dict(file='../escape.jpg'),dict(file='missing.jpg'),
                dict(file='frame.jpg',source='cart'),dict(file='other.jpg',source='gate')])))
            rows = list(images(root,1))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0][1]['source'],'cart')
            self.assertEqual(rows[0][2],(event/'frame.jpg').resolve())


if __name__ == '__main__':
    unittest.main()
