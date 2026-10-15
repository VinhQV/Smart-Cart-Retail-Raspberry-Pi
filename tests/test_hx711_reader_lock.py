from runtime_paths import PI_DIR
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fusion_weight import HX711Worker


class ReaderLockTest(unittest.TestCase):
    def fixtures(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "calibration.json"
        path.write_text(json.dumps(dict(dt_pin=23,sck_pin=24,calibration_factor=-200.,zero_offset=-400000)))
        gpio = MagicMock(BCM=11, IN=0, OUT=1, LOW=0)
        fcntl = MagicMock(LOCK_EX=2, LOCK_NB=4)
        return path, gpio, fcntl

    def test_lock_is_released_after_normal_close(self):
        path, gpio, fcntl = self.fixtures()
        with patch("fusion_weight.os", SimpleNamespace(name="posix",getpid=lambda:1234)), \
             patch.dict("sys.modules", {"fcntl":fcntl, "RPi":SimpleNamespace(GPIO=gpio), "RPi.GPIO":gpio}):
            worker = HX711Worker(path, start_thread=False)
        lock = worker.gpio_lock
        self.assertFalse(lock.closed)
        self.assertEqual(path.with_name(".hx711_bcm23_bcm24.lock").read_text(), "1234")
        worker.close()
        self.assertTrue(lock.closed)

    def test_second_reader_fails_before_any_gpio_setup(self):
        path, gpio, fcntl = self.fixtures()
        path.with_name(".hx711_bcm23_bcm24.lock").write_text("5678")
        fcntl.flock.side_effect = BlockingIOError()
        with patch("fusion_weight.os", SimpleNamespace(name="posix",getpid=lambda:1234)), \
             patch.dict("sys.modules", {"fcntl":fcntl, "RPi":SimpleNamespace(GPIO=gpio), "RPi.GPIO":gpio}):
            with self.assertRaisesRegex(RuntimeError, "pid 5678"):
                HX711Worker(path, start_thread=False)
        gpio.setup.assert_not_called()

    def test_gpio_init_failure_releases_lock(self):
        path, gpio, fcntl = self.fixtures()
        gpio.setup.side_effect = RuntimeError("GPIO fixture failure")
        worker = HX711Worker.__new__(HX711Worker)
        with patch("fusion_weight.os", SimpleNamespace(name="posix",getpid=lambda:1234)), \
             patch.dict("sys.modules", {"fcntl":fcntl, "RPi":SimpleNamespace(GPIO=gpio), "RPi.GPIO":gpio}):
            with self.assertRaisesRegex(RuntimeError, "GPIO fixture failure"):
                worker.__init__(path,start_thread=False)
        self.assertTrue(worker.gpio_lock.closed)


if __name__ == '__main__':
    unittest.main()
