"""Measured-weight admin writes preserve the live catalog identity and tolerance."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("measured_admin", ROOT / "tools/apply_measured_product_weights.py")
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)


class MeasuredWeightsAdminTest(unittest.TestCase):
    def setUp(self):
        self.mapping = json.loads((ROOT / "pi/ai_10products_mapping.json").read_text())["barcode_to_model_class"]
        self.weights = json.loads((ROOT / "tools/measured_product_weights.json").read_text())["weights_by_model_class"]
        self.products = [{"barcode": b, "sku": b, "name": label, "vision_class": label,
                          "price_vnd": 1234, "expected_weight_g": 1., "weight_tolerance_g": 5.,
                          "active": 1, "stock": 100} for b, label in self.mapping.items()]

    def test_transcribed_ten_weights_and_complete_mapping(self):
        self.assertEqual(len(admin.build_plan(self.products, self.weights, self.mapping)), 10)
        self.assertEqual(self.weights["CAFEG7"], 62.5)
        self.assertEqual(self.weights["sua dac"], 176.8)
        self.assertEqual(self.weights["giay uot"], 97.7)

    def test_missing_or_duplicate_barcode_aborts_before_any_write(self):
        for products in (self.products[1:], self.products + [self.products[0]]):
            with self.assertRaises(ValueError):
                admin.build_plan(products, self.weights, self.mapping)

    def test_apply_creates_backup_and_preserves_other_fields(self):
        products = copy.deepcopy(self.products)
        products[0]["expected_weight_g"] = self.weights[self.mapping[products[0]["barcode"]]]
        plan = admin.build_plan(products, self.weights, self.mapping)
        calls = []
        def request(base, method, path, payload=None):
            calls.append((method, path))
            if method == "GET":
                return products
            product = next(p for p in products if p["barcode"] == payload["barcode"])
            self.assertEqual(payload["price_vnd"], product["price_vnd"])
            self.assertEqual(payload["weight_tolerance_g"], product["weight_tolerance_g"])
            product.update(payload)
            return product
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder) / "before.json"
            self.assertEqual(admin.apply_plan("http://test", plan, backup, request), (10, 9))
            saved = json.loads(backup.read_text(encoding="utf-8"))
            self.assertEqual(saved["products"][1]["expected_weight_g"], 1.)
        self.assertEqual(sum(method == "PUT" for method, _ in calls), 9)
        self.assertTrue(all(p["stock"] == 100 for p in products))

    def test_wrong_put_ack_aborts_and_keeps_backup(self):
        plan = admin.build_plan(self.products, self.weights, self.mapping)
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder) / "before.json"
            with self.assertRaisesRegex(RuntimeError, "verification failed"):
                admin.apply_plan("http://test", plan, backup,
                                 lambda *args: self.products[0])
            self.assertTrue(backup.exists())


if __name__ == "__main__":
    unittest.main()
