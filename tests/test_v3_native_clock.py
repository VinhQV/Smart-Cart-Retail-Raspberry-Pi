from runtime_paths import PI_DIR
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(PI_DIR.parent / "v3"))
import native_clock
import scale_process
import test_weight_fusion as legacy
from fusion_weight import WeightTracker


class NativeClockTest(unittest.TestCase):
    def test_transport_error_invalidates_history_and_notifies_before_retry_sleep(self):
        worker = legacy.HX711ClockTest().worker()
        worker.tracker = WeightTracker(-200)
        worker._read_one = MagicMock(side_effect=OSError("transport lost"))
        order = []
        worker.status_callback = lambda reader: order.append("status")
        def wait(delay):
            order.append(("wait", delay))
            worker.stopping.set()
        with patch("fusion_weight.time.monotonic", return_value=10.), \
             patch.object(worker.stopping, "wait", side_effect=wait):
            worker._run()
        self.assertEqual(order, ["status", ("wait", .1)])
        self.assertEqual(worker.tracker.valid_since, 10.)
    def test_native_frame_keeps_existing_signed_calibration_and_skips_python_clock(self):
        worker = legacy.HX711ClockTest().worker()
        worker.frame_clock = MagicMock()
        worker.frame_clock.read_frame.return_value = (1 << 24)-400000
        with patch.object(worker, "_clock", side_effect=AssertionError("Python clock called")):
            self.assertEqual(worker._read_one(), -400000)
        self.assertEqual(worker.gpio.outputs, [0, 0])

    def test_native_overrun_still_resets_and_invalidates_frame(self):
        worker = legacy.HX711ClockTest().worker()
        worker.tracker = WeightTracker(-200)
        worker.frame_clock = MagicMock()
        worker.frame_clock.read_frame.side_effect = TimeoutError("native overrun")
        with patch("fusion_weight.time.sleep"), patch("fusion_weight.time.monotonic", return_value=10.):
            with self.assertRaisesRegex(TimeoutError, "native overrun"):
                worker._read_one()
        self.assertEqual(worker.clock_faults, 1)
        self.assertEqual(worker.adc_resets, 1)
        self.assertEqual(worker.tracker.valid_since, 10.4)
        self.assertEqual(worker.gpio.outputs[-1], 0)

    def test_native_saturation_is_not_filtered_into_valid_weight(self):
        for rail in (0x7fffff, 0x800000):
            worker = legacy.HX711ClockTest().worker()
            worker.tracker = WeightTracker(-200)
            worker.frame_clock = MagicMock()
            worker.frame_clock.read_frame.return_value = rail
            with patch("fusion_weight.time.monotonic", return_value=10.):
                with self.assertRaisesRegex(ValueError, "saturated"):
                    worker._read_one()
            self.assertEqual(worker.saturated_samples, 1)
            self.assertEqual(worker.tracker.valid_since, 10.)

    def test_native_not_ready_returns_no_sample(self):
        worker = legacy.HX711ClockTest().worker()
        worker.frame_clock = MagicMock()
        worker.frame_clock.read_frame.return_value = None
        self.assertIsNone(worker._read_one())

    def test_pi5_is_rejected_before_loading_mmio_library(self):
        with patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "read_text", return_value="Raspberry Pi 5 Model B\0"), \
             patch.object(native_clock.ctypes, "CDLL") as loader:
            with self.assertRaisesRegex(RuntimeError, "Pi 4 only"):
                native_clock.NativeFrameClock(23, 24)
        loader.assert_not_called()

    def test_library_is_required_without_silent_python_fallback(self):
        with patch.object(Path, "is_file", side_effect=[True, False]), \
             patch.object(Path, "read_text", return_value="Raspberry Pi 4 Model B\0"):
            with self.assertRaisesRegex(RuntimeError, "build_hx711_native.sh"):
                native_clock.NativeFrameClock(23, 24)

    def test_c_bridge_delivers_raw_bits_and_closes_once(self):
        lib = MagicMock()
        lib.hx_open.return_value = 123
        def transfer(handle, value, duration):
            value._obj.value = 0xf9e580
            duration._obj.value = 2400
            return 0
        lib.hx_read_frame.side_effect = transfer
        with patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "read_text", return_value="Raspberry Pi 4 Model B\0"), \
             patch.object(native_clock.ctypes, "CDLL", return_value=lib):
            clock = native_clock.NativeFrameClock(23, 24)
        self.assertEqual(clock.read_frame(), 0xf9e580)
        self.assertEqual(clock.max_high_us, 2.4)
        clock.close(); clock.close()
        lib.hx_close.assert_called_once_with(123)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            clock.read_frame()

    def test_reserve_cpu_before_starting_ai_and_restore_original_affinity(self):
        with patch.object(scale_process.os, "sched_getaffinity", return_value={0,1,2,3}, create=True), \
             patch.object(scale_process.os, "sched_setaffinity", create=True) as affinity:
            cpu, restore = scale_process.reserve_scale_cpu()
            self.assertEqual(cpu, 3)
            affinity.assert_called_once_with(0, {0,1,2})
            restore()
            self.assertEqual(affinity.call_args.args, (0, {0,1,2,3}))

    def test_small_cpu_allocation_is_not_restricted(self):
        with patch.object(scale_process.os, "sched_getaffinity", return_value={0,1}, create=True), \
             patch.object(scale_process.os, "sched_setaffinity", create=True) as affinity:
            cpu, restore = scale_process.reserve_scale_cpu()
            self.assertIsNone(cpu)
            restore()
            affinity.assert_not_called()


if __name__ == "__main__":
    unittest.main()
