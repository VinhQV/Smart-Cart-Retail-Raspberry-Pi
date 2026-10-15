from runtime_paths import PI_DIR
import os
import queue
import signal
import sys
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(PI_DIR.parent / "v3"))
from scale_process import ProcessScale, gpio_process
from fusion_weight import WeightTracker


def fake_sensor_process(path, stop, messages):
    messages.put(("ready", 23, 24))
    messages.put(("status", None, float('-inf'), {"clock_faults": 2}, 0))
    for i in range(8):
        messages.put(("sample", -400000, time.monotonic(), float('-inf')))
        if stop.wait(.07):
            break
    stop.wait(5)


def failed_sensor_process(path, stop, messages):
    messages.put(("fatal", "GPIO fixture startup failed"))
    messages.close()
    messages.join_thread()


def silent_sensor_process(path, stop, messages):
    stop.wait(5)


def exited_sensor_process(path, stop, messages):
    pass


def native_fixture_process(path, stop, messages):
    messages.put(("ready", 23, 24, "native"))
    stop.wait(5)


class ScaleProcessTest(unittest.TestCase):
    def test_fault_status_is_delivered_without_waiting_for_half_second_heartbeat(self):
        messages = queue.Queue()
        messages.close = lambda: None
        messages.join_thread = lambda: None
        class FakeWorker:
            def __init__(self, path, start_thread, sample_callback, status_callback):
                self.dt_pin, self.sck_pin = 23, 24
                self.tracker = WeightTracker(-200)
                self.clock_faults = 0
                self.last_error = None
                self.status = status_callback
            def _run(self):
                self.status(self)
                self.clock_faults = 1
                self.tracker.mark_discontinuity(10.4)
                self.last_error = "clock overrun"
                self.status(self)
            def close(self):
                pass
        with patch("scale_process.HX711Worker", FakeWorker), \
             patch("scale_process.time.monotonic", side_effect=[10., 10.1]):
            gpio_process("calibration", threading.Event(), messages)
        self.assertEqual(messages.get()[0], "ready")
        self.assertEqual(messages.get()[0], "status")
        fault = messages.get_nowait()
        self.assertEqual(fault[2], 10.4)
        self.assertEqual(fault[3]["clock_faults"], 1)
    def test_native_child_attaches_clock_resets_once_and_sets_affinity(self):
        messages = queue.Queue()
        messages.close = lambda: None
        messages.join_thread = lambda: None
        clock = MagicMock()
        clock.max_high_us = 2.4
        seen = []
        class FakeWorker:
            def __init__(self, path, start_thread, sample_callback, status_callback):
                self.dt_pin, self.sck_pin = 23, 24
                self.tracker = WeightTracker(-200)
                self.last_error = None
                self.adc_resets = 0
                self.status = status_callback
                seen.append(start_thread)
            def _reset_adc(self):
                self.adc_resets += 1
                self.tracker.mark_discontinuity(10.4)
            def _run(self):
                self.status(self)
            def close(self):
                self.frame_clock.close()
        with patch("scale_process.HX711Worker", FakeWorker), \
             patch("native_clock.NativeFrameClock", return_value=clock) as factory, \
             patch.object(os, "sched_setaffinity", create=True) as affinity:
            gpio_process("calibration", threading.Event(), messages, "native", 3)
        self.assertEqual(seen, [False])
        affinity.assert_called_once_with(0, {3})
        factory.assert_called_once_with(23, 24)
        clock.close.assert_called_once()
        self.assertEqual(messages.get(), ("ready", 23, 24, "native"))
        status = messages.get()
        self.assertEqual(status[2], 10.4)
        self.assertEqual(status[3]["adc_resets"], 1)
        self.assertEqual(status[3]["clock_high_max_us"], 2.4)
    def test_native_ready_message_records_backend_and_unpacks_pins(self):
        worker = ProcessScale(PI_DIR / "hx711_calibration.json", process_target=native_fixture_process)
        try:
            self.assertEqual((worker.dt_pin, worker.sck_pin), (23,24))
            self.assertEqual(worker.clock_backend, "native")
        finally:
            worker.close()
    def test_child_startup_error_is_delivered_instead_of_queue_empty(self):
        with self.assertRaisesRegex(RuntimeError, "GPIO fixture startup failed"):
            ProcessScale(PI_DIR / "hx711_calibration.json", process_target=failed_sensor_process)

    def test_child_exit_without_ready_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "exited before ready"):
            ProcessScale(PI_DIR / "hx711_calibration.json", process_target=exited_sensor_process)

    def test_live_child_timeout_is_actionable_and_stops_process(self):
        with self.assertRaisesRegex(RuntimeError, "startup timed out"):
            ProcessScale(PI_DIR / "hx711_calibration.json", process_target=silent_sensor_process,
                         startup_timeout=.5)

    def test_old_worker_api_is_detected_before_process_starts(self):
        class OldWorker:
            def __init__(self, path):
                pass
        with patch("scale_process.HX711Worker", OldWorker), \
             patch("scale_process.multiprocessing.get_context") as context, \
             self.assertRaisesRegex(RuntimeError, "outdated"):
            ProcessScale(PI_DIR / "hx711_calibration.json")
        context.assert_not_called()

    def test_real_process_ipc_preserves_fresh_timestamps_and_stable_plateau(self):
        worker = ProcessScale(PI_DIR / "hx711_calibration.json", process_target=fake_sensor_process)
        try:
            self.assertNotEqual(worker.process.pid, os.getpid())
            deadline = time.monotonic() + 3
            plateau = None
            while time.monotonic() < deadline:
                plateau = worker.tracker.current(time.monotonic())
                if plateau:
                    break
                time.sleep(.01)
            self.assertIsNotNone(plateau)
            self.assertEqual(plateau.raw, -400000)
            self.assertEqual(worker.clock_faults, 2)
        finally:
            worker.close()
        self.assertFalse(worker.process.is_alive())
        self.assertFalse(worker.receiver.is_alive())

    def test_reset_epoch_and_ipc_loss_invalidate_old_samples(self):
        worker = ProcessScale.__new__(ProcessScale)
        worker.tracker = WeightTracker(-200)
        worker.ipc_drops = 0
        worker.accept(("sample", -400000, 10., float('-inf')))
        worker.accept(("status", "clock overrun", 10.4, {"clock_faults": 1}, 0))
        self.assertEqual(worker.tracker.valid_since, 10.4)
        self.assertFalse(worker.tracker.healthy(10.2))
        worker.accept(("sample", -400000, 10.5, 10.4))
        self.assertTrue(worker.tracker.healthy(10.5))
        with patch("scale_process.time.monotonic", return_value=11.):
            worker.accept(("status", None, 10.4, {}, 1))
        self.assertEqual(worker.tracker.valid_since, 11.)
        self.assertFalse(worker.tracker.healthy(11.))

    def test_child_runs_gpio_loop_on_its_own_thread_without_starting_reader_thread(self):
        messages = queue.Queue()
        messages.close = lambda: None
        messages.join_thread = lambda: None
        stop = threading.Event()
        seen = []
        class FakeWorker:
            def __init__(self, path, start_thread, sample_callback, status_callback):
                self.dt_pin, self.sck_pin = 23, 24
                self.callback, self.status = sample_callback, status_callback
                self.tracker = WeightTracker(-200)
                self.last_error = None
                seen.append(start_thread)
            def _run(self):
                self.callback(-400000, 10., float('-inf'))
                self.status(self)
            def close(self):
                seen.append("closed")
        handler = signal.getsignal(signal.SIGINT)
        with patch("scale_process.HX711Worker", FakeWorker):
            gpio_process("calibration", stop, messages)
        self.assertEqual(signal.getsignal(signal.SIGINT), handler)
        self.assertEqual(seen, [False, "closed"])
        self.assertEqual(messages.get()[0], "ready")
        self.assertEqual(messages.get()[0], "sample")
        self.assertEqual(messages.get()[0], "status")


if __name__ == "__main__":
    unittest.main()
