from runtime_paths import PI_DIR
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from fast_tof import FastToFWorker, QualifiedGate
from frame_quality import foreground_quality
from fusion_hardware import RangeGate, FramePacket
from fusion_weight import WeightTracker
from local_result import LocalResult
from passage_buffer import PassageBuffer
from weight_wake import WeightWake


class Sensor:
    def __init__(self, value=8191, ready=False):
        self.value, self.data_ready, self.reads = value,ready,0
    @property
    def range(self):
        if not self.data_ready:
            raise AssertionError('Blocking sensor.range called before data_ready')
        self.reads += 1
        self.data_ready = False
        return self.value


class FastToFTest(unittest.TestCase):
    def worker(self,hits=1):
        worker = FastToFWorker.__new__(FastToFWorker)
        worker.mode,worker.budget_us,worker.max_mm = 'continuous',20000,500
        worker.sensors = [Sensor() for _ in range(3)]
        worker.latest_ranges,worker.fresh_ranges = [8191]*3,set()
        worker.last_ready = [10.]*3
        worker.required_hits = hits
        worker.sensor_hits,worker.first_hits = [0]*3,[None]*3
        worker.rejected_hits,worker.qualified_anchor = [0]*3,None
        worker.gate = QualifiedGate(500,5,worker)
        return worker

    def read(self,worker,stamp,values):
        for index,value in values.items():
            worker.sensors[index].value,worker.sensors[index].data_ready = value,True
        with patch('fast_tof.time.monotonic',return_value=stamp):
            ranges = worker._read_ranges()
        return worker.gate.update(ranges,stamp) if ranges is not None else None

    def test_two_fresh_same_sensor_hits_enter_with_first_hit_anchor(self):
        worker = self.worker(hits=2)
        self.assertIsNone(self.read(worker,10.02,{1:300}))
        self.assertFalse(worker.gate.present)
        self.assertEqual(self.read(worker,10.04,{1:320}),'enter')
        self.assertEqual(worker.gate.last_enter_raw_at,10.02)
        self.assertEqual([sensor.reads for sensor in worker.sensors],[0,2,0])

    def test_cached_ranges_and_single_hits_on_different_sensors_do_not_enter(self):
        worker = self.worker(hits=2)
        self.assertIsNone(self.read(worker,10.02,{0:300}))
        for _ in range(5):
            self.assertIsNone(self.read(worker,10.03,{}))
        self.assertIsNone(self.read(worker,10.04,{1:310,2:8191}))
        self.assertEqual(worker.sensor_hits,[1,1,0])
        self.assertFalse(worker.gate.present)

    def test_isolated_hit_is_rejected_and_next_pair_gets_new_anchor(self):
        worker = self.worker(hits=2)
        for stamp,values in ((10.02,{2:200}),(10.04,{2:8191}),(10.06,{2:250})):
            self.assertIsNone(self.read(worker,stamp,values))
        self.assertEqual(worker.rejected_hits,[0,0,1])
        self.assertEqual(self.read(worker,10.08,{2:240}),'enter')
        self.assertEqual(worker.gate.last_enter_raw_at,10.06)

    def test_stalled_sensor_cannot_join_distant_low_samples_into_a_pair(self):
        worker = self.worker(hits=2)
        self.assertIsNone(self.read(worker,10.02,{0:300}))
        self.assertIsNone(self.read(worker,10.2,{0:300}))
        self.assertEqual(self.read(worker,10.22,{0:300}),'enter')
        self.assertEqual(worker.gate.last_enter_raw_at,10.2)

    def test_qualified_enter_still_needs_five_fresh_all_sensor_clear_batches(self):
        worker = self.worker(hits=2)
        self.read(worker,10.02,{0:300})
        self.assertEqual(self.read(worker,10.04,{0:300}),'enter')
        for stamp in (10.06,10.08,10.1,10.12):
            self.assertIsNone(self.read(worker,stamp,{0:8191,1:8191,2:8191}))
            self.assertIsNone(self.read(worker,stamp+.001,{}))
            self.assertTrue(worker.gate.present)
        self.assertEqual(self.read(worker,10.14,{0:8191,1:8191,2:8191}),'clear')

    def test_single_mode_uses_configured_batch_hits(self):
        worker = self.worker(hits=2)
        worker.mode = 'single'
        gate = worker._create_range_gate(500,2,5)
        self.assertIsNone(gate.update((300,8191,8191),10.02))
        self.assertEqual(gate.update((300,8191,8191),10.04),'enter')

    def test_single_fast_hit_wakes_before_other_sensors_are_ready(self):
        worker = self.worker()
        worker.sensors[1].value,worker.sensors[1].data_ready = 300,True
        with patch('fast_tof.time.monotonic',return_value=10.02):
            ranges = worker._read_ranges()
            self.assertEqual(worker.gate.update(ranges,10.02),'enter')
            self.assertIsNone(worker._read_ranges())
        self.assertEqual([sensor.reads for sensor in worker.sensors],[0,1,0])

    def test_partial_cached_batches_cannot_clear_a_present_gate(self):
        worker = self.worker()
        worker.gate.update((300,8191,8191),10.)
        with patch('fast_tof.time.monotonic',return_value=10.05):
            for _ in range(8):
                worker.sensors[0].data_ready = True
                self.assertIsNone(worker._read_ranges())
        self.assertEqual(worker.gate.absent_count,0)
        self.assertTrue(worker.gate.present)
        with patch('fast_tof.time.monotonic',return_value=10.1):
            for sensor in worker.sensors:
                sensor.data_ready = True
            ranges = worker._read_ranges()
        self.assertIsNone(worker.gate.update(ranges,10.1))
        self.assertEqual(worker.gate.absent_count,1)

    def test_missing_sensor_reports_a_fault_instead_of_using_stale_clear(self):
        worker = self.worker()
        with patch('fast_tof.time.monotonic',return_value=10.6), \
             self.assertRaisesRegex(RuntimeError,'ToF1'):
            worker._read_ranges()

    def test_setup_starts_all_three_continuous_sensors_before_reader_thread(self):
        from unittest.mock import MagicMock
        worker = self.worker()
        worker.sensors = [MagicMock() for _ in range(3)]
        worker._configure_sensors()
        for sensor in worker.sensors:
            self.assertEqual(sensor.measurement_timing_budget,20000)
            sensor.start_continuous.assert_called_once()


