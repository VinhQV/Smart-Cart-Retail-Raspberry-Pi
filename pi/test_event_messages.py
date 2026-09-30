import io
import unittest
from collections import Counter
from contextlib import redirect_stdout
from unittest.mock import patch
import sys

from gm65_tof_dual_online_v2 import arguments, describe_change, report_backend_result


CATALOG = {"12345678": {"class": "giay uot", "name": "Khăn ướt Puri"}}


class FakeBackend:
    catalog = CATALOG
    cart = {"items": [{"name": "Khăn ướt Puri", "quantity": 1}]}


class MessageTest(unittest.TestCase):
    def test_camera_confidence_defaults(self):
        with patch.object(sys, "argv", ["app", "--backend-url", "http://localhost",
                                        "--vision-only"]):
            args = arguments()
        self.assertEqual((args.cart_conf, args.gate_conf), (.90, .80))

    def test_delta_names_direction_and_product(self):
        self.assertEqual(describe_change(Counter(), Counter({"giay uot": 1}),
                                         CATALOG), "+1 Khăn ướt Puri")
        self.assertEqual(describe_change(Counter({"giay uot": 1}), Counter(),
                                         CATALOG), "-1 Khăn ướt Puri")

    def test_confirmation_is_only_printed_after_backend_accepts(self):
        output = io.StringIO()
        with redirect_stdout(output):
            report_backend_result("add", "12345678", {"decision": "accepted"},
                                  FakeBackend())
            report_backend_result("remove", "12345678",
                                  {"decision": "rejected", "reasons": ["cart_mismatch"]},
                                  FakeBackend())
        self.assertIn("ĐÃ THÊM: Khăn ướt Puri", output.getvalue())
        self.assertIn("CHƯA XÁC NHẬN | REMOVE Khăn ướt Puri", output.getvalue())
        self.assertNotIn("ĐÃ XÓA", output.getvalue())


if __name__ == "__main__":
    unittest.main()
