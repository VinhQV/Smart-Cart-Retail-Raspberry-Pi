"""One strong image may confirm, but stable physical weight is mandatory."""
from runtime_paths import PI_DIR
import sys
import unittest
import numpy as np

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from local_result import LocalResult
from fusion_weight import WeightTracker
from fusion_hardware import FramePacket
from run import arguments


class SingleImageResultTest(unittest.TestCase):
    def prepare(self,delta=38.,score=.9,source='cart',frames=1):
        tracker = WeightTracker(-200)
        for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
            tracker.append(-400000,stamp)
        names = ['BIMBIMPOCA','sua Vina','tay']
        result = LocalResult({name:None for name in names if name!='tay'},class_names=names,
                             product_only=True,confirm_while_trigger=True,verify_product_weight=False,
                             weight_guided=True,min_identity_frames=frames,require_both_views=frames==2)
        result.enter(10.,tracker)
        for stamp in (10.1,10.2,10.3,10.4,10.5):
            tracker.append(round(-400000+tracker.factor*delta),stamp)
        packet = FramePacket(1,10.15,np.zeros((480,640,3),np.uint8))
        rows = [((100,100,100,100),0,score)] if source=='cart' else [('BIMBIMPOCA',score,(100,100,200,200))]
        result.observe(source,packet,rows,10.3)
        return result,tracker,packet

    def test_one_image_from_either_view_can_confirm_both_actions_before_clear(self):
        for source in ('cart','gate'):
            for delta,action in ((38.,'BỎ VÀO'),(-38.,'LẤY RA')):
                with self.subTest(source=source,delta=delta):
                    result,tracker,_ = self.prepare(delta,source=source)
                    self.assertTrue(result.identity_ready())
                    text = result.tick(tracker,10.51,False)
                    self.assertIn(action+': BIMBIMPOCA',text)
                    self.assertIn('bằng chứng 1 ảnh',text)
                    self.assertTrue(result.await_clear)
                    self.assertEqual(sum(result.confirmed_actions.values()),1)

    def test_weak_image_cannot_confirm_just_because_weight_changes(self):
        result,tracker,_ = self.prepare(score=.79)
        self.assertFalse(result.identity_ready())
        self.assertIsNone(result.tick(tracker,10.51,False))
        self.assertEqual(sum(result.confirmed_actions.values()),0)

    def test_no_weight_change_unstable_weight_and_reset_do_not_commit(self):
        for fault in ('unchanged','unstable','reset'):
            with self.subTest(fault=fault):
                result,tracker,_ = self.prepare(delta=0 if fault=='unchanged' else 38)
                now = 10.51
                if fault=='unstable':
                    for stamp,delta in ((10.6,15),(10.7,40),(10.8,-25),(10.9,39)):
                        tracker.append(round(-400000+tracker.factor*delta),stamp)
                    now = 10.91
                if fault=='reset':
                    tracker.mark_discontinuity(10.3)
                self.assertIsNone(result.tick(tracker,now,False))
                self.assertEqual(sum(result.confirmed_actions.values()),0)

    def test_conflicting_strong_label_seen_before_commit_still_blocks(self):
        result,tracker,packet = self.prepare()
        result.observe('gate',FramePacket(2,10.25,packet.frame),[('sua Vina',.95,(100,100,200,200))],10.3)
        self.assertFalse(result.identity_ready())
        self.assertIsNone(result.tick(tracker,10.51,False))
        self.assertIn('khác sản phẩm',result.status)

    def test_one_image_cannot_duplicate_commit_until_tof_clear(self):
        result,tracker,packet = self.prepare()
        self.assertIn('BỎ VÀO',result.tick(tracker,10.51,False))
        result.enter(10.52,tracker)
        result.observe('cart',packet,[((100,100,100,100),0,.95)],10.53)
        self.assertIsNone(result.tick(tracker,10.54,False))
        self.assertEqual(result.confirmed_actions['add'],1)
        self.assertEqual(result.number,1)

    def test_two_image_option_retains_previous_requirement(self):
        result,tracker,_ = self.prepare(frames=2)
        self.assertFalse(result.identity_ready())
        self.assertIsNone(result.tick(tracker,10.51,False))
        self.assertIn('góc camera còn lại',result.status)

    def test_cli_defaults_single_for_realtime_and_two_for_legacy(self):
        for policy,expected in (('realtime',1),('selected',2),('live',2)):
            _,args = arguments(['--model',str(PI_DIR/'models/gate_v3_5products_320.tflite'),
                                '--ai-policy',policy,'--no-weight'])
            self.assertEqual(args.identity_frames,expected)
        _,args = arguments(['--model',str(PI_DIR/'models/gate_v3_5products_320.tflite'),
                            '--ai-policy','realtime','--identity-frames','2','--no-weight'])
        self.assertEqual(args.identity_frames,2)


if __name__ == '__main__':
    unittest.main()
