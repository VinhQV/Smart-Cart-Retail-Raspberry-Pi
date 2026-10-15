"""New sessions require calibrated zero; presentation logs remain short."""
from runtime_paths import PI_DIR
from collections import deque
from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from fusion_backend import AnomalyReporter, BackendClient
from fusion_console import (VietnameseConsole, diagnostic_stage, fatal_error_reason,
                            report_fatal_error)
from fusion_hardware import FramePacket
from fusion_weight import SessionZeroGuard, WeightTracker
from product_labels import CLASS_NAMES_11
from test_gm65_runner import ImmediateExecutor
from test_fast_add import BARCODE, CATALOG, LABEL
import gm65_tof_dual_online_v2 as runner


def plateau(tracker, raw, now):
    tracker.rows.clear()
    for i in range(5):
        tracker.append(raw, now - .4 + .1*i)


class ZeroGuardTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "calibration.json"
        self.path.write_text(json.dumps({"zero_offset": 100000, "calibration_factor": -100}), encoding="utf-8")
        self.guard = SessionZeroGuard(self.path)
        self.tracker = WeightTracker(-100)

    def test_fixed_zero_accepts_inclusive_ten_grams_both_directions(self):
        for weight in (-10., 0., 10.):
            self.guard.arm("new", 1.)
            plateau(self.tracker, 100000 - weight*100, 2.)
            self.assertTrue(self.guard.check(self.tracker, 2., True))
            self.assertAlmostEqual(self.guard.weight_g, weight)

    def test_outside_range_never_tares_or_changes_calibration(self):
        before = self.path.read_bytes()
        for weight in (-10.01, 10.01, 71.):
            self.guard.arm("new", 1.)
            plateau(self.tracker, 100000 - weight*100, 2.)
            self.assertFalse(self.guard.check(self.tracker, 2., True))
            self.assertEqual(self.guard.status, "not_empty")
        self.assertEqual(before, self.path.read_bytes())

    def test_old_zero_unstable_and_missing_readings_cannot_unlock(self):
        plateau(self.tracker, 100000, 1.)
        self.guard.arm("new", 1.)
        self.assertFalse(self.guard.check(self.tracker, 1.1, True))
        plateau(self.tracker, 100000, 2.)
        self.tracker.append(110000, 2.01)
        self.assertFalse(self.guard.check(self.tracker, 2.01, True))
        self.assertFalse(self.guard.check(self.tracker, 3., True))
        self.assertEqual(self.guard.status, "waiting_stable")

    def test_clear_required_and_rechecks_weight_while_waiting_for_frontend(self):
        self.guard.arm("new", 1.)
        plateau(self.tracker, 100000, 2.)
        self.assertFalse(self.guard.check(self.tracker, 2., False))
        self.assertEqual(self.guard.status, "waiting_clear")
        self.assertTrue(self.guard.check(self.tracker, 2., True))
        plateau(self.tracker, 90000, 3.)
        self.assertFalse(self.guard.check(self.tracker, 3., True))
        self.guard.arm("next", 3.)
        self.assertFalse(self.guard.check(self.tracker, 3., True))


