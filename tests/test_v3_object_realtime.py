from runtime_paths import PI_DIR
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from fusion_hardware import FramePacket
from fusion_weight import WeightTracker
from local_result import LocalResult


class ObjectRealtimeTest(unittest.TestCase):
    def early_clear_result(self):
        tracker = WeightTracker(-200)
        for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
            tracker.append(-400000,stamp)
        result = LocalResult({'BIMBIMPOCA':None},class_names=['BIMBIMPOCA','tay'],
                             product_only=True,confirm_while_trigger=True,
                             verify_product_weight=False,weight_guided=True)
        result.enter(10.,tracker)
        result.clear(10.5)
        return result,tracker

    def test_late_exit_resumes_original_before_when_no_new_baseline_exists(self):
        result,tracker = self.early_clear_result()
        for stamp in (10.6,10.7,10.8):
            tracker.append(-400000,stamp)
        for stamp in (10.9,11.,11.1,11.2):
            tracker.append(-392180,stamp)
        self.assertIsNone(tracker.before_info(11.3,10.5))
        self.assertIn('RESUME',result.enter(11.3,tracker))
        self.assertEqual(result.number,1)
        self.assertEqual(result.event.before_raw,-400000)
        self.assertEqual(result.event.started,10.)
        self.assertIsNone(result.event.clear_at)
        for stamp in (11.3,11.4):
            tracker.append(-392180,stamp)
        frame = np.zeros((480,640,3),np.uint8)
        result.observe('cart',FramePacket(1,11.,frame),[((100,100,100,100),0,.9)],11.41)
        result.observe('gate',FramePacket(2,11.15,frame),[('BIMBIMPOCA',.9,(100,100,200,200))],11.41)
        self.assertIn('LẤY RA',result.tick(tracker,11.41,False))

    def test_fresh_separating_baseline_or_adc_fault_does_not_merge_turns(self):
        for reset in (False,True):
            result,tracker = self.early_clear_result()
            for stamp in (10.6,10.7,10.8,10.9,11.,11.1,11.2,11.3):
                tracker.append(-392180,stamp)
            if reset:
                tracker.mark_discontinuity(11.1)
            result.enter(11.5,tracker)
            self.assertEqual(result.number,2)
            if not reset:
                self.assertEqual(result.event.before_raw,-392180)

    def prepare(self,delta=39.1,rows=None):
        tracker = WeightTracker(-200)
        for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
            tracker.append(-400000,stamp)
        result = LocalResult({'BIMBIMPOCA':None,'sua Vina':None},product_only=True,
                             confirm_while_trigger=True,verify_product_weight=False)
        result.enter(10.,tracker)
        for stamp in (10.1,10.2,10.3,10.4,10.5):
            tracker.append(round(-400000+tracker.factor*delta),stamp)
        frame = np.zeros((480,640,3),np.uint8)
        result.observe('cart',FramePacket(1,10.15,frame),
                       [((100,100,100,100),0,.9)] if rows is None else rows,10.3)
        result.observe('gate',FramePacket(2,10.25,frame),
                       [('BIMBIMPOCA',.85,(100,100,200,200))],10.4)
        return result,tracker,frame

    def test_object_without_hand_confirms_add_and_remove_before_clear(self):
        for delta,action in ((39.1,'BỎ VÀO'),(-39.1,'LẤY RA')):
            with self.subTest(delta=delta):
                result,tracker,_ = self.prepare(delta)
                self.assertTrue(result.identity_ready())
                self.assertIsNone(result.event.clear_at)
                text = result.tick(tracker,10.51,False)
                self.assertIn(action+': BIMBIMPOCA',text)
                self.assertIn(f'{delta:+.1f} g',text)
                self.assertTrue(result.await_clear)
                self.assertEqual(sum(result.confirmed_actions.values()),1)

    def test_distant_hand_does_not_reject_product(self):
        result,tracker,_ = self.prepare(rows=[((100,100,100,100),0,.9),
                                               ((550,400,20,20),10,.9)])
        self.assertIn('BỎ VÀO',result.tick(tracker,10.51,False))

    def test_weight_sign_does_not_require_catalog_weight_match(self):
        result,tracker,_ = self.prepare(100.)
        self.assertIn('+100.0 g',result.tick(tracker,10.51,False))

    def test_unstable_change_or_single_spike_cannot_commit(self):
        result,tracker,_ = self.prepare()
        for stamp,delta in ((10.6,10),(10.7,39),(10.8,-10),(10.9,39)):
            tracker.append(round(-400000+tracker.factor*delta),stamp)
        self.assertIsNone(result.tick(tracker,10.91,False))
        self.assertIn('cân ổn định',result.status)
        self.assertEqual(sum(result.confirmed_actions.values()),0)

    def test_unchanged_load_does_not_finish_while_tof_active(self):
        result,tracker,_ = self.prepare(0.)
        self.assertIsNone(result.tick(tracker,10.51,False,recovery_complete=True))
        self.assertIsNotNone(result.event)
        self.assertEqual(sum(result.confirmed_actions.values()),0)

    def test_duplicate_enter_cannot_double_commit_until_clear_rearms(self):
        result,tracker,frame = self.prepare()
        self.assertIn('BỎ VÀO',result.tick(tracker,10.51,False))
        result.enter(10.6,tracker)
        self.assertEqual(result.number,1)
        self.assertIsNone(result.event)
        self.assertIsNone(result.tick(tracker,10.61,False))
        result.clear(10.7)
        for stamp in (10.6,10.7,10.8,10.9,11.,11.1,11.2):
            tracker.append(-407820,stamp)
        result.enter(11.4,tracker)
        self.assertEqual(result.number,2)
        self.assertEqual(result.event.before_raw,-407820)
        for stamp in (11.5,11.6,11.7,11.8,11.9):
            tracker.append(-400000,stamp)
        result.observe('cart',FramePacket(3,11.6,frame),[((100,100,100,100),0,.9)],11.8)
        result.observe('gate',FramePacket(4,11.7,frame),[('BIMBIMPOCA',.9,(100,100,200,200))],11.8)
        self.assertIn('LẤY RA',result.tick(tracker,11.91,False))
        self.assertEqual(result.confirmed_actions,{'add':1,'remove':1})

    def test_conflicting_product_labels_still_do_not_commit(self):
        result,tracker,frame = self.prepare()
        result.observe('gate',FramePacket(3,10.35,frame),[('sua Vina',.95,(100,100,200,200))],10.4)
        self.assertIsNone(result.tick(tracker,10.51,False))
        self.assertIn('khác sản phẩm',result.status)

    def test_adc_reset_invalidates_before_and_after_even_with_product_only(self):
        result,tracker,_ = self.prepare()
        tracker.mark_discontinuity(10.4)
        self.assertIsNone(result.tick(tracker,10.51,False))
        self.assertIn('reset ADC',result.status)

    def test_no_hand_is_allowed_on_post_clear_product_evidence(self):
        result,tracker,frame = self.prepare()
        result.event.support['BIMBIMPOCA'].clear()
        result.clear(10.3)
        result.observe('cart',FramePacket(3,10.4,frame),[((100,100,100,100),0,.9)],10.5)
        result.observe('gate',FramePacket(4,10.5,frame),[('BIMBIMPOCA',.9,(100,100,200,200))],10.6)
        self.assertTrue(result.identity_ready())


if __name__ == '__main__':
    unittest.main()
