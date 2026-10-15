"""Kiem GM65 va nhan sau khi tach dependency cu khoi firmware."""
from runtime_paths import PI_DIR
import contextlib
import io
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from gm65_scanner import Scanner, find_gm65_port
from product_labels import CLASS_NAMES_10, CLASS_NAMES_11, HAND_LABEL


class RuntimeModuleTest(unittest.TestCase):
    def test_labels_match_model_mapping_and_do_not_import_legacy_engines(self):
        import json
        labels = set(json.loads((PI_DIR/'ai_10products_mapping.json').read_text())['barcode_to_model_class'].values())
        self.assertEqual(labels,set(CLASS_NAMES_10))
        self.assertEqual(CLASS_NAMES_11,CLASS_NAMES_10+[HAND_LABEL])
        self.assertEqual(HAND_LABEL,'tay')
        for name in ('ai_first_engine','ai_only_dual_engine','gm65_ai_hand_flow','gm65_backend'):
            self.assertNotIn(name,sys.modules)

    def test_scanner_preserves_valid_barcode_dedupe_and_reset(self):
        device = MagicMock()
        device.readline.side_effect = [b'8936040077271\r\n',b'8936040077271\r\n',
                                      b'https://invalid\r\n',b'8936040077271\r\n']
        serial = SimpleNamespace(Serial=MagicMock(return_value=device))
        scanner = Scanner(SimpleNamespace(port='/fake',baud=9600,dedupe_seconds=2.))
        with patch.dict(sys.modules,{'serial':serial}), patch('gm65_scanner.find_gm65_port',return_value='/fake'), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scanner.read(1.),'8936040077271')
            self.assertIsNone(scanner.read(1.2))
            self.assertIsNone(scanner.read(1.3))
            scanner.begin_transaction()
            self.assertEqual(scanner.read(1.4),'8936040077271')
            scanner.close()
        device.close.assert_called_once()

    def test_port_finder_prefers_explicit_path_then_usbkey(self):
        with patch('gm65_scanner.glob.glob',side_effect=lambda pattern: ['/dev/serial/by-id/USBKey'] if 'USBKey' in pattern else []), patch('gm65_scanner.os.path.exists',return_value=True):
            self.assertEqual(find_gm65_port('/preferred'),'/preferred')
            self.assertEqual(find_gm65_port(''),'/dev/serial/by-id/USBKey')

    def test_missing_scanner_retries_without_creating_a_cart_transaction(self):
        serial = SimpleNamespace(Serial=MagicMock())
        scanner = Scanner(SimpleNamespace(port='/fake',baud=9600,dedupe_seconds=2.))
        with patch.dict(sys.modules,{'serial':serial}), patch('gm65_scanner.find_gm65_port',side_effect=FileNotFoundError()), contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(scanner.read(10.))
            self.assertIsNone(scanner.read(11.))
            self.assertEqual(scanner.next_connect,13.)
        serial.Serial.assert_not_called()

    def test_scanner_usb_worker_does_not_block_ai_and_preserves_receive_time(self):
        scanner = Scanner(SimpleNamespace(port='/fake', baud=9600, dedupe_seconds=2.))
        reading, release = threading.Event(), threading.Event()
        def usb_read(now):
            reading.set()
            release.wait(1.)
            scanner.halt.set()
            return '8936040077271'
        try:
            with patch.object(scanner, '_read_sync', side_effect=usb_read):
                scanner.start()
                self.assertTrue(reading.wait(1.))
                self.assertIsNone(scanner.read(time.monotonic()))
                release.set()
                scanner.thread.join(timeout=1.)
                self.assertFalse(scanner.thread.is_alive())
                stamp = time.monotonic()
                self.assertEqual(scanner.read(stamp), '8936040077271')
                self.assertLessEqual(scanner.last_read_stamp, stamp)
                self.assertIsNone(scanner.read(stamp))
        finally:
            release.set()
            scanner.close()

    def test_async_scan_future_timestamp_is_retained_and_reset_drops_old_epoch(self):
        scanner = Scanner(SimpleNamespace(port='/fake', baud=9600, dedupe_seconds=2.))
        scanner.thread = MagicMock()  # Read queued data, never access USB in main.
        scanner.lines.append(('8936040077271', 10.01, scanner.epoch))
        self.assertIsNone(scanner.read(10.))
        self.assertEqual(scanner.read(10.02), '8936040077271')
        scanner.lines.append(('8936040077271', 10.03, scanner.epoch))
        scanner.begin_transaction()
        self.assertIsNone(scanner.read(10.04))
        scanner.close()


if __name__ == '__main__':
    unittest.main()