class WeightWakeTest(unittest.TestCase):
    def setup_tracker(self):
        tracker = WeightTracker(-200)
        for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
            tracker.append(-400000,stamp)
        wake = WeightWake()
        self.assertIsNone(wake.observe(tracker,9.91))
        return tracker,wake

    def test_two_distinct_samples_wake_add_or_remove_without_guessing_sku(self):
        for delta in (39.1,-39.1):
            tracker,wake = self.setup_tracker()
            raw = round(-400000+tracker.factor*delta)
            tracker.append(raw,10.)
            self.assertIsNone(wake.observe(tracker,10.01))
            self.assertIsNone(wake.observe(tracker,10.02)) # same sample isn't a second hit
            tracker.append(raw,10.1)
            event = wake.observe(tracker,10.11)
            self.assertEqual(event.stamp,10.)
            self.assertEqual(event.baseline[0],-400000)
            self.assertFalse(hasattr(event,'label'))
            result = LocalResult({'BIMBIMPOCA':39.1})
            result.enter(event.stamp,tracker,baseline_override=event.baseline)
            self.assertEqual(result.event.before_raw,-400000)

    def test_one_spike_then_return_does_not_open_a_passage(self):
        tracker,wake = self.setup_tracker()
        tracker.append(-407820,10.)
        self.assertIsNone(wake.observe(tracker,10.01))
        tracker.append(-400000,10.1)
        self.assertIsNone(wake.observe(tracker,10.11))

    def test_reset_and_dropouts_disarm_old_baseline(self):
        tracker,wake = self.setup_tracker()
        tracker.mark_discontinuity(10.)
        tracker.append(-407820,10.1)
        self.assertIsNone(wake.observe(tracker,10.11))
        self.assertIsNone(wake.baseline)
        tracker,wake = self.setup_tracker()
        tracker.append(-407820,10.4)
        self.assertIsNone(wake.observe(tracker,10.41))
        self.assertIsNone(wake.baseline)

    def test_active_passage_disarms_and_finished_load_becomes_new_baseline(self):
        tracker,wake = self.setup_tracker()
        self.assertIsNone(wake.observe(tracker,10.,busy=True))
        for stamp in (10.1,10.2,10.3,10.4,10.5):
            tracker.append(-407820,stamp)
        self.assertIsNone(wake.observe(tracker,10.51))
        self.assertEqual(wake.baseline[0],-407820)
        tracker.append(-407820,10.6)
        self.assertIsNone(wake.observe(tracker,10.61))


