"""Exercise the actual V2 main loop with camera/ToF/scanner simulation."""
from runtime_paths import PI_DIR

from concurrent.futures import Future
from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from fusion_backend import AnomalyReporter, BackendClient
from collections import Counter
from fusion_core import FusionCoordinator, GateObservation
from fusion_hardware import FramePacket
from product_labels import CLASS_NAMES_11
import gm65_tof_dual_online_v2 as runner
from test_gm65_placement import BARCODE, pending, plateau


class ImmediateExecutor:
    def __init__(self, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def submit(self, function, *args):
        future = Future()
        try:
            future.set_result(function(*args))
        except Exception as exc:
            future.set_exception(exc)
        return future


class RunnerLockTest(unittest.TestCase):
    def simulate(self, change_session=False, lose_camera=False,
                 expected_weight=90., refresh_catalog=False, rejected=False,
                 lost_ack=False, reenter_after_ack=False, ctrl_c=False,
                 cancel_phase=None, unlock_failure=False, cancel_tof_block=False,
                 camera_conflict=False, inference_runtime=None):
        engine, tracker, _, before, after = pending()
        engine.policy = replace(engine.policy, require_product_weight=True)
        engine.catalog[BARCODE] = dict(engine.catalog[BARCODE],
            expected_weight_g=expected_weight, weight_tolerance_g=5.)
        if camera_conflict:
            engine.event.state = "observing"
            engine.event.pending_scan = None
            engine.gate_observation(GateObservation(10.1, "sua Vina", .95, True))
            engine.gate_batch_processed("clear", 10.3)
            engine.basket_observation(Counter({"giay uot": 1}), 10.7)
            self.assertIsNone(engine.tick(23.))
            self.assertEqual(engine.event.pending_scan,
                             ("add", None, "multiple_or_conflicting_items"))
        state = SimpleNamespace(phase=-1, clock=23.5, active="frontend-1")
        posts = []
        self.alerts = []
        self.session_posts = []
        all_engines = []
        camera = MagicMock()

        def snapshot():
            if lose_camera and state.phase >= 1:
                return None, 0., "camera disconnected"
            return FramePacket(1, state.clock, np.zeros((10, 10, 3), dtype=np.uint8)), 25., None

        camera.snapshot.side_effect = snapshot
        camera.restarts.return_value = 0
        tof = MagicMock()
        tof.snapshot.return_value = ((8191, 8191, 8191), None)
        tof.is_clear.return_value = True
        bursts = MagicMock()
        bursts.error = None
        bursts.drain.return_value = []
        detector = MagicMock()
        detector.names, detector.size = CLASS_NAMES_11, 416
        detector.input_info = {"dtype": np.float32}
        if inference_runtime is not None:
            inference_runtime.start.return_value = (detector, detector)
            inference_runtime.drain.return_value = []
        detector.detect.side_effect = AssertionError("AI must not run while waiting for GM65")

        def network(base, method, path, payload=None):
            if method == "POST" and path == "/api/v1/sessions/frontend-1/complete":
                self.session_posts.append(path)
                return {"id": "frontend-1", "status": "completed"}
            if method == "POST" and path == "/api/v1/sessions":
                self.session_posts.append(path)
                state.active = "frontend-2"
                return {"id": state.active, "status": "active"}
            if method == "POST" and path == "/api/iot/set-weight-anomaly":
                self.alerts.append((state.phase, dict(payload), len(posts)))
                if unlock_failure and not payload["detected"]:
                    raise TimeoutError("lost unlock acknowledgement")
                return {"status": "success", "data": {
                    "hasUnscannedProduct": payload["detected"]}}
            if path == "/api/v1/sessions/active":
                return {"id": state.active}
            if path == "/api/v1/products":
                return [{"barcode": BARCODE, "name": "Puri", "active": True,
                         "vision_class": "giay uot",
                         "expected_weight_g": (90. if refresh_catalog and state.phase >= 1
                                                else expected_weight),
                         "weight_tolerance_g": 5. if expected_weight is not None else None}]
            if method == "GET" and path.startswith("/api/v1/cart/"):
                return {"items": [], "total_quantity": 0}
            if method == "POST" and path == "/api/v1/cart/decisions":
                posts.append((state.phase, dict(payload)))
                if lost_ack:
                    raise TimeoutError("lost cart acknowledgement")
                if reenter_after_ack:
                    tof.is_clear.return_value = False
                return {"decision": "rejected" if rejected else "accepted",
                        "client_event_id": payload["client_event_id"],
                        "cart": {"items": [{"barcode": BARCODE, "quantity": 1, "name": "Puri"}],
                                 "total_quantity": 1}}
            raise AssertionError((method, path))

        def coordinator(catalog, policy):
            result = engine if not all_engines else FusionCoordinator(catalog, policy)
            all_engines.append(result)
            return result

        class Keys:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def read(self):
                state.phase += 1
                if state.phase == cancel_phase:
                    if cancel_tof_block:
                        tof.is_clear.return_value = False
                    return "C", state.clock
                if ctrl_c and state.phase == 1:
                    raise KeyboardInterrupt()
                if state.phase == 1:
                    plateau(tracker, before, 25.6 if refresh_catalog else 23.6)
                    state.clock = 26. if refresh_catalog else 24.
                elif state.phase == 2:
                    self_test.assertFalse(posts)  # Not posted before barcode.
                    plateau(tracker, before, 26.2 if refresh_catalog else 24.2)
                    state.clock = 26.6 if refresh_catalog else 24.6
                elif state.phase == 3:
                    self_test.assertFalse(posts)  # Barcode read but product still outside.
                    plateau(tracker, after, 27. if refresh_catalog else 25.)
                    state.clock = 27.4 if refresh_catalog else 25.4
                    if change_session:
                        state.active = "frontend-2"
                elif state.phase >= 4:
                    return "q", state.clock
                return None, None

        self_test = self
        scanner = MagicMock()
        scanner.read.side_effect = lambda now: BARCODE if state.phase == 2 else None
        with tempfile.TemporaryDirectory() as folder:
            # Use the real CLI defaults; models/GPIO are simulated, not loaded.
            with patch("sys.argv", ["v2", "--backend-url", "http://test", "--vision-only", "--technical-log",
                                   "--gate-model", str(runner.HERE / "models/best_4.tflite"),
                                   "--serial-add-ai", "--no-adaptive-gate"]):
                args = runner.arguments()
            args.vision_only = False
            args.weight_calibration = runner.HERE / "hx711_calibration.json"
            if refresh_catalog:
                args.catalog_refresh_seconds = 1.
            args.state_file = Path(folder) / "pending.db"
            client = BackendClient(args.backend_url, args.mapping, args.state_file, request=network)
            output = io.StringIO()
            with ExitStack() as mocks:
                for target, value in [
                    ("arguments", lambda: args), ("BackendClient", lambda *a: client),
                    ("AnomalyReporter", lambda base, executor: AnomalyReporter(
                        base, executor, request=network)),
                    ("FusionCoordinator", coordinator), ("ThreadPoolExecutor", ImmediateExecutor),
                    ("HX711Worker", lambda *a: SimpleNamespace(tracker=tracker, last_error=None,
                                                             clock_faults=0, close=lambda: None)),
                    ("LiteRTDetector", lambda *a, **kw: detector),
                    ("CameraWorker", lambda *a, **kw: camera),
                    ("ToFWorker", lambda *a, **kw: tof),
                    ("BurstCollector", lambda *a, **kw: bursts),
                    ("Scanner", lambda *a: scanner), ("TerminalKeys", Keys),
                ]:
                    mocks.enter_context(patch.object(runner, target, value))
                mocks.enter_context(patch("cart_detector.ProductDetector",
                                          return_value=detector))
                mocks.enter_context(patch("time.sleep"))
                mocks.enter_context(patch("time.monotonic", side_effect=lambda: state.clock))
                mocks.enter_context(redirect_stdout(output))
                runner.main(inference_runtime=inference_runtime)
            return posts, output.getvalue(), all_engines

    def test_actual_loop_only_posts_after_scanned_product_is_returned(self):
        posts, output, _ = self.simulate()
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][0], 3)
        self.assertEqual(posts[0][1]["session_id"], "frontend-1")
        self.assertEqual(posts[0][1]["verification_mode"], "barcode_only")
        self.assertEqual(posts[0][1]["delta_weight_g"], 90.)
        self.assertIn("GM65 WEIGHT OK", output)
        self.assertIn("GM65 UNLOCK", output)

    def test_shared_runtime_preserves_barcode_scale_and_backend_ack(self):
        runtime = MagicMock()
        posts, output, _ = self.simulate(inference_runtime=runtime, camera_conflict=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1]["verification_mode"], "barcode_only")
        self.assertEqual(posts[0][1]["delta_weight_g"], 90.)
        self.assertIn("GM65 UNLOCK", output)
        runtime.start.assert_called_once()
        runtime.bind.assert_called_once()
        self.assertTrue(runtime.drain.called)
        self.assertTrue(runtime.close.called)

    def test_camera_conflict_turns_on_popup_and_posts_only_after_scan_and_return(self):
        posts, output, _ = self.simulate(camera_conflict=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1]["verification_mode"], "barcode_only")
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True, False])
        self.assertEqual(self.alerts[0][2], 0)
        self.assertEqual(self.alerts[-1][2], 1)
        self.assertIn("GM65 LOCK | waiting GM65 - LOCKED", output)
        self.assertIn("multiple_or_conflicting_items", output)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True, False])
        self.assertEqual(self.alerts[-1][0], 3)
        self.assertEqual(self.alerts[-1][2], 1)  # ACK precedes popup unlock.

    def test_camera_disconnect_does_not_cancel_scan_or_bypass_scale(self):
        posts, output, _ = self.simulate(lose_camera=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][0], 3)
        self.assertIn("GM65 WEIGHT OK", output)

    def test_wrong_sql_weight_keeps_actual_loop_locked_without_post(self):
        posts, output, engines = self.simulate(expected_weight=200.)
        self.assertFalse(posts)
        self.assertTrue(engines[0].scan_locked)
        self.assertIn("SQL WEIGHT REJECT", output)
        self.assertIn("weight_out_of_tolerance", output)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True])

    def test_missing_sql_weight_cannot_commit_after_valid_barcode(self):
        posts, output, engines = self.simulate(expected_weight=None)
        self.assertFalse(posts)
        self.assertTrue(engines[0].scan_locked)
        self.assertIn("product_weight_missing", output)

    def test_background_catalog_refresh_reaches_gm65_without_resetting_event(self):
        posts, output, engines = self.simulate(expected_weight=200., refresh_catalog=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1]["delta_weight_g"], 90.)
        self.assertEqual(len(engines), 1)
        self.assertEqual(engines[0].catalog[BARCODE]["expected_weight_g"], 90.)
        self.assertIn("CATALOG UPDATED", output)

    def test_frontend_changes_before_post_cancel_old_event_without_transferring_it(self):
        posts, output, engines = self.simulate(change_session=True)
        self.assertFalse(posts)
        self.assertIn("SESSION CHANGED | frontend frontend-2", output)
        self.assertEqual(len(engines), 2)
        self.assertIsNone(engines[1].event)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True, True])
        self.assertEqual(self.alerts[-1][1]["code"], "pi_cart_not_empty")
        self.assertIn("clear previous Pi alert queued", output)

    def test_server_rejection_keeps_popup_and_local_gm65_lock(self):
        posts, output, engines = self.simulate(rejected=True)
        self.assertEqual(len(posts), 1)
        self.assertTrue(engines[0].scan_locked)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True])
        self.assertNotIn("GM65 UNLOCK", output)

    def test_lost_cart_ack_keeps_popup_even_after_valid_scan_and_placement(self):
        posts, output, engines = self.simulate(lost_ack=True)
        self.assertTrue(posts)
        self.assertTrue(engines[0].scan_locked)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True])
        self.assertNotIn("GM65 UNLOCK", output)

    def test_ack_with_tof_reentry_does_not_clear_popup_yet(self):
        posts, output, _ = self.simulate(reenter_after_ack=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True])
        self.assertNotIn("GM65 UNLOCK", output)

    def test_ctrl_c_during_gm65_hold_resets_cart_and_clears_popup(self):
        posts, output, _ = self.simulate(ctrl_c=True)
        self.assertFalse(posts)  # Cancelled physical event is not added to new cart.
        self.assertEqual(self.session_posts, ["/api/v1/sessions/frontend-1/complete",
                                             "/api/v1/sessions"])
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True, False])
        self.assertIn("CTRL+C RESET OK | session frontend-2", output)

    def test_q_preserves_session_and_unresolved_gm65_warning(self):
        self.simulate(expected_weight=200.)
        self.assertFalse(self.session_posts)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True])

    def test_c_cancels_unsubmitted_gm65_and_clears_popup_without_cart_reset(self):
        posts, output, engines = self.simulate(cancel_phase=1)
        self.assertFalse(posts)
        self.assertIsNone(engines[0].event)
        self.assertFalse(self.session_posts)
        self.assertEqual([a[1]["detected"] for a in self.alerts], [True, False])
        self.assertIn("giữ nguyên giỏ", output)
        self.assertIn("Đã mở khóa; sẵn sàng nhận giao dịch mới", output)

    def test_c_cannot_discard_a_post_with_lost_ack(self):
        posts, output, engines = self.simulate(cancel_phase=4, lost_ack=True)
        self.assertTrue(posts)
        self.assertTrue(engines[0].scan_locked)
        self.assertIn("giao dịch đã gửi đang chờ máy chủ", output)
        self.assertNotIn("Đã hủy giao dịch", output)

    def test_c_waits_for_frontend_ack_and_tof_clear_before_resume(self):
        for options in ({"unlock_failure": True}, {"cancel_tof_block": True}):
            with self.subTest(options=options):
                posts, output, engines = self.simulate(cancel_phase=1, **options)
                self.assertFalse(posts)
                self.assertIsNone(engines[0].event)
                self.assertIn("Đã hủy giao dịch", output)
                self.assertNotIn("Đã mở khóa; sẵn sàng nhận giao dịch mới", output)


if __name__ == "__main__":
    unittest.main()