class SessionLoopTest(unittest.TestCase):
    def simulate(self, lost_unlock=False, press_c=False):
        state = SimpleNamespace(clock=10., phase=-1, active="old")
        tracker = WeightTracker(-200.)
        plateau(tracker, -400000, state.clock)
        queue, alerts, scanner_phases, engines = deque(), [], [], []
        detector = MagicMock(names=CLASS_NAMES_11, size=416, input_info={"dtype": np.float32})
        detector.detect.side_effect = AssertionError("AI ran during zero lock or on discarded movement")
        camera = MagicMock()
        camera.snapshot.side_effect = lambda: (FramePacket(1, state.clock, np.zeros((10, 10, 3), np.uint8)), 25., None)
        camera.restarts.return_value = 0
        tof = MagicMock()
        tof.snapshot.return_value = ((8191, 8191, 8191), None)
        tof.is_clear.side_effect = lambda: state.phase != 4
        bursts = MagicMock(error=None)
        def drain():
            rows = list(queue)
            queue.clear()
            return rows
        bursts.drain.side_effect = drain
        scanner = MagicMock()
        scanner.read.side_effect = lambda now: scanner_phases.append(state.phase)
        def network(base, method, path, payload=None):
            if path == "/api/v1/sessions/active":
                return {"id": state.active}
            if path == "/api/v1/products":
                return [dict(CATALOG[BARCODE], barcode=BARCODE, active=True, vision_class=LABEL)]
            if method == "GET" and path.startswith("/api/v1/cart/"):
                return {"items": [], "total_quantity": 0}
            if method == "POST" and path == AnomalyReporter.PATH:
                if not payload["detected"] and lost_unlock:
                    raise TimeoutError("lost unlock acknowledgement")
                alerts.append(dict(payload))
                return {"status": "success", "data": {"hasUnscannedProduct": payload["detected"]}}
            raise AssertionError("Unexpected request: " + path)
        class Keys:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self):
                state.phase += 1
                if state.phase == 0:
                    state.active = "new"
                state.clock = 11.1 + state.phase*1.1
                plateau(tracker, -414200 if state.phase <= 3 else -400000, state.clock)
                if 3 <= state.phase <= 5:
                    queue.append(("edge", "enter", state.clock, (200, 8191, 8191)))
                if press_c and state.phase == 3:
                    return "C", state.clock
                return ("q", state.clock) if state.phase >= 8 else (None, None)
        with tempfile.TemporaryDirectory() as folder:
            with patch("sys.argv", ["v2", "--backend-url", "http://test", "--vision-only",
                                   "--gate-model", str(PI_DIR / "models/best_4.tflite")]):
                args = runner.arguments()
            args.vision_only = False
            args.state_file = Path(folder) / "pending.db"
            args.weight_calibration = Path(folder) / "calibration.json"
            args.weight_calibration.write_text(json.dumps({"zero_offset": -400000, "calibration_factor": -200}), encoding="utf-8")
            client = BackendClient(args.backend_url, args.mapping, args.state_file, request=network)
            original_coordinator = runner.FusionCoordinator
            def coordinator(*a):
                result = original_coordinator(*a)
                engines.append(result)
                return result
            output = io.StringIO()
            with ExitStack() as mocks:
                for target, value in [
                    ("arguments", lambda: args), ("BackendClient", lambda *a: client),
                    ("FusionCoordinator", coordinator), ("ThreadPoolExecutor", ImmediateExecutor),
                    ("AnomalyReporter", lambda base, executor: AnomalyReporter(base, executor, request=network)),
                    ("HX711Worker", lambda *a: SimpleNamespace(tracker=tracker, last_error=None, clock_faults=0, close=lambda: None)),
                    ("LiteRTDetector", lambda *a, **k: detector),
                    ("CameraWorker", lambda *a, **k: camera), ("ToFWorker", lambda *a, **k: tof),
                    ("BurstCollector", lambda *a, **k: bursts), ("Scanner", lambda *a: scanner),
                    ("TerminalKeys", Keys)]:
                    mocks.enter_context(patch.object(runner, target, value))
                mocks.enter_context(patch("cart_detector.ProductDetector", return_value=detector))
                mocks.enter_context(patch("time.monotonic", side_effect=lambda: state.clock))
                mocks.enter_context(patch("time.sleep"))
                mocks.enter_context(redirect_stdout(output))
                runner.main()
        return alerts, scanner_phases, engines, output.getvalue()

    def test_reset_blocks_gm65_ai_and_old_tof_until_zero_clear_and_frontend_ack(self):
        alerts, phases, engines, output = self.simulate()
        self.assertEqual([a["detected"] for a in alerts], [True, False])
        self.assertEqual(alerts[0]["code"], "pi_cart_not_empty")
        self.assertNotIn("GM65", alerts[0]["message"])
        self.assertFalse(set(phases) & {3, 4, 5, 6})
        # USB doc tren worker; main chi lay barcode khi da co event ToF.
        self.assertEqual(phases, [])
        self.assertEqual(len(engines), 2)
        self.assertIsNone(engines[-1].event)
        self.assertIn("sẵn sàng mua hàng", output)
        self.assertNotIn("Traceback", output)

    def test_lost_unlock_ack_does_not_resume_purchases(self):
        alerts, phases, engines, output = self.simulate(lost_unlock=True)
        self.assertEqual([a["detected"] for a in alerts], [True])
        self.assertFalse(set(phases) & set(range(3, 8)))
        self.assertIsNone(engines[-1].event)
        self.assertNotIn("Cân đã về 0 g ±10 g; sẵn sàng mua hàng.", output)
        self.assertIn("Chưa đồng bộ cảnh báo lên ứng dụng", output)

    def test_c_does_not_bypass_session_zero_guard(self):
        alerts, phases, engines, output = self.simulate(press_c=True)
        self.assertEqual([a["detected"] for a in alerts], [True, False])
        self.assertIn("phím C không bỏ kiểm tra này", output)
        self.assertIsNone(engines[-1].event)
        self.assertEqual(phases, [])


