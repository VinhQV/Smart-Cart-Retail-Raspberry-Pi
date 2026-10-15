"""Retain in-turn ADD evidence and reuse only a physically proven recent load."""
from runtime_paths import PI_DIR
import sys
import unittest
import numpy as np

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from fusion_hardware import FramePacket
from fusion_weight import WeightTracker
from local_result import LocalResult
from run import arguments


class ReliableCandidateTest(unittest.TestCase):
    def setup_result(self,retain=True,reuse=True):
        tracker = WeightTracker(-200)
        for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
            tracker.append(-400000,stamp)
        result = LocalResult({'BIMBIMPOCA':None,'sua Vina':None},class_names=['BIMBIMPOCA','sua Vina','tay'],
                             weight_guided=True,product_only=True,confirm_while_trigger=True,
                             verify_product_weight=False,min_identity_frames=1,require_both_views=False,
                             identity_max_clear_age=1.5,retain_add_candidates=retain,reuse_confirmed_baseline=reuse)
        result.enter(10.,tracker)
        return result,tracker,np.zeros((480,640,3),np.uint8)

    def append(self,tracker,stamps,delta):
        for stamp in stamps:
            tracker.append(round(-400000+tracker.factor*delta),stamp)

    def test_early_add_image_survives_three_second_landing_and_clear(self):
        for clear in (False,True):
            result,tracker,frame = self.setup_result()
            result.observe('cart',FramePacket(1,10.3,frame),[((100,100,100,100),0,.9)],10.4)
            self.append(tracker,[10.1+i*.1 for i in range(28)],0)
            self.append(tracker,[13.,13.1,13.2,13.3,13.4],38)
            if clear:
                result.clear(13.3)
            self.assertIn('BỎ VÀO: BIMBIMPOCA',result.tick(tracker,13.41,clear))

    def test_legacy_add_window_still_drops_image_outside_contact_window(self):
        result,tracker,frame = self.setup_result(retain=False)
        result.observe('cart',FramePacket(1,10.3,frame),[((100,100,100,100),0,.9)],10.4)
        self.append(tracker,[13.,13.1,13.2,13.3,13.4],38)
        self.assertIsNone(result.tick(tracker,13.41,False))
        self.assertFalse(result.identity_ready())

    def test_pre_enter_image_cannot_be_retained_as_new_add_candidate(self):
        result,tracker,frame = self.setup_result()
        result.observe('cart',FramePacket(1,9.8,frame),[((100,100,100,100),0,.9)],10.2,buffer_token=1)
        self.append(tracker,[10.5,10.6,10.7,10.8,10.9],38)
        self.assertIsNone(result.tick(tracker,10.91,False))
        self.assertFalse(result.identity_ready())

    def test_remove_does_not_keep_incoming_label_before_lift(self):
        result,tracker,frame = self.setup_result()
        result.observe('cart',FramePacket(1,10.15,frame),[((100,100,100,100),1,.95)],10.3)
        self.append(tracker,[10.5,10.6,10.7,10.8,10.9],-38)
        self.assertIsNone(result.tick(tracker,10.91,False))
        self.assertFalse(result.event.labels)
        result.observe('gate',FramePacket(2,10.6,frame),[('BIMBIMPOCA',.9,(100,100,200,200))],10.91)
        self.assertIn('LẤY RA: BIMBIMPOCA',result.tick(tracker,10.91,False))

    def commit(self,after_clear=False):
        result,tracker,frame = self.setup_result()
        result.observe('cart',FramePacket(1,10.15,frame),[((100,100,100,100),0,.9)],10.3)
        self.append(tracker,[10.1,10.2,10.3,10.4,10.5],38)
        if after_clear:
            result.clear(10.45)
        self.assertIn('BỎ VÀO',result.tick(tracker,10.51,after_clear))
        if not after_clear:
            result.clear(10.55)
        return result,tracker,frame

    def test_rapid_next_turn_reuses_confirmed_after_with_fresh_proof_and_no_old_label(self):
        for after_clear in (False,True):
            result,tracker,_ = self.commit(after_clear)
            self.append(tracker,[10.6,10.7,10.8,10.9],38)
            self.assertIsNone(tracker.before_info(10.95,result.last_clear_at))
            result.enter(10.95,tracker)
            self.assertEqual(result.event.before_raw,-407600)
            self.assertFalse(result.event.labels)
            self.assertEqual(result.number,2)

    def test_previous_after_not_reused_across_spike_dropout_reset_or_single_sample(self):
        for fault in ('spike','gap','reset','one_sample'):
            with self.subTest(fault=fault):
                result,tracker,_ = self.commit()
                if fault=='gap':
                    self.append(tracker,[10.85,10.95,11.05],38)
                    enter = 11.2
                elif fault=='one_sample':
                    self.append(tracker,[10.6],38)
                    enter = 10.75
                else:
                    if fault=='reset':
                        tracker.mark_discontinuity(10.59)
                    self.append(tracker,[10.6],100 if fault=='spike' else 38)
                    self.append(tracker,[10.7,10.8,10.9],38)
                    enter = 10.95
                self.assertIsNone(tracker.before_info(enter,result.last_clear_at))
                result.enter(enter,tracker)
                self.assertIsNone(result.event.before_raw)

    def test_adc_reset_and_strong_conflict_still_block_retained_add(self):
        for fault in ('reset','conflict'):
            result,tracker,frame = self.setup_result()
            result.observe('cart',FramePacket(1,10.3,frame),[((100,100,100,100),0,.9)],10.4)
            self.append(tracker,[12.,12.1,12.2,12.3,12.4],38)
            if fault=='reset':
                tracker.mark_discontinuity(11.)
            else:
                result.observe('gate',FramePacket(2,12.1,frame),[('sua Vina',.95,(100,100,200,200))],12.41)
            self.assertIsNone(result.tick(tracker,12.41,False))
            self.assertEqual(sum(result.confirmed_actions.values()),0)

    def test_refining_same_image_does_not_count_as_second_image(self):
        result,tracker,frame = self.setup_result()
        packet = FramePacket(1,10.15,frame)
        result.observe('cart',packet,[((100,100,100,100),0,.7)],10.3)
        result.observe('cart',packet,[((100,100,100,100),0,.92)],10.4,buffer_token=1)
        self.assertEqual(result.identity_hits('BIMBIMPOCA'),1)

    def test_roi_retry_budget_can_be_disabled_or_set_explicitly(self):
        for budget in (0,2,4):
            _,args = arguments(['--no-weight','--roi-retries',str(budget)])
            self.assertEqual(args.roi_retries,budget)
            self.assertEqual(args.buffer_ai_seconds,3. if budget==0 else 4.)
        _,args = arguments(['--no-weight','--roi-retries','2','--buffer-ai-seconds','3'])
        self.assertEqual(args.buffer_ai_seconds,3.)


if __name__ == '__main__':
    unittest.main()
