"""Regressions for brief package visibility and misleading sharp empty frames."""
from runtime_paths import PI_DIR
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import patch
import sys
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from fusion_hardware import FramePacket
from frame_quality import foreground_quality, corner_fragment, EVIDENCE_GAP
from live_frames import LiveFramePicker
from passage_buffer import PassageBuffer
from weight_phase import CaptureWindow


def scene():
    base = np.full((120,160,3),100,np.uint8)
    product = base.copy()
    product[25:85,45:105] = np.random.default_rng(9).integers(20,235,(60,60,3),dtype=np.uint8)
    return base,product


class VisualEvidenceTest(unittest.TestCase):
    def test_live_does_not_replace_clear_package_with_severely_blurred_new_view(self):
        import cv2
        base, product = scene()
        frames = [FramePacket(1, 9.7, base), FramePacket(2, 10.1, product),
                  FramePacket(3, 10.7, cv2.GaussianBlur(product, (15, 15), 3.))]
        camera = SimpleNamespace(window=lambda start, end: [p for p in frames if start <= p.stamp <= end])
        picker = LiveFramePicker(); picker.reset(10.)
        self.assertIs(picker.choose('cart', camera, frames[-1]), frames[1])

    def test_live_prefers_fresh_visible_product_over_old_sharper_product(self):
        import cv2
        base, product = scene()
        frames = [FramePacket(1, 9.7, base), FramePacket(2, 10.1, product),
                  FramePacket(3, 10.7, cv2.GaussianBlur(product, (3, 3), .5))]
        camera = SimpleNamespace(window=lambda start, end: [p for p in frames if start <= p.stamp <= end])
        picker = LiveFramePicker(); picker.reset(10.)
        self.assertIs(picker.choose('cart', camera, frames[-1]), frames[-1])

    def test_live_quality_work_is_bounded_to_six_frames_per_pick(self):
        base, product = scene()
        before = FramePacket(0, 9.7, base)
        frames = [FramePacket(i, 10.+i/30., product.copy()) for i in range(25)]
        camera = SimpleNamespace(window=lambda start, end: [p for p in frames if start <= p.stamp <= end])
        picker = LiveFramePicker(); picker.reset(10., {'cart': before})
        with patch('live_frames.quality_from_gray', wraps=__import__('live_frames').quality_from_gray) as quality:
            picker.choose('cart', camera, frames[-1])
        self.assertLessEqual(quality.call_count, 6)

    def test_tiny_sharp_noise_does_not_outrank_visible_package(self):
        base,product = scene()
        noise = base.copy()
        noise[::30,::30] = 250
        self.assertFalse(foreground_quality(noise,base)[0])
        self.assertGreater(foreground_quality(product,base),foreground_quality(noise,base))

    def test_small_two_edge_fragment_is_rejected_but_large_or_single_edge_item_is_kept(self):
        self.assertTrue(corner_fragment((474,356,164,122),(480,640,3)))
        self.assertFalse(corner_fragment((128,1,393,292),(480,640,3)))
        self.assertFalse(corner_fragment((0,129,222,347),(480,640,3)))
        self.assertFalse(corner_fragment((300,100,60,60),(480,640,3)))

    def test_live_invoke_uses_visible_earlier_frame_instead_of_empty_latest(self):
        base,product = scene()
        frames = [FramePacket(1,9.7,base),FramePacket(2,10.15,product),FramePacket(3,10.5,base.copy())]
        camera = SimpleNamespace(window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        picker = LiveFramePicker(); picker.reset(10.)
        chosen = picker.choose('gate',camera,frames[-1])
        self.assertIs(chosen,frames[1])
        self.assertIs(chosen.frame,product)  # Inference gets the original 640x480-equivalent pixels.
        self.assertGreaterEqual(chosen.stamp,10.)

    def test_live_picker_does_not_reuse_adjacent_exposures_or_previous_passage(self):
        base,product = scene()
        frames = [FramePacket(1,9.7,base),FramePacket(2,10.15,product),FramePacket(3,10.18,product.copy())]
        camera = SimpleNamespace(window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        picker = LiveFramePicker(); picker.reset(10.)
        self.assertIsNone(picker.choose('cart',camera,frames[-1],10.15))
        picker.reset(11.)
        self.assertFalse(picker.references)
        self.assertFalse(picker.cache)

    def test_live_picker_never_uses_a_frame_older_than_800ms(self):
        base,product = scene()
        frames = [FramePacket(1,9.7,base),FramePacket(2,10.15,product),FramePacket(3,11.1,base.copy())]
        camera = SimpleNamespace(window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        picker = LiveFramePicker(); picker.reset(10.)
        self.assertIs(picker.choose('gate',camera,frames[-1]),frames[-1])

    def test_frozen_enter_reference_survives_ring_eviction_during_inference(self):
        base,product = scene()
        before = FramePacket(1,9.7,base)
        frames = [FramePacket(2,10.3,product),FramePacket(3,10.6,base.copy())]
        camera = SimpleNamespace(window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        picker = LiveFramePicker(); picker.reset(10.,{'gate':before})
        self.assertIs(picker.choose('gate',camera,frames[-1]),frames[0])

    def test_remove_ranks_visible_early_exit_outside_old_three_frame_shortlist(self):
        base,product = scene()
        frames = [FramePacket(1,9.7,base),FramePacket(2,11.05,product)]
        frames += [FramePacket(3+i,11.3+i*.03,base.copy()) for i in range(10)]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        clip = PassageBuffer([camera,camera],selected_mode=True,weight_guided=True)
        self.addCleanup(clip.close)
        with patch('passage_buffer.time.monotonic',return_value=11.7):
            clip.begin(10.,1)
        clip.clear(11.7)
        clip.focus_weight(CaptureWindow('remove',11.,10.88,11.8))
        _,chosen = clip.choose()
        self.assertIs(chosen,frames[1])

    def test_100ms_support_counts_three_exposures_but_33ms_does_not(self):
        base,product = scene()
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:[])
        clip = PassageBuffer([camera,camera],selected_mode=True,max_frames=32)
        self.addCleanup(clip.close)
        with patch('passage_buffer.time.monotonic',return_value=10.):
            clip.begin(10.,1)
        for seq,stamp in enumerate([10.2,10.233,10.3]):
            clip.note('gate',FramePacket(seq,stamp,product),[((45,25,60,60),0,.9)])
        self.assertEqual(clip.support_hits('gate'),2)
        self.assertEqual(EVIDENCE_GAP,.10)

    def test_failure_dump_preserves_early_unselected_image_and_actual_model_scores(self):
        base,product = scene()
        frames = [FramePacket(i,10.+i*.03,product if i == 5 else base.copy()) for i in range(32)]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        clip = PassageBuffer([camera,camera],selected_mode=True,max_frames=32)
        self.addCleanup(clip.close)
        with patch('passage_buffer.time.monotonic',return_value=11.):
            clip.begin(10.,1)
        kept = clip.filter_rows('gate',frames[5],[((45,25,60,60),0,.876543)])
        clip.note('gate',frames[5],kept)
        with tempfile.TemporaryDirectory() as directory:
            clip.save_debug(directory,'test failure')
            path = next(Path(directory).rglob('event.json'))
            report = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(len(report['frames']),64)
            early = next(row for row in report['frames'] if row['source']=='cart' and row['sequence']==5)
            self.assertFalse(early['inferred'])
            self.assertTrue((path.parent/early['file']).is_file())
            detection = next(row for row in report['frames'] if row['source']=='gate' and row['sequence']==5)
            self.assertEqual(detection['raw_detections'][0]['score'],.876543)
            self.assertEqual(detection['kept_detections'][0]['score'],.876543)


if __name__ == '__main__':
    unittest.main()
