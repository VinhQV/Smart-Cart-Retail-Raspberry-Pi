from runtime_paths import PI_DIR
import importlib.util
import io
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
import sys
import time
import threading
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

sys.path.insert(0, str(PI_DIR.parent / "v3"))
import offline
from product_labels import CLASS_NAMES_11
from fusion_hardware import FramePacket

spec = importlib.util.spec_from_file_location("v3_entry_offline_test", PI_DIR.parent / "v3/run.py")
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


def fixture_arguments(options=()):
    legacy = [] if '--backend-url' in options else ['--tof-mode','legacy','--ai-policy','live']
    return entry.arguments(["--model", str(PI_DIR / "models/best_4.tflite"), *legacy, *options])


class OfflineTest(unittest.TestCase):
    def test_async_selected_remove_confirms_from_buffer_on_one_model_owner(self):
        self.run_buffer_mode('selected',11.1)

    def test_realtime_detects_object_without_hand_and_confirms_while_trigger_stays_active(self):
        self.run_buffer_mode('realtime',100.)

    def test_final_capture_loop_reaches_actual_sql_ack_on_one_model_owner(self):
        self.run_buffer_mode('realtime',100.,final=True)

    def run_buffer_mode(self,policy,clear_stamp,final=False):
        from fusion_weight import WeightTracker
        from single_model import SingleModelOwner,gate_rows
        _,args = fixture_arguments(['--ai-policy',policy,'--tof-mode','continuous',
                                    '--weight-reader','thread','--no-weight-wake'])
        names = ['BIMBIMPOCA','CAFEG7','giay uot','sua Vina','sua dac','tay']
        clock = {'now':10.01,'enter':False,'clear':False}
        harness = None
        if final:
            from test_v3_final_online import Harness
            harness = Harness(self,{'BIMBIMPOCA':1})
            harness.online.clock = lambda:clock['now']
            args.online_config = harness.config
        tracker = WeightTracker(-200)
        for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
            tracker.append(-407820 if final else -400000,stamp)
        for index in range(90):
            tracker.append(-400000 if final else -392180,10.5+index*.1)
        base = np.full((480,640,3),100,np.uint8)
        image = base.copy(); image[100:200,100:200] = 190
        class Camera:
            def __init__(self,*a,**kw):
                self.frames = [FramePacket(1,9.8,base),FramePacket(2,10.1,base.copy()),
                               FramePacket(3,10.3,base.copy()),FramePacket(4,10.75,image),
                               FramePacket(5,10.91,image.copy()),FramePacket(6,11.03,image.copy())]
            def window(self,start,end):
                return [packet for packet in self.frames if start <= packet.stamp <= end]
            def snapshot(self):
                return FramePacket(99,clock['now'],image if policy == 'realtime' and clock['now'] >= 10.75 else base),30.,None
            def restarts(self):
                return 0
            def close(self):
                pass
        invocations = []
        class Detector:
            input_size,input_info = 320,{}
            def detect(self,frame):
                invocations.append(threading.get_ident())
                return [((100,100,100,100),0,.9)] if frame[150,150,0] > 150 else []
        class Runtime:
            def start(self,args):
                self.owner = SingleModelOwner(Detector,names,selected_only=args.ai_policy == 'selected',
                                              appearance_live=args.ai_policy == 'realtime',
                                              crop_retries=args.roi_retries if args.ai_policy == 'realtime' else 0)
                self.live_seen = False
            def bind(self,*a):
                self.owner.bind(*a)
            def submit_buffer(self,packet):
                return self.owner.submit_buffer(packet)
            def submit_recovery(self,source,packet,token):
                return self.owner.submit_buffer(packet,source,token)
            def drain(self):
                rows = self.owner.drain()
                self.live_seen |= bool(rows)
                return [(row.source,row.packet,list(row.rows) if row.source == 'cart' else
                         gate_rows(row.rows,names)) for row in rows]
            def extend_live(self,*a):
                self.owner.extend_live(*a)
            def begin_live(self,*a):
                self.owner.begin_live(*a)
            def stop_live(self):
                self.owner.stop_live()
            def close(self):
                self.owner.close()
        sensor = MagicMock()
        sensor.lock = threading.Lock()
        sensor.gate = SimpleNamespace(present=True)
        sensor.snapshot.return_value = ((8191,)*3,None)
        sensor.is_clear.side_effect = lambda:(final and not clock['enter']) or clock['now'] >= clear_stamp
        def drain():
            if not clock['enter']:
                if final and not harness.online.can_enter:
                    return []
                clock['enter'] = True
                return [('enter',10.,(300,8191,8191),None,10.)]
            if clock['now'] >= clear_stamp and not clock['clear']:
                clock['clear'] = True
                sensor.gate.present = False
                return [('clear',clear_stamp,(8191,)*3,clear_stamp-.1,None)]
            return []
        sensor.drain.side_effect = drain
        keys = MagicMock(); keys.__enter__.return_value = keys
        def key():
            threading.Event().wait(.002)  # Yield to real rank/model workers; virtual clock stays deterministic.
            clock['now'] += .02
            return ('q',None) if clock['now'] >= 14. else (None,None)
        keys.read.side_effect = key
        scale = MagicMock(); scale.tracker = tracker
        scale.clock_backend,scale.clock_high_max_us = 'python',0.
        runtime = Runtime()
        output = io.StringIO()
        with patch.object(offline,'CameraWorker',Camera), \
             patch.object(offline,'FastToFWorker',return_value=sensor), \
             patch.object(offline,'HX711Worker',return_value=scale), \
             patch.object(offline,'TerminalKeys',return_value=keys), \
             patch.object(offline.time,'monotonic',side_effect=lambda:clock['now']), \
             patch.object(offline.time,'sleep'), \
             patch('final_online.FinalOnline',return_value=harness.online if final else None), \
             redirect_stdout(output):
            offline.main(args,runtime)
        text = output.getvalue()
        if final:
            self.assertEqual(harness.online.accepted,{'add':0,'remove':1},(text,harness.log))
            self.assertEqual(harness.db.cart_snapshot(harness.session)['total_quantity'],0)
            self.assertEqual(len(harness.posts),1)
            self.assertEqual(len(set(invocations)),1)
            self.assertFalse(clock['clear'])
            self.assertNotIn('KẾT QUẢ #1',text)  # Local candidate is never printed as a server success.
            return
        self.assertEqual(text.count('KẾT QUẢ #1'),1,text)
        self.assertIn('LẤY RA: BIMBIMPOCA',text)
        self.assertIn('rank=async',text)
        self.assertEqual(len(set(invocations)),1)
        if policy == 'selected':
            self.assertFalse(runtime.live_seen)
        else:
            self.assertTrue(runtime.live_seen)
            self.assertFalse(clock['clear'])
            self.assertNotIn('V3 ToF | CLEAR',text)
            self.assertIn('chốt được trước CLEAR',text)

    def test_realtime_does_not_require_product_weight_catalog(self):
        weights_path = PI_DIR.parent/'v3/product_weights.json'
        with patch.object(Path,'is_file',lambda path:path != weights_path):
            _,args = entry.arguments(['--ai-policy','realtime'])
        self.assertEqual(args.ai_policy,'realtime')

    def test_relative_debug_directory_is_anchored_at_project_root(self):
        _,args = fixture_arguments(['--debug-dir','v3/data/failed_precision'])
        self.assertEqual(args.debug_dir,PI_DIR.parent/'v3/data/failed_precision')

    def test_selected_loop_confirms_fast_tof_and_weight_only_wakes_without_live_ai(self):
        from concurrent.futures import Future
        from fusion_weight import WeightTracker
        from passage_buffer import PassageBuffer
        def synchronous_buffer(*a,**kw):
            self.assertTrue(kw.pop('async_rank'))
            return PassageBuffer(*a,**kw)
        names = ['BIMBIMPOCA','CAFEG7','giay uot','sua Vina','sua dac','tay']
        for origin in ('tof','tof_gap','tof_remove','weight'):
            with self.subTest(origin=origin):
                _,args = fixture_arguments(['--ai-policy','selected','--tof-mode','continuous',
                                            '--weight-reader','thread'])
                tracker = WeightTracker(-200)
                for stamp in (9.4,9.5,9.6,9.7,9.8,9.9):
                    tracker.append(-400000,stamp)
                start = 10.5 if origin == 'tof_remove' else 10.4 if origin != 'weight' else 10.
                for index in range(12 if origin == 'tof_remove' else 8):
                    tracker.append(-392180 if origin == 'tof_remove' else -407820,start+index*.1)
                timeline = ([10.11,10.31,10.51,10.71,10.91,11.11,11.31,11.51] if origin == 'tof_remove' else
                            [10.07,10.17,10.36,10.81] if origin == 'tof_gap' else
                            [10.07,10.17,10.31,10.81] if origin == 'tof'
                            else [9.91,10.01,10.11,10.21,10.31,10.71])
                phase = {'index':0}
                base = np.full((480,640,3),100,np.uint8)
                image = base.copy(); image[100:200,100:200] = 190
                stamp = 10.75 if origin == 'tof_remove' else 10. if origin != 'weight' else 9.97
                class Camera:
                    def __init__(self,source,*a,**kw):
                        self.source = source
                        self.frames = [FramePacket(1,9.8,base),
                                       FramePacket(2,stamp,image),FramePacket(3,stamp+.033,image.copy())]
                        if origin == 'tof_remove':
                            self.frames = [FramePacket(1,9.8,base),FramePacket(2,10.1,base.copy()),
                                           FramePacket(3,10.3,base.copy()),FramePacket(4,10.7,base.copy()),
                                           FramePacket(5,10.75,image),FramePacket(6,10.91,image.copy()),
                                           FramePacket(7,11.03,image.copy())]
                    def snapshot(self):
                        return FramePacket(9,timeline[phase['index']],base),30.,None
                    def window(self,start,end):
                        return [p for p in self.frames if start <= p.stamp <= end]
                    def restarts(self):
                        return 0
                    def close(self):
                        pass
                sensor = MagicMock()
                sensor.snapshot.side_effect = lambda: ((8191,)*3,None)
                sensor.is_clear.side_effect = lambda: origin == 'weight' or phase['index'] >= (5 if origin == 'tof_remove' else 2)
                sensor.drain.side_effect = lambda: ([] if origin == 'weight' else
                    [('enter',10.,(300,8191,8191),None,10.)] if phase['index'] == 0 else
                    [('clear',11.1,(8191,)*3,11.,None)] if origin == 'tof_remove' and phase['index'] == 5 else
                    [] if origin == 'tof_remove' else
                    ([('clear',10.2,(8191,)*3,10.1,None),
                      ('enter',10.25,(300,8191,8191),None,10.25),
                      ('clear',10.35,(8191,)*3,10.25,None)] if origin == 'tof_gap' else
                     [('clear',10.25,(8191,)*3,10.2,None)]) if phase['index'] == 2 else [])
                requests = []
                runtime = MagicMock(); runtime.owner.names = names
                runtime.drain.return_value = []
                def submit(packet):
                    requests.append(packet)
                    future = Future(); future.set_result([((100,100,100,100),0,.9)])
                    return future
                runtime.submit_buffer.side_effect = submit
                keys = MagicMock(); keys.__enter__.return_value = keys
                def read_key():
                    if phase['index'] == len(timeline)-1:
                        return 'q',None
                    phase['index'] += 1
                    return None,None
                keys.read.side_effect = read_key
                scale = MagicMock(); scale.tracker = tracker
                scale.clock_backend,scale.clock_high_max_us = 'python',0.
                output = io.StringIO()
                with patch.object(offline,'CameraWorker',Camera), \
                     patch.object(offline,'PassageBuffer',side_effect=synchronous_buffer), \
                     patch.object(offline,'FastToFWorker',return_value=sensor), \
                     patch.object(offline,'HX711Worker',return_value=scale), \
                     patch.object(offline,'TerminalKeys',return_value=keys), \
                     patch.object(offline.time,'monotonic',side_effect=lambda:timeline[phase['index']]), \
                     patch.object(offline.time,'sleep'), redirect_stdout(output):
                    offline.main(args,runtime)
                text = output.getvalue()
                self.assertEqual(text.count('KẾT QUẢ #1'),1,text)
                self.assertIn('LẤY RA: BIMBIMPOCA' if origin == 'tof_remove' else 'BỎ VÀO: BIMBIMPOCA',text)
                if origin == 'tof_remove':
                    self.assertGreaterEqual(sum(packet.stamp >= 10.75 for packet in requests),2)
                    self.assertLessEqual(len(requests),6)
                    self.assertIn('REMOVE | change',text)
                else:
                    self.assertEqual(len(requests),2)
                if origin == 'weight':
                    self.assertIn('V3 WEIGHT WAKE',text)
                if origin == 'tof_gap':
                    self.assertIn('RESUME',text)
                    self.assertNotIn('Thiếu mốc cân',text)

    def test_default_enables_weight_without_backend_or_mapping(self):
        with patch("gm65_tof_dual_online_v2.arguments", side_effect=AssertionError("online parser called")), \
             patch.object(Path, "is_file", return_value=True):
            common, args = entry.arguments(["--show-ai"])
        self.assertEqual(common.model, PI_DIR / "models/gate_v3_final_320.tflite")
        self.assertEqual(args.cart_model, common.model)
        self.assertIsNone(common.backend_url)
        self.assertTrue(args.show_ai)
        self.assertEqual(args.weight_calibration, PI_DIR / "hx711_calibration.json")
        self.assertFalse(args.no_weight)
        self.assertEqual(args.ai_policy,'realtime')
        self.assertFalse(hasattr(args, "mapping"))

    def test_offline_main_opens_only_cameras_tof_and_model(self):
        _, args = fixture_arguments(["--no-weight"])
        closed = []

        class Camera:
            def __init__(self, source, *a, **kw):
                self.source = source

            def snapshot(self):
                return FramePacket(1, time.monotonic(), np.zeros((480, 640, 3), np.uint8)), 30, None

            def restarts(self):
                return 0

            def window(self, start, end):
                return []

            def close(self):
                closed.append(self.source)

        class ToF:
            def __init__(self, *a, **kw):
                self.sent = False

            def snapshot(self):
                return (400, 8191, 8191), None

            def drain(self):
                if self.sent:
                    return []
                self.sent = True
                return [("enter", time.monotonic(), (400, 8191, 8191), None, None)]

            def close(self):
                closed.append("tof")

        keys = MagicMock()
        keys.__enter__.return_value = keys
        keys.read.side_effect = [(None, None), ("q", None)]
        runtime = MagicMock()
        runtime.owner.names = CLASS_NAMES_11
        runtime.drain.return_value = []
        output = io.StringIO()
        with patch.object(offline, "CameraWorker", Camera), patch.object(offline, "ToFWorker", ToF), \
             patch.object(offline, "TerminalKeys", return_value=keys), \
             patch("fusion_backend.BackendClient", side_effect=AssertionError("backend opened")), \
             patch("fusion_weight.HX711Worker", side_effect=AssertionError("scale opened")), \
             patch("gm65_scanner.Scanner", side_effect=AssertionError("GM65 opened")), \
             patch.object(offline.cv2, "namedWindow", side_effect=AssertionError("headless GUI opened")), \
             redirect_stdout(output):
            offline.main(args, runtime)
        runtime.start.assert_called_once_with(args)
        runtime.bind.assert_called_once()
        self.assertTrue(runtime.close.called)
        self.assertEqual(set(closed), {"cart", "gate", "tof"})
        self.assertIn("V3 OFFLINE", output.getvalue())
        self.assertIn("ENTER", output.getvalue())

    def test_entry_routes_to_offline_without_transaction_main(self):
        with patch.object(entry, "V3Runtime") as runtime, patch.object(offline, "main") as main, \
             patch("gm65_tof_dual_online_v2.main", side_effect=AssertionError("online called")), \
             patch.object(sys, "argv", ["v3", "--model", str(PI_DIR / "models/best_4.tflite")]):
            entry.main()
        main.assert_called_once()
        self.assertIs(main.call_args.args[1], runtime.return_value)

    def test_actual_offline_loop_prints_product_and_scale_result_without_network(self):
        self.run_live_result(39.1)

    def test_live_remove_confirms_without_buffer_or_weight_wake(self):
        self.run_live_result(-39.1)

    def run_live_result(self,delta):
        from fusion_weight import WeightTracker
        _, args = fixture_arguments(["--weight-reader", "thread",'--save-failed-clips',
                                    '--buffer-ai-calls','12'])
        tracker = WeightTracker(-200)
        for stamp in (8.8, 9., 9.2, 9.4, 9.6, 9.8):
            tracker.append(-400000, stamp)
        for stamp in (11., 11.1, 11.2, 11.3, 11.4):
            tracker.append(round(-400000+tracker.factor*delta), stamp)
        clock = {"now": 10.9, "phase": -1}
        camera = MagicMock()
        camera.restarts.return_value = 0
        camera.snapshot.side_effect = lambda: (FramePacket(9, clock["now"],
            np.zeros((480, 640, 3), np.uint8)), 30, None)
        sensor = MagicMock()
        sensor.snapshot.return_value = ((8191,)*3, None)
        def edges():
            clock["phase"] += 1
            if clock["phase"] == 0:
                return [("enter", 10., (400, 8191, 8191), None, 10.)]
            clock["now"] = 11.41
            return [("clear", 10.8, (8191,)*3, 10.7, None)]
        sensor.drain.side_effect = edges
        sensor.is_clear.side_effect = lambda: clock["phase"] > 0
        runtime = MagicMock()
        runtime.owner.names = ["BIMBIMPOCA", "CAFEG7", "giay uot", "sua Vina", "sua dac", "tay"]
        packet = FramePacket(1, 10.4, np.zeros((480, 640, 3), np.uint8))
        runtime.drain.side_effect = [[
            ("cart", packet, [((100, 100, 100, 100), 0, .9)]),
            ("gate", packet, [("BIMBIMPOCA", .9, (100, 100, 200, 200))])], []]
        keys = MagicMock(); keys.__enter__.return_value = keys
        keys.read.side_effect = [(None, None), ("q", None)]
        scale = MagicMock(); scale.tracker = tracker
        scale.clock_backend, scale.clock_high_max_us = "python", 0.
        output = io.StringIO()
        with patch.object(offline, "CameraWorker", return_value=camera), \
             patch.object(offline, "ToFWorker", return_value=sensor), \
             patch.object(offline, "HX711Worker", return_value=scale) as factory, \
             patch.object(offline, "TerminalKeys", return_value=keys), \
             patch.object(offline.time, "monotonic", side_effect=lambda: clock["now"]), \
             patch.object(offline.time, "sleep"), \
             patch.object(offline,'PassageBuffer',side_effect=AssertionError('live constructed buffer')), \
             patch.object(offline,'WeightWake',side_effect=AssertionError('live constructed weight wake')), \
             patch("fusion_backend.BackendClient", side_effect=AssertionError("network opened")), \
             redirect_stdout(output):
            offline.main(args, runtime)
        factory.assert_called_once_with(args.weight_calibration)
        scale.close.assert_called_once()
        runtime.submit_buffer.assert_not_called()
        camera.window.assert_not_called()
        self.assertTrue(runtime.extend_live.called)
        text = output.getvalue()
        self.assertEqual(text.count("KẾT QUẢ #1"), 1)
        self.assertIn(('BỎ VÀO' if delta > 0 else 'LẤY RA')+': BIMBIMPOCA',text)
        self.assertIn(f'{delta:+.1f} g',text)
        self.assertIn('buffer OFF',text)
        self.assertNotIn('V3 BUFFER',text)
        self.assertNotIn('V3 SELECT',text)

    def test_explicit_backend_option_preserves_online_route(self):
        _, args = fixture_arguments(["--backend-url", "http://test", "--weight-calibration",
                                   str(PI_DIR / "hx711_calibration.json")])
        self.assertEqual(args.backend_url, "http://test")
        self.assertEqual(args.cart_model, args.online_config.model)
        self.assertEqual(args.ai_policy, 'realtime')

    def test_six_class_model_routes_to_realtime_final_not_old_v2_parser(self):
        with patch("gm65_tof_dual_online_v2.arguments", side_effect=AssertionError("online parser called")), \
             patch('gm65_tof_dual_online_v2.main',side_effect=AssertionError('old engine called')):
            common,args = entry.arguments(["--backend-url", "http://test", "--model",
                             str(PI_DIR / "models/gate_v3_5products_320.tflite")])
        self.assertIs(args.online_config,common)
        self.assertEqual(args.ai_policy,'realtime')

    def test_missing_candidate_fails_without_silent_fallback(self):
        errors = io.StringIO()
        with patch.object(Path, "is_file", return_value=False), \
             patch.object(sys, "stderr", errors), self.assertRaises(SystemExit) as stopped:
            entry.arguments([])
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("gate_v3_final_320.tflite", errors.getvalue())
        self.assertIn("No automatic model fallback", errors.getvalue())

    def test_preview_does_not_modify_capture_and_handles_stale_sample(self):
        frame = np.full((480, 640, 3), 100, np.uint8)
        packet = FramePacket(1, 10., frame)
        snapshot = (packet, 30., None)
        rows = [((20, 40, 100, 80), 0, .9)]
        image = offline.render("cart", snapshot, (packet, rows), "TRIGGER", 10.1, .5)
        self.assertEqual(image.shape, (480, 640, 3))
        self.assertTrue(np.all(frame == 100))
        image = offline.render("cart", snapshot, (packet, rows), "CLEAR", 12, .5)
        np.testing.assert_array_equal(image[40:120, 20:120], frame[40:120, 20:120])


if __name__ == "__main__":
    unittest.main()