class SelectionTest(unittest.TestCase):
    def test_late_probe_can_recover_item_seen_just_before_tof(self):
        base,image = self.images()
        frames = [FramePacket(1,9.4,base),FramePacket(2,9.8,image),
                  FramePacket(3,10.12,base.copy()),FramePacket(4,10.3,base.copy())]
        clip = self.clip(frames,pre_seconds=.65)
        for source in ('cart','gate'):
            clip.note(source,frames[2],[])
            clip.note(source,frames[3],[])
            clip.selected[source] = 2
        self.assertEqual(clip.choose()[1].sequence,2)

    def test_collection_does_not_rank_every_eviction_and_probe_quality_is_bounded(self):
        import passage_buffer
        base,image = self.images()
        frames = [FramePacket(i,9.4+i/30.,image if i > 18 else base)
                  for i in range(37)]
        with patch('passage_buffer.quality_from_gray',wraps=passage_buffer.quality_from_gray) as quality:
            clip = self.clip(frames,pre_seconds=.65,max_frames=24)
            self.assertEqual(quality.call_count,0)
            clip.choose()
            self.assertLessEqual(quality.call_count,10)

    def test_empty_probe_near_trigger_does_not_exclude_product_60ms_later(self):
        base,image = self.images()
        frames = [FramePacket(1,9.8,base),FramePacket(2,9.98,base.copy()),
                  FramePacket(3,10.04,image),FramePacket(4,10.3,base.copy())]
        clip = self.clip(frames)
        clip.note('cart',frames[1],[])
        clip.note('gate',frames[1],[])
        source,packet = clip.choose()
        self.assertEqual(packet.sequence,3)

    def test_probe_does_not_spend_budget_on_old_pretrigger_background(self):
        base,image = self.images()
        old = image.copy(); old[5:20,5:20] = 0
        frames = [FramePacket(1,9.4,base),FramePacket(2,9.45,old),
                  FramePacket(3,10.12,image),FramePacket(4,10.24,image.copy())]
        clip = self.clip(frames,pre_seconds=.65)
        for _ in range(4):
            source,packet = clip.choose()
            self.assertGreaterEqual(packet.stamp,9.9)
            clip.note(source,packet,[])
            clip.selected[source] += 1

    def test_global_exposure_shift_is_not_ranked_as_a_moving_product(self):
        base,image = self.images()
        brighter = np.clip(base.astype(np.int16)+30,0,255).astype(np.uint8)
        self.assertFalse(foreground_quality(brighter,base)[0])
        self.assertTrue(foreground_quality(image,base)[0])

    def test_transient_resume_preserves_clip_baseline_frames_and_call_budget(self):
        base,image = self.images()
        clip = self.clip([FramePacket(1,9.8,base),FramePacket(2,10.12,image)])
        clip.calls = 2
        clip.note('cart',list(clip.frames['cart'].values())[-1],[((50,30,60,60),0,.9)])
        clip.clear(10.2)
        clip.resume()
        self.assertEqual(clip.token,1)
        self.assertEqual(clip.started,10.)
        self.assertEqual(clip.calls,2)
        self.assertIn('cart',clip.strong_hints)
        self.assertIsNone(clip.clear_at)

    def clip(self, frames, **kwargs):
        camera = SimpleNamespace(restarts=lambda:0,
                                 window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        clip = PassageBuffer([camera,camera],selected_mode=True,**kwargs)
        with patch('passage_buffer.time.monotonic',return_value=10.6):
            clip.begin(10.,1)
        return clip

    def test_short_passage_selects_clear_earlier_item_over_recent_blurred_hand(self):
        base,image = self.images()
        blurred = cv2.GaussianBlur(image,(15,15),4)
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.,image),
                  FramePacket(3,10.55,blurred)]
        clip = self.clip(frames)
        clip.clear(10.55)
        self.assertEqual(clip.choose()[1].sequence,2)

    def test_ranking_reuses_small_images_and_filter_preserves_original_full_frame(self):
        import passage_buffer
        base,image = self.images()
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.,image),FramePacket(3,10.2,image.copy())]
        clip = self.clip(frames)
        with patch('passage_buffer.thumbnail',wraps=passage_buffer.thumbnail) as resize:
            source,packet = clip.choose()
            warmed = resize.call_count
            clip.choose()
            clip.filter_rows(source,packet,[((50,30,60,60),0,.9)])
            self.assertEqual(resize.call_count,warmed)
        self.assertIs(packet.frame,frames[packet.sequence-1].frame)

    def test_last_normal_call_strong_identity_gets_independent_verification_and_weight_result(self):
        from concurrent.futures import Future
        from product_labels import CLASS_NAMES_11
        from test_v3_local_result import LocalResultTest
        base,image = self.images()
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.,image),
                  FramePacket(3,10.16,image.copy()),FramePacket(4,10.32,image.copy())]
        clip = self.clip(frames,max_calls=2,verification_calls=2)
        clip.clear(10.5)
        result,tracker = LocalResultTest().prepare()
        result.clear(10.5)
        requests = []
        def submit(packet):
            future = Future(); requests.append((packet,future)); return future
        runtime = SimpleNamespace(owner=SimpleNamespace(names=CLASS_NAMES_11),submit_buffer=submit)
        for index,now in enumerate((10.6,10.8,11.)):
            clip.advance(runtime,now,poll=False)
            packet,future = requests[-1]
            future.set_result([] if index == 0 else [((50,30,60,60),0,.9)])
            for source,packet,rows,token in clip.advance(runtime,now+.1,need_more=False):
                result.observe(source,packet,rows,now+.1,buffer_token=token)
        self.assertEqual(clip.calls,3)
        self.assertTrue(result.identity_ready())
        self.assertIn('BỎ VÀO',result.tick(tracker,11.41,True))
        self.assertGreaterEqual(abs(requests[0][0].stamp-requests[2][0].stamp),.12)

    def test_empty_results_do_not_get_extra_verification_calls(self):
        base,image = self.images()
        clip = self.clip([FramePacket(1,9.8,base),FramePacket(2,10.,image)],
                         max_calls=2,verification_calls=2)
        clip.clear(10.5)
        clip.calls,clip.recovery_started = 2,10.6
        self.assertFalse(clip.can_verify(10.7))
        self.assertTrue(clip.exhausted(10.7))

    def test_verification_budget_is_bounded_and_cannot_reuse_duplicate_only_frames(self):
        base,image = self.images()
        packet = FramePacket(2,10.,image)
        clip = self.clip([FramePacket(1,9.8,base),packet],max_calls=2,verification_calls=2)
        clip.clear(10.5)
        clip.calls,clip.recovery_started = 2,10.6
        clip.note('cart',packet,[((50,30,60,60),0,.9)])
        clip.note('gate',packet,[])
        self.assertIsNone(clip.choose(verification_only=True))
        clip.calls = 4
        self.assertFalse(clip.can_verify(10.7))
        clip.calls = 2
        self.assertFalse(clip.can_verify(15.2))
        clip.finish()
        self.assertFalse(clip.strong_hints)

    def test_slow_hand_only_passage_reserves_budget_and_selects_late_product(self):
        from concurrent.futures import Future
        from product_labels import CLASS_NAMES_11
        base,image = self.images()
        hand = base.copy(); hand[5:25,5:25] = 200
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.,hand),
                  FramePacket(3,10.2,hand.copy()),FramePacket(4,10.4,hand.copy())]
        camera = SimpleNamespace(restarts=lambda:0,
                                 window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        clip = PassageBuffer([camera,camera],selected_mode=True,pre_seconds=.65)
        with patch('passage_buffer.time.monotonic',return_value=10.5):
            clip.begin(10.,1)
        requests = []
        def submit(packet):
            future = Future(); requests.append((packet,future)); return future
        runtime = SimpleNamespace(owner=SimpleNamespace(names=CLASS_NAMES_11),submit_buffer=submit)
        clip.advance(runtime,10.5,allow_active=True)
        requests[-1][1].set_result([((5,5,20,20),10,.9)])
        clip.advance(runtime,10.8,allow_active=True)
        requests[-1][1].set_result([((5,5,20,20),10,.9)])
        clip.advance(runtime,11.1,allow_active=True)
        for now in (11.5,12.,13.,14.):
            clip.advance(runtime,now,allow_active=True)
        self.assertEqual(clip.calls,2) # unchanged hand never consumes the remaining budget
        frames.append(FramePacket(5,15.,image))
        clip.collect(15.01)
        clip.clear(15.1)
        clip.advance(runtime,15.1)
        self.assertEqual(requests[-1][0].sequence,5)
        self.assertEqual(clip.calls,3)
        requests[-1][1].set_result([((50,30,60,60),0,.9)])
        clip.advance(runtime,15.4)
        self.assertEqual(requests[-1][0].sequence,5) # opposite angle, not old hand neighbors
        self.assertEqual(clip.calls,4)

    def test_new_scene_can_wake_an_extra_probe_before_clear(self):
        from concurrent.futures import Future
        base,image = self.images()
        before = FramePacket(1,9.8,base)
        first = FramePacket(2,10.,image)
        changed = FramePacket(3,15.,base.copy())
        changed.frame[5:80,5:80] = 220
        frames = [before,first,changed]
        camera = SimpleNamespace(restarts=lambda:0,
                                 window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        clip = PassageBuffer([camera,camera],selected_mode=True)
        with patch('passage_buffer.time.monotonic',return_value=15.01):
            clip.begin(10.,1)
        clip.calls = 2
        clip.note('cart',first,[]); clip.note('gate',first,[])
        requests = []
        runtime = SimpleNamespace(submit_buffer=lambda packet:requests.append(packet) or Future())
        clip.advance(runtime,15.01,allow_active=True)
        self.assertIsNone(clip.clear_at)
        self.assertEqual(requests[0].sequence,3)

    def images(self):
        base = np.full((120,160,3),100,np.uint8)
        image = base.copy()
        image[30:90,50:110] = np.indices((60,60)).sum(axis=0)[...,None]%2*100+100
        return base,image

    def test_foreground_detail_beats_blurred_foreground_not_static_background(self):
        base,image = self.images()
        blurred = cv2.GaussianBlur(image,(15,15),4)
        self.assertFalse(foreground_quality(base,base)[0])
        self.assertGreater(foreground_quality(image,base)[2],foreground_quality(blurred,base)[2])

    def test_saturated_subject_is_penalized(self):
        base,image = self.images()
        saturated = base.copy(); saturated[30:90,50:110] = 255
        self.assertGreater(foreground_quality(image,base)[1],foreground_quality(saturated,base)[1])

    def test_selected_mode_preserves_30fps_fast_object_and_runs_before_clear_without_live_hint(self):
        base,image = self.images()
        frames = [FramePacket(1,9.9,base),FramePacket(2,10.,image),
                  FramePacket(3,10.033,base),FramePacket(4,10.066,base)]
        class Camera:
            def window(self,start,end):
                return [packet for packet in frames if start <= packet.stamp <= end]
            def restarts(self):
                return 0
        clip = PassageBuffer([Camera(),Camera()],selected_mode=True,pre_seconds=.65)
        with patch('passage_buffer.time.monotonic',return_value=10.07):
            clip.begin(10.,1)
        self.assertEqual(len(clip.frames['cart']),4)
        from concurrent.futures import Future
        requests = []
        runtime = SimpleNamespace(submit_buffer=lambda packet: requests.append(packet) or Future())
        clip.advance(runtime,10.07,allow_active=True)
        self.assertIsNone(clip.clear_at)
        self.assertEqual(requests[0].sequence,2)

    def test_capture_floor_excludes_images_from_previous_clear(self):
        base,image = self.images()
        frames = [FramePacket(1,9.7,image),FramePacket(2,9.9,base),FramePacket(3,10.,image)]
        camera = SimpleNamespace(restarts=lambda:0,
                                 window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        clip = PassageBuffer([camera,camera],selected_mode=True,pre_seconds=.65)
        with patch('passage_buffer.time.monotonic',return_value=10.1):
            clip.begin(10.,1,floor=9.8)
        self.assertNotIn((1,9.7),clip.frames['cart'])

    def test_static_old_product_is_excluded_while_moving_product_and_hand_are_kept(self):
        base,image = self.images()
        frames = [FramePacket(1,9.9,base),FramePacket(2,10.,image)]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:frames)
        clip = PassageBuffer([camera,camera],selected_mode=True)
        with patch('passage_buffer.time.monotonic',return_value=10.1):
            clip.begin(10.,1)
        rows = [((50,30,60,60),0,.9),((0,0,20,20),1,.95),((0,0,20,20),10,.9)]
        kept = clip.filter_rows('cart',frames[1],rows)
        self.assertEqual([class_id for _,class_id,_ in kept],[0,10])


if __name__ == '__main__':
    unittest.main()
