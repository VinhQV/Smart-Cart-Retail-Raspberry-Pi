"""Manual tare must preserve the scale factor and refuse unstable samples."""
from runtime_paths import PI_DIR
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from fusion_weight import WeightReading, SessionZeroGuard

spec = importlib.util.spec_from_file_location("tare_hx711", PI_DIR.parent / "tools/tare_hx711.py")
tare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tare)


class TareTest(unittest.TestCase):
    def test_stable_samples_shift_zero_without_changing_weight_gain(self):
        original = dict(zero_offset=-399105, calibration_factor=-208.674, dt_pin=23, sck_pin=24)
        raw = original["zero_offset"] + 19.2 * original["calibration_factor"]
        rows = [WeightReading(8.05 + i * .1, raw + (i % 3)) for i in range(20)]
        zero = tare.stable_zero(rows, 10., original["calibration_factor"])
        self.assertIsNotNone(zero)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calibration.json"
            path.write_text(json.dumps(original), encoding="utf-8")
            backup = tare.save_zero(path, original, zero)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), original)
            self.assertEqual(saved, dict(original, zero_offset=zero))
            self.assertEqual(SessionZeroGuard(path).offset, zero)
            self.assertAlmostEqual((zero + 39.1 * saved["calibration_factor"] - saved["zero_offset"])
                                   / saved["calibration_factor"], 39.1)

    def test_unstable_stale_short_or_gapped_samples_cannot_tare(self):
        rows = [WeightReading(8.05 + i * .1, -403000) for i in range(20)]
        for invalid in (rows[:5], rows[:-4], rows[:5] + rows[10:],
                        rows[:-1] + [WeightReading(9.95, -404000)], []):
            self.assertIsNone(tare.stable_zero(invalid, 10., -208.674))

    def test_changed_config_or_invalid_zero_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calibration.json"
            original = dict(zero_offset=100, calibration_factor=-200, dt_pin=23, sck_pin=24)
            path.write_text(json.dumps(original), encoding="utf-8")
            with self.assertRaises(ValueError):
                tare.save_zero(path, original, float("nan"))
            with self.assertRaises(RuntimeError):
                tare.save_zero(path, dict(original, zero_offset=200), 150)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), original)
            self.assertEqual(list(Path(folder).iterdir()), [path])
