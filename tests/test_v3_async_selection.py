from runtime_paths import PI_DIR
from concurrent.futures import Future
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import sys
import threading
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from fusion_hardware import FramePacket
from passage_buffer import PassageBuffer
from weight_phase import CaptureWindow


class ManualExecutor:
    def __init__(self,*a,**kw):
        self.jobs = []
    def submit(self,function,*args):
        future = Future()
        future.set_running_or_notify_cancel()
        self.jobs.append((function,args,future))
        return future
    def complete(self,index=0):
        function,args,future = self.jobs[index]
        future.set_result(function(*args))
    def shutdown(self,**kw):
        pass


class AsyncSelectionTest(unittest.TestCase):
    def clip(self,async_rank=True,manual=True):
        base = np.full((120,160,3),100,np.uint8)
        image = base.copy(); image[30:90,50:110] = 190
        frames = [FramePacket(1,9.8,base),FramePacket(2,10.15,image),
                  FramePacket(3,10.32,image.copy()),FramePacket(4,10.75,image.copy())]
        camera = SimpleNamespace(restarts=lambda:0,window=lambda start,end:[p for p in frames if start <= p.stamp <= end])
        with patch('passage_buffer.ThreadPoolExecutor',ManualExecutor) if manual else nullcontext():
            clip = PassageBuffer([camera,camera],selected_mode=True,weight_guided=True,async_rank=async_rank)
        with patch('passage_buffer.time.monotonic',return_value=10.8):
            clip.begin(10.,1)
        clip.clear(10.6)
        clip.focus_weight(CaptureWindow('add',10.4,10.,10.6))
        self.addCleanup(clip.close)
        requests = []
        runtime = SimpleNamespace(submit_buffer=lambda packet:requests.append(packet) or Future())
        return clip,frames,runtime,requests

    def test_ranking_is_nonblocking_and_result_only_poll_preserves_pending_work(self):
        clip,frames,runtime,requests = self.clip()
        clip.advance(runtime,10.8)
        self.assertEqual(len(clip.rank_executor.jobs),1)
        self.assertFalse(requests)
        self.assertFalse(clip.exhausted(10.81))
        clip.advance(runtime,10.81,need_more=False)
        self.assertIsNotNone(clip.rank_pending)
        clip.advance(runtime,10.82)
        self.assertEqual(len(clip.rank_executor.jobs),1)
        clip.rank_executor.complete()
        clip.advance(runtime,10.83,poll=False)
        self.assertEqual(len(requests),1)
        self.assertTrue(any(requests[0] is packet for packet in frames))
        self.assertEqual(clip.calls,1)

    def test_running_old_rank_job_cannot_submit_into_new_turn(self):
        clip,frames,runtime,requests = self.clip()
        clip.advance(runtime,10.8)
        with patch('passage_buffer.time.monotonic',return_value=11.):
            clip.begin(11.,2)
        clip.rank_executor.complete()
        clip.advance(runtime,11.01,allow_active=True)
        self.assertFalse(requests)
        self.assertEqual(clip.calls,0)

    def test_phase_change_rejects_completed_rank_outside_current_window(self):
        clip,frames,runtime,requests = self.clip()
        clip.advance(runtime,10.8)
        clip.focus_weight(CaptureWindow('remove',10.7,10.58,10.9))
        clip.rank_executor.complete()
        clip.advance(runtime,10.85)
        self.assertFalse(requests)
        self.assertEqual(clip.calls,0)

    def test_snapshot_isolated_from_concurrent_capture_and_identity_changes(self):
        clip,frames,runtime,requests = self.clip()
        clip.advance(runtime,10.8)
        _,args,_ = clip.rank_executor.jobs[0]
        snapshot = args[0]
        clip.frames['cart'].clear()
        clip.analyzed.add(('cart',2,10.15))
        clip.analyzed.add(('cart',3,10.32))
        self.assertEqual(len(snapshot.frames['cart']),4)
        self.assertFalse(snapshot.analyzed)
        clip.rank_executor.complete()
        clip.advance(runtime,10.85)
        self.assertFalse(requests)  # This frame was already handled while ranking.

    def test_real_rank_thread_allows_capture_to_continue_and_keeps_original_frame(self):
        clip,frames,runtime,requests = self.clip(manual=False)
        started,release = threading.Event(),threading.Event()
        original_choose = PassageBuffer.choose
        def blocked_choose(snapshot,*a,**kw):
            started.set()
            if not release.wait(1.):
                raise AssertionError('rank thread did not get released')
            return original_choose(snapshot,*a,**kw)
        with patch.object(PassageBuffer,'choose',blocked_choose):
            try:
                clip.advance(runtime,10.8)
                self.assertTrue(started.wait(1.))
                frames.append(FramePacket(5,10.82,frames[1].frame.copy()))
                clip.collect(10.83)
                self.assertIn((5,10.82),clip.frames['cart'])
                self.assertFalse(requests)
                future = clip.rank_pending[2]
            finally:
                release.set()
            future.result(timeout=1.)
            clip.advance(runtime,10.84,poll=False)
        self.assertEqual(len(requests),1)
        self.assertTrue(any(requests[0] is packet for packet in frames))

    def test_identity_ready_cancels_scheduling_without_spending_an_ai_call(self):
        clip,frames,runtime,requests = self.clip()
        clip.advance(runtime,10.8)
        clip.advance(runtime,10.81,need_more=False,poll=False)
        self.assertIsNone(clip.rank_pending)
        clip.rank_executor.complete()
        self.assertFalse(requests)
        self.assertEqual(clip.calls,0)

    def test_remove_checks_missing_phase_view_before_prioritizing_strong_neighbor(self):
        clip,frames,_,_ = self.clip(async_rank=False)
        clip.focus_weight(CaptureWindow('remove',10.4,10.28,10.9))
        clip.note('cart',frames[1],[])  # Outside REMOVE; must not count as checked.
        clip.note('gate',frames[2],[((50,30,60,60),0,.9)])
        source,packet = clip.choose()
        self.assertEqual(source,'cart')
        self.assertGreaterEqual(packet.stamp,10.28)

    def test_remove_filters_independence_before_shortlist_and_verifies_good_view_first(self):
        clip,frames,_,_ = self.clip(async_rank=False)
        image = frames[1].frame
        packet = FramePacket(10,10.7,image)
        gate = [FramePacket(8+i,10.633+i/30.,image) for i in range(10)]
        clip.frames['gate'].update(((p.sequence,p.stamp),p) for p in gate)
        clip.focus_weight(CaptureWindow('remove',10.4,10.28,11.1))
        clip.clear(11.)
        clip.note('cart',frames[2],[])
        clip.note('cart',frames[3],[])
        clip.note('gate',packet,[((50,30,60,60),0,.9)])
        clip.selected = {'cart':2,'gate':3}
        source,candidate = clip.choose()
        self.assertEqual(source,'gate')
        self.assertGreaterEqual(abs(candidate.stamp-10.7),.12-1e-6)
        self.assertLessEqual(abs(candidate.stamp-10.7),.20)

    def test_weak_probe_cannot_exclude_a_brief_product_seen_33ms_later(self):
        from collections import OrderedDict
        clip,frames,_,_ = self.clip(async_rank=False)
        image = frames[1].frame
        first = FramePacket(10,10.7,image)
        second = FramePacket(11,10.733,image.copy())
        clip.frames['cart'] = OrderedDict([((10,10.7),first),((11,10.733),second)])
        clip.frames['gate'] = OrderedDict([((10,10.7),first)])
        clip.focus_weight(CaptureWindow('remove',10.7,10.69,10.8))
        clip.note('cart',first,[((50,30,60,60),0,.537)])
        clip.note('gate',first,[])
        source,candidate = clip.choose()
        self.assertEqual(source,'cart')
        self.assertIs(candidate,second)

    def test_many_empty_probes_do_not_remove_strong_view_verification_priority(self):
        clip,frames,_,_ = self.clip(async_rank=False)
        image = frames[1].frame
        strong = FramePacket(10,10.7,image)
        neighbor = FramePacket(11,10.85,image.copy())
        clip.frames['gate'].update([((10,10.7),strong),((11,10.85),neighbor)])
        clip.focus_weight(CaptureWindow('remove',10.4,10.28,11.1))
        clip.note('cart',frames[2],[])
        for index in range(4):
            clip.note('gate',FramePacket(20+index,10.3+index*.06,image),[])
        clip.note('gate',strong,[((50,30,60,60),0,.9)])
        clip.selected = {'cart':2,'gate':5}
        self.assertEqual(clip.support_hits('gate'),1)
        source,candidate = clip.choose(verification_only=True)
        self.assertEqual(source,'gate')
        self.assertGreaterEqual(abs(candidate.stamp-strong.stamp),.12-1e-6)

    def test_empty_probe_33ms_from_a_valid_independent_neighbor_does_not_exclude_it(self):
        clip,frames,_,_ = self.clip(async_rank=False)
        image = frames[1].frame
        clip.focus_weight(CaptureWindow('remove',10.4,10.28,11.1))
        clip.note('gate',FramePacket(10,10.7,image),[((50,30,60,60),0,.9)])
        clip.note('gate',FramePacket(11,10.82,image),[])
        self.assertTrue(clip.independent('gate',10.853))
        self.assertFalse(clip.independent('gate',10.78))
        clip.finish()
        self.assertFalse(clip.supported)


if __name__ == '__main__':
    unittest.main()