class ConsoleTest(unittest.TestCase):
    def test_manual_cancel_and_early_scan_show_short_vietnamese(self):
        log = VietnameseConsole(io.StringIO())
        self.assertIn("C: hủy giao dịch lỗi", log.render("s=cart; C=cancel"))
        self.assertIn("không chờ AI", log.render("EVENT abc | GM65 REMOVE SỚM | internal detail"))
        self.assertIn("chờ cân ổn định", log.render("EVENT abc | scan_buffered_for_current_event"))
        self.assertEqual(log.render("ĐIỀU KHIỂN | Đã mở khóa."), "ĐIỀU KHIỂN | Đã mở khóa.")
    def test_weight_wait_and_fallback_are_short_vietnamese_with_diagnostics_hidden(self):
        log = VietnameseConsole(io.StringIO())
        self.assertIn("Chờ số cân ổn định mới", log.render("EVENT abc | FAST ADD WAIT WEIGHT | cached proof"))
        self.assertIsNone(log.render("EVENT abc | HX711 WAIT | age=0.7 | samples=0 | clock_faults=3"))
        text = log.render("EVENT abc | ADD FALLBACK | hand_or_clipped_cart_item")
        self.assertIn("Ảnh giỏ còn tay", text)
        self.assertNotIn("hand_or_clipped_cart_item", text)

    def test_unknown_fatal_error_keeps_traceback_in_file_and_short_console(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "data" / "last_error.log"
            try:
                raise ValueError("unexpected internal diagnostic")
            except ValueError as exc:
                report_fatal_error(exc, path, output)
            saved = path.read_text(encoding="utf-8")
        self.assertIn("Traceback", saved)
        self.assertIn("ValueError: unexpected internal diagnostic", saved)
        self.assertIn("test_session_zero_console.py:", output.getvalue())
        self.assertIn("ValueError", output.getvalue())
        self.assertEqual(len(output.getvalue().splitlines()), 2)
        self.assertNotIn("unexpected internal diagnostic", output.getvalue())
        self.assertNotIn("Chưa đủ điều kiện xác nhận", output.getvalue())

    def test_model_stage_preserves_original_exception_and_translates_metadata_error(self):
        error = ValueError("Thu tu/so nhan model khac mapping san pham; can cap nhat mapping truoc")
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "last_error.log"
            try:
                with diagnostic_stage("Nạp model CAM2 (gate_v5_candidate.tflite)"):
                    raise error
            except ValueError as exc:
                self.assertIs(exc, error)
                report_fatal_error(exc, path, output)
            self.assertIn(str(error), path.read_text(encoding="utf-8"))
        self.assertIn("Nạp model CAM2", output.getvalue())
        self.assertIn("Thứ tự hoặc số nhãn model không khớp", output.getvalue())

    def test_cannot_write_diagnostic_does_not_mask_original_error(self):
        output = io.StringIO()
        with patch.object(Path, "write_text", side_effect=PermissionError("read only")):
            report_fatal_error(ValueError("Model TFLite thieu metadata"), Path(tempfile.gettempdir()) / "last_error.log", output)
        self.assertIn("Model thiếu thông tin nhãn", output.getvalue())
        self.assertIn("Không lưu được tệp lỗi", output.getvalue())
        self.assertIn("--technical-log", output.getvalue())

    def test_file_and_dependency_errors_identify_missing_asset(self):
        self.assertIn("model.tflite", fatal_error_reason(FileNotFoundError(2, "absent", "/tmp/model.tflite")))
        self.assertIn("ai_edge_litert", fatal_error_reason(ModuleNotFoundError("missing", name="ai_edge_litert")))
        self.assertIn("Không có quyền", fatal_error_reason(PermissionError("denied")))

    def test_entrypoint_preserves_full_exception_in_technical_mode(self):
        error = ValueError("model failure")
        with patch.object(runner, "main", side_effect=error), \
                patch.object(runner, "report_fatal_error") as report, \
                patch("sys.argv", ["v2", "--technical-log"]):
            with self.assertRaises(ValueError) as caught:
                runner.run()
        self.assertIs(caught.exception, error)
        report.assert_not_called()

    def test_default_entrypoint_reports_actual_exception_and_exits_with_failure(self):
        error = RuntimeError("Gate model class order differs from cart model")
        with patch.object(runner, "main", side_effect=error), \
                patch.object(runner, "report_fatal_error") as report, \
                patch("sys.argv", ["v2"]):
            with self.assertRaises(SystemExit) as caught:
                runner.run()
        self.assertEqual(caught.exception.code, 1)
        report.assert_called_once_with(error, PI_DIR / "data" / "last_error.log")

    def test_short_vietnamese_error_without_internal_counter_or_reason_code(self):
        stream = io.StringIO()
        log = VietnameseConsole(stream)
        log.write("EVENT abc | CẢNH BÁO: multiple_or_conflicting_items | chi tiết: Counter({'coca': -1}); giỏ không đổi\n")
        self.assertIn("Hai camera nhận diện mâu thuẫn", stream.getvalue())
        self.assertNotIn("Counter", stream.getvalue())
        self.assertNotIn("multiple_or_conflicting_items", stream.getvalue())
        self.assertEqual(len(stream.getvalue().splitlines()), 1)

    def test_diagnostics_are_suppressed_but_confirmation_and_latency_remain(self):
        log = VietnameseConsole(io.StringIO())
        self.assertIsNone(log.render("EVENT abc | CAM2 BUFFER | saved 96 frames | AI cached/new 12/6"))
        self.assertIsNone(log.render("EVENT abc | FAST ADD RETRY | after_frame_not_cached_or_stale"))
        self.assertIn("ĐÃ THÊM: Poca", log.render("XÁC NHẬN | ĐÃ THÊM: Poca | giỏ: Poca x1"))
        self.assertIsNone(log.render("EVENT abc | ADD LATENCY | CLEAR->decision 1.200s"))
        self.assertIn("xác nhận 2.100 giây", log.render("EVENT abc | ADD LATENCY | CLEAR->decision 1.200s | CLEAR->backend 2.100s | AI0 7"))

    def test_geometry_message_identifies_product_in_short_vietnamese(self):
        log = VietnameseConsole(io.StringIO())
        line = log.render("EVENT abc | CAM0 GEOMETRY | Món sát mép ảnh trước: Muối; ảnh sau: Poca")
        self.assertIn("ẢNH | Món sát mép ảnh trước: Muối; ảnh sau: Poca", line)
        self.assertNotIn("GEOMETRY", line)

    def test_partial_writes_and_repeated_lock_are_one_complete_line(self):
        stream = io.StringIO()
        log = VietnameseConsole(stream)
        line = "EVENT abc | GM65 LOCK | waiting stable scale - LOCKED"
        log.write(line[:20])
        log.write(line[20:] + "\n")
        log.write(line + "\n")
        self.assertEqual(len(stream.getvalue().splitlines()), 1)
        self.assertIn("Chờ cân ổn định", stream.getvalue())
