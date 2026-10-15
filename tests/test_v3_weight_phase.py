from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import numpy as np
from runtime_paths import PI_DIR

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from weight_phase import WeightPhase, CaptureWindow
from fusion_weight import WeightTracker
from fusion_hardware import FramePacket
from passage_buffer import PassageBuffer
from local_result import LocalResult


class WeightPhaseTest(unittest.TestCase):
    def test_lift_after_early_clear_has_ordered_window_and_captures_exit_frames(self):
        tracker,phase = self.tracker()
        self.append(tracker,[(10.1,0),(10.2,0),(10.3,0),(10.4,0),(10.5,0),(10.6,0),
                             (10.8,-39.1),(10.9,-39.1),(11.,-39.1),(11.1,-39.1),(11.2,-39.1)])
        phase.observe(tracker,11.21)
        focus = phase.window(tracker,11.21,10.5)
        self.assertEqual(focus.direction,'remove')
        self.assertLessEqual(focus.start,focus.anchor)
        self.assertGreaterEqual(focus.end,11.2)
        base = np.full((120,160,3),100,np.uint8)
        image = base.copy(); image[30:90,50:110] = 190
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.4,base.copy())]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        clip = PassageBuffer([camera,camera],selected_mode=True,weight_guided=True)
        with patch('passage_buffer.time.monotonic',return_value=10.6):
            clip.begin(10.,1)
        clip.clear(10.5)
        frames.append(FramePacket(3,11.1,image))
        clip.focus_weight(focus)
        clip.collect(11.21)
        self.assertIn((3,11.1),clip.frames['cart'])
        self.assertEqual(clip.choose()[1].sequence,3)

    def test_conflicting_labels_inside_weight_window_still_reject(self):
        tracker,phase = self.tracker()
        result = LocalResult({'BIMBIMPOCA':39.1,'pho goi':79.8},weight_guided=True)
        result.enter(10.,tracker)
        self.append(tracker,[(10.+i/10.,-39.1) for i in range(5,12)])
        result.clear(10.9)
        result.capture_window(tracker,11.11)
        frame = np.zeros((480,640,3),np.uint8)
        result.observe('gate',FramePacket(1,10.7,frame),[('BIMBIMPOCA',.9,(0,0,50,50))],11.11,buffer_token=1)
        result.observe('gate',FramePacket(2,10.8,frame),[('pho goi',.9,(0,0,50,50))],11.11,buffer_token=1)
        self.assertIsNone(result.tick(tracker,11.11,True))
        self.assertIn('khác sản phẩm',result.status)

    def test_wrong_weight_with_good_action_timed_identity_cannot_confirm(self):
        tracker,phase = self.tracker()
        result = LocalResult({'BIMBIMPOCA':39.1},weight_guided=True)
        result.enter(10.,tracker)
        self.append(tracker,[(10.+i/10.,-100) for i in range(5,12)])
        result.clear(10.9)
        result.capture_window(tracker,11.11)
        frame = np.zeros((480,640,3),np.uint8)
        result.observe('cart',FramePacket(1,10.7,frame),[((100,100,100,100),0,.9)],11.11,buffer_token=1)
        result.observe('gate',FramePacket(2,10.8,frame),[('BIMBIMPOCA',.9,(100,100,200,200))],11.11,buffer_token=1)
        self.assertIsNone(result.tick(tracker,11.11,True))
        self.assertIn('không khớp',result.status)

    def test_item_landed_then_hand_waited_five_seconds_uses_contact_images_not_clear_images(self):
        tracker,_ = self.tracker()
        result = LocalResult({'BIMBIMPOCA':39.1},weight_guided=True,identity_max_clear_age=1.5)
        result.enter(10.,tracker)
        frame = np.zeros((480,640,3),np.uint8)
        self.append(tracker,[(10.+i/10.,39.1) for i in range(1,53)])
        result.capture_window(tracker,10.51)
        result.observe('cart',FramePacket(1,10.15,frame),[((100,100,100,100),0,.9)],10.6,buffer_token=1)
        result.observe('gate',FramePacket(2,10.25,frame),[('BIMBIMPOCA',.9,(100,100,200,200))],10.6,buffer_token=1)
        result.clear(15.)
        self.assertIn('BỎ VÀO',result.tick(tracker,15.21,True))

    def tracker(self):
        tracker = WeightTracker(-200)
        for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
            tracker.append(-400000,stamp)
        phase = WeightPhase()
        phase.begin(1,10.,-400000,tracker.valid_since)
        return tracker,phase

    def append(self,tracker,rows):
        for stamp,delta in rows:
            tracker.append(round(-400000+tracker.factor*delta),stamp)

    def test_delayed_poll_reconstructs_add_contact_from_history_not_now_or_clear(self):
        tracker,phase = self.tracker()
        self.append(tracker,[(10.1,0),(10.2,0),(10.3,0),(10.4,39.1),
                             (10.5,39.1),(10.6,39.1),(10.7,39.1),(10.8,39.1),(10.9,39.1)])
        phase.observe(tracker,10.91)
        focus = phase.window(tracker,10.91,10.9)
        self.assertEqual(focus.direction,'add')
        self.assertAlmostEqual(focus.anchor,10.4)
        self.assertAlmostEqual(focus.start,10.)
        self.assertAlmostEqual(focus.end,10.6)

    def test_remove_uses_lift_to_clear_even_after_temporary_hand_pressure(self):
        tracker,phase = self.tracker()
        self.append(tracker,[(10.1,60),(10.2,60),(10.3,0),(10.4,0),
                             (10.5,-39.1),(10.6,-39.1),(10.7,-39.1),(10.8,-39.1),
                             (10.9,-39.1),(11.,-39.1),(11.1,-39.1)])
        phase.observe(tracker,11.11)
        focus = phase.window(tracker,11.11,11.)
        self.assertEqual(focus.direction,'remove')
        self.assertAlmostEqual(focus.anchor,10.5)
        self.assertAlmostEqual(focus.start,10.38)
        self.assertAlmostEqual(focus.end,11.1)
        self.assertEqual(phase.settled_after_clear(tracker,10.9,11.11).direction,'remove')

    def test_single_spike_and_two_samples_across_a_gap_do_not_define_direction(self):
        for rows in ([(10.1,39.1),(10.2,0)],[(10.1,39.1),(10.5,39.1)]):
            tracker,phase = self.tracker()
            self.append(tracker,rows)
            phase.observe(tracker,rows[-1][0]+.01)
            self.assertIsNone(phase.window(tracker,rows[-1][0]+.01))

    def test_pre_clear_stability_can_confirm_after_two_fresh_matching_post_clear_samples(self):
        tracker,phase = self.tracker()
        self.append(tracker,[(10.1,39.1),(10.2,39.1),(10.3,39.1),(10.4,39.1),
                             (10.5,39.1),(10.6,39.1),(10.7,39.1)])
        self.assertIsNone(phase.settled_after_clear(tracker,10.55,10.61))
        reading = phase.settled_after_clear(tracker,10.55,10.71)
        self.assertEqual(reading.direction,'add')
        self.assertAlmostEqual(reading.delta_g,39.1)
        self.assertLess(10.71-10.55,.35)

    def test_unstable_after_clear_or_adc_reset_cannot_reuse_pre_clear_plateau(self):
        tracker,phase = self.tracker()
        self.append(tracker,[(10.1,39.1),(10.2,39.1),(10.3,39.1),(10.4,39.1),
                             (10.5,39.1),(10.6,39.1),(10.7,10)])
        self.assertIsNone(phase.settled_after_clear(tracker,10.55,10.71))
        tracker.mark_discontinuity(10.65)
        self.assertIsNone(phase.window(tracker,10.71,10.55))
        self.assertIsNone(phase.settled_after_clear(tracker,10.55,10.71))

    def test_guided_buffer_selects_add_before_contact_and_remove_after_lift(self):
        base = np.full((120,160,3),100,np.uint8)
        item = base.copy(); item[30:90,50:110] = 190
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.15,item),
                  FramePacket(3,10.3,item.copy()),FramePacket(4,10.8,item.copy()),
                  FramePacket(5,11.1,item.copy())]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        for focus,lower,upper in ((CaptureWindow('add',10.5,10.,10.7),10.,10.7),
                                  (CaptureWindow('remove',10.7,10.58,11.2),10.58,11.2)):
            clip = PassageBuffer([camera,camera],selected_mode=True,weight_guided=True)
            with patch('passage_buffer.time.monotonic',return_value=11.2):
                clip.begin(10.,1)
            clip.clear(11.1)
            clip.focus_weight(focus)
            for _ in range(2):
                source,packet = clip.choose()
                self.assertGreaterEqual(packet.stamp,lower)
                self.assertLessEqual(packet.stamp,upper)
                clip.note(source,packet,[])
                clip.selected[source] += 1

    def test_empty_hand_before_lift_does_not_consume_remaining_active_budget(self):
        from concurrent.futures import Future
        base = np.full((120,160,3),100,np.uint8)
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.2,base.copy())]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:frames)
        clip = PassageBuffer([camera,camera],selected_mode=True,weight_guided=True)
        with patch('passage_buffer.time.monotonic',return_value=10.21):
            clip.begin(10.,1)
        clip.calls = 2
        requested = []
        runtime = SimpleNamespace(submit_buffer=lambda packet:requested.append(packet) or Future())
        clip.advance(runtime,10.8,allow_active=True)
        self.assertFalse(requested)
        clip.focus_weight(CaptureWindow('remove',10.7,10.58,10.8))
        frames.append(FramePacket(3,10.75,base.copy()))
        clip.collect(10.8)
        clip.advance(runtime,10.8,allow_active=True)
        self.assertEqual(requested[0].sequence,3)

    def test_empty_clear_turn_stops_after_two_calls_but_late_weight_phase_reopens_budget(self):
        from concurrent.futures import Future
        base = np.full((120,160,3),100,np.uint8)
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.2,base.copy()),
                  FramePacket(3,10.4,base.copy())]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:frames)
        clip = PassageBuffer([camera,camera],selected_mode=True,weight_guided=True)
        with patch('passage_buffer.time.monotonic',return_value=10.6):
            clip.begin(10.,1)
        clip.clear(10.5)
        clip.calls = 2
        requested = []
        runtime = SimpleNamespace(submit_buffer=lambda packet:requested.append(packet) or Future())
        clip.advance(runtime,10.6)
        self.assertFalse(requested)
        self.assertTrue(clip.exhausted(10.6))
        clip.focus_weight(CaptureWindow('add',10.4,10.,10.6))
        self.assertFalse(clip.exhausted(10.7))
        clip.advance(runtime,10.7)
        self.assertEqual(len(requested),1)

    def test_empty_clear_turn_delivers_pending_second_result_before_becoming_exhausted(self):
        from concurrent.futures import Future
        base = np.full((120,160,3),100,np.uint8)
        packet = FramePacket(2,10.2,base.copy())
        frames = [FramePacket(1,9.8,base),packet]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:frames)
        clip = PassageBuffer([camera,camera],selected_mode=True,weight_guided=True)
        with patch('passage_buffer.time.monotonic',return_value=10.6):
            clip.begin(10.,1)
        clip.clear(10.5)
        clip.calls = 2
        future = Future()
        clip.pending = (1,'gate',packet,future)
        clip.submitted_at = 0.
        self.assertFalse(clip.exhausted(10.6))
        future.set_result([])
        runtime = SimpleNamespace(owner=SimpleNamespace(names=['BIMBIMPOCA','tay']))
        completed = clip.advance(runtime,10.7)
        self.assertEqual(completed,[('gate',packet,[],1)])
        self.assertTrue(clip.exhausted(10.7))

    def test_final_remove_does_not_use_early_pressure_image_or_old_labels(self):
        tracker,_ = self.tracker()
        result = LocalResult({'BIMBIMPOCA':39.1,'pho goi':79.8},weight_guided=True)
        result.enter(10.,tracker)
        frame = np.zeros((480,640,3),np.uint8)
        result.observe('gate',FramePacket(1,10.2,frame),[('pho goi',.95,(0,0,50,50))],10.3)
        self.append(tracker,[(10.1,60),(10.2,60),(10.3,0),(10.4,0),
                             (10.5,-39.1),(10.6,-39.1),(10.7,-39.1),(10.8,-39.1),
                             (10.9,-39.1),(11.,-39.1),(11.1,-39.1)])
        result.clear(10.9)
        result.capture_window(tracker,11.11)
        self.assertFalse(result.event.labels)
        result.observe('cart',FramePacket(2,10.7,frame),[((100,100,100,100),0,.9)],11.11,buffer_token=1)
        result.observe('gate',FramePacket(3,10.8,frame),[('BIMBIMPOCA',.9,(100,100,200,200))],11.11,buffer_token=1)
        message = result.tick(tracker,11.11,True)
        self.assertIn('LẤY RA: BIMBIMPOCA',message)
        self.assertIn('-39.1 g',message)


if __name__ == '__main__':
    unittest.main()
