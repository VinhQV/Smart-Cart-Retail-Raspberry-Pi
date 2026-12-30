"""Single-sensor test entry must keep real fresh ENTER/CLEAR and faults."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for folder in ('pi', 'v3', 'tools'):
    sys.path.insert(0, str(ROOT / folder))
from run_v3_one_tof_test import single_worker_factory
from fast_tof import FastToFWorker


class Sensor:
    def __init__(self):
        self.data_ready = False
        self.value = 8191

    def start_continuous(self):
        pass

    @property
    def range(self):
        if not self.data_ready:
            raise AssertionError('Must not read a stale measurement')
        self.data_ready = False
        return self.value


class OneToFTest(unittest.TestCase):
    def worker(self):
        sensor, bus = Sensor(), MagicMock()
        driver = MagicMock(return_value=sensor)
        modules = {
            'board': SimpleNamespace(SCL=3, SDA=2),
            'adafruit_bitbangio': SimpleNamespace(I2C=MagicMock(return_value=bus)),
            'adafruit_vl53l0x': SimpleNamespace(VL53L0X=driver),
        }
        with patch.dict(sys.modules, modules), \
             patch('fusion_hardware.threading.Thread') as thread, \
             patch('fast_tof.time.monotonic', return_value=10.):
            thread.return_value.is_alive.return_value = False
            worker = single_worker_factory(FastToFWorker)(
                500, 5, .01, (17, 27, 22), 'continuous', 20000, hits=2)
        driver.assert_called_once_with(bus, io_timeout_s=5.)
        self.assertEqual(worker.xshut_pins, [])
        self.assertEqual(len(worker.sensors), 1)
        self.addCleanup(worker.close)
        return worker, sensor

    def sample(self, worker, sensor, value, stamp):
        sensor.value, sensor.data_ready = value, True
        with patch('fast_tof.time.monotonic', return_value=stamp):
            ranges = worker._read_ranges()
        return worker.gate.update(ranges, stamp)

    def test_real_single_sensor_requires_two_hits_and_five_fresh_clear(self):
        worker, sensor = self.worker()
        self.assertIsNone(self.sample(worker, sensor, 250, 10.02))
        self.assertEqual(self.sample(worker, sensor, 230, 10.04), 'enter')
        self.assertEqual(worker.gate.last_enter_raw_at, 10.02)
        for n in range(4):
            self.assertIsNone(self.sample(worker, sensor, 8191, 10.06+n*.02))
        self.assertEqual(self.sample(worker, sensor, 8191, 10.14), 'clear')

    def test_single_sensor_stall_remains_a_fault(self):
        worker, sensor = self.worker()
        with patch('fast_tof.time.monotonic', return_value=10.6):
            with self.assertRaisesRegex(RuntimeError, 'no fresh range'):
                worker._read_ranges()

    def test_legacy_mode_cannot_accidentally_initialize_three_sensors(self):
        driver = MagicMock()
        with self.assertRaises(ValueError):
            single_worker_factory(driver)(500, 5, .01, (17, 27, 22), 'legacy', 20000)
        driver.assert_not_called()


if __name__ == '__main__':
    unittest.main()
