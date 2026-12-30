"""Patch install must preserve device state and roll back failed verification."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('realtime_installer', ROOT/'tools/install_v3_realtime_fix.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallTest(unittest.TestCase):
    def fixture(self, failing=False):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        package, target = Path(folder.name)/'package', Path(folder.name)/'target'
        payload = package/'payload'; (payload/'v3').mkdir(parents=True)
        (payload/'tools').mkdir()
        (target/'v3').mkdir(parents=True); (target/'pi').mkdir()
        (target/'v3/offline.py').write_bytes(b'old = True\n')
        (target/'pi/hx711_calibration.json').write_bytes(b'device-specific calibration')
        (target/'pi/model.tflite').write_bytes(b'model stays identical')
        (payload/'v3/offline.py').write_bytes(b'new = True\n')
        (payload/'tools/verify_v3_realtime_fix.py').write_bytes(b'raise SystemExit(1)\n' if failing else b'print("verified")\n')
        hashfile = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        release = {'build': 'test', 'sha256': {'pi/model.tflite': hashfile(target/'pi/model.tflite')}}
        (payload/'V3_REALTIME_FIX_MANIFEST.json').write_text(json.dumps(release), encoding='utf-8')
        manifest = {'sha256': {p.relative_to(payload).as_posix(): hashfile(p) for p in payload.rglob('*') if p.is_file()}}
        (package/'PATCH_MANIFEST.json').write_text(json.dumps(manifest), encoding='utf-8')
        return package, target

    def test_install_backs_up_original_without_touching_model_or_calibration(self):
        package, target = self.fixture()
        with patch.object(installer, 'running_v3', return_value=[]):
            backup = installer.install(package, target)
        self.assertEqual((target/'v3/offline.py').read_bytes(), b'new = True\n')
        self.assertEqual((target/'pi/hx711_calibration.json').read_bytes(), b'device-specific calibration')
        self.assertEqual((target/'pi/model.tflite').read_bytes(), b'model stays identical')
        with zipfile.ZipFile(backup) as z:
            self.assertEqual(z.read('v3/offline.py'), b'old = True\n')
            self.assertIn('tools/verify_v3_realtime_fix.py', json.loads(z.read('ROLLBACK_INFO.json'))['new_files'])

    def test_verification_failure_restores_original_and_removes_new_files(self):
        package, target = self.fixture(failing=True)
        with patch.object(installer, 'running_v3', return_value=[]):
            with self.assertRaises(Exception):
                installer.install(package, target)
        self.assertEqual((target/'v3/offline.py').read_bytes(), b'old = True\n')
        self.assertFalse((target/'tools/verify_v3_realtime_fix.py').exists())

    def test_tamper_or_wrong_base_fails_before_any_mutation(self):
        for tamper_payload in (True, False):
            package, target = self.fixture()
            path = package/'payload/v3/offline.py' if tamper_payload else target/'pi/model.tflite'
            path.write_bytes(b'changed')
            with patch.object(installer, 'running_v3', return_value=[]):
                with self.assertRaises(ValueError):
                    installer.install(package, target)
            self.assertEqual((target/'v3/offline.py').read_bytes(), b'old = True\n')
            self.assertFalse((target/'backups').exists())

    def test_running_v3_and_path_escape_are_rejected(self):
        package, target = self.fixture()
        with patch.object(installer, 'running_v3', return_value=['123']):
            with self.assertRaisesRegex(ValueError, 'Stop V3'):
                installer.install(package, target)
        with self.assertRaises(ValueError):
            installer.safe_path(target, '../outside')


if __name__ == '__main__':
    unittest.main()
