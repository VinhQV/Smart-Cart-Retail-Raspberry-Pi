"""Guard firmware catalog writes and identify weights arriving from GET products."""
from runtime_paths import PI_DIR
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest

from fusion_backend import BackendClient
from test_fusion_backend import BARCODE, FakeBackend


class CatalogReadOnlyTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.calls = []
        self.fake = FakeBackend()
        self.weight = 100.
        self.client = BackendClient("http://test", PI_DIR / "ai_10products_mapping.json",
                                    Path(self.folder.name) / "state.db", request=self.network)
        self.addCleanup(self.client.close)

    def network(self, base, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == "GET" and path == "/api/v1/products":
            return [{"barcode": BARCODE, "name": "Puri", "vision_class": "giay uot",
                     "expected_weight_g": self.weight, "weight_tolerance_g": 5.,
                     "updated_at_ms": 123456789}]
        return self.fake(base, method, path, payload)

    def test_catalog_writes_are_blocked_before_any_network_call(self):
        for method in ("PUT", "PATCH", "DELETE", "POST"):
            for path in ("/api/v1/products", "/api/v1/products/sku",
                         "/api/v1/products/sku/?test=1"):
                with self.subTest(method=method, path=path):
                    with self.assertRaisesRegex(RuntimeError, "read-only"):
                        self.client.request("http://test", method, path, {"expected_weight_g": 2})
        self.assertFalse(self.calls)

    def test_sql_standard_weights_cannot_be_submitted_as_cart_decision(self):
        with self.assertRaisesRegex(RuntimeError, "standard weights"):
            self.client.request("http://test", "POST", "/api/v1/cart/decisions",
                                {"delta_weight_g": 100., "expected_weight_g": 100.})
        self.assertFalse(self.calls)

    def test_server_change_is_logged_without_writing_or_overriding_catalog(self):
        self.client.connect()
        self.weight = 63.
        output = io.StringIO()
        with redirect_stdout(output):
            result = self.client.fetch_catalog()
        self.assertEqual(result[BARCODE]["expected_weight_g"], 63.)
        self.assertEqual(self.client.catalog[BARCODE]["expected_weight_g"], 100.)
        self.assertIn("expected_weight_g 100.0 -> 63.0", output.getvalue())
        self.assertIn("source=GET products", output.getvalue())
        self.assertIn("server_updated_at_ms 123456789", output.getvalue())
        self.assertTrue(all(method == "GET" for method, _, _ in self.calls))


if __name__ == "__main__":
    unittest.main()
