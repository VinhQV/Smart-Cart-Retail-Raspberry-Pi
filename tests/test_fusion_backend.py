from runtime_paths import PI_DIR
import tempfile
import unittest
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from database import Database

from fusion_backend import BackendClient
from fusion_core import Decision


BARCODE = "8936040077271"


class FakeBackend:
    def __init__(self):
        self.calls = 0
        self.active_reads = 0
        self.active_session = "session-1"
        self.cart = {"items": [], "total_quantity": 0}
        self.first_response_lost = True
        self.response = None

    def __call__(self, base, method, path, payload=None):
        if path == "/api/v1/sessions/active":
            self.active_reads += 1
            return {"id": self.active_session}
        if path == "/api/v1/products":
            return [{"barcode": BARCODE, "active": True, "name": "Khan uot",
                     "vision_class": "giay uot"}]
        if path.startswith("/api/v1/cart/") and method == "GET":
            return self.cart
        if path == "/api/v1/cart/decisions":
            self.calls += 1
            self.assert_payload(payload)
            if self.response is None:
                self.cart = {"items": [{"barcode": BARCODE, "name": "Khan uot",
                                         "quantity": 1}], "total_quantity": 1}
                self.response = {"client_event_id": payload["client_event_id"],
                                 "decision": "accepted", "cart": self.cart}
            if self.first_response_lost:
                self.first_response_lost = False
                raise TimeoutError("response lost after backend commit")
            return self.response
        raise AssertionError((method, path))

    @staticmethod
    def assert_payload(payload):
        assert payload["verification_mode"] == "ai_only"
        assert payload["ai_class"] == "giay uot"
        assert "delta_weight_g" not in payload
        assert payload["client_event_id"] == "event-1"


class BackendTest(unittest.TestCase):
    def test_known_session_poll_applies_change_without_second_network_get(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = FakeBackend()
            client = BackendClient("http://test", PI_DIR /
                                   "ai_10products_mapping.json",
                                   Path(folder) / "pending.sqlite3", request=fake)
            try:
                client.connect()
                self.assertEqual(fake.active_reads, 1)
                self.assertFalse(client.poll_session("session-1"))
                fake.active_session = "session-2"
                self.assertTrue(client.poll_session("session-2"))
                self.assertEqual(client.session, "session-2")
                self.assertEqual(fake.active_reads, 1)
            finally:
                client.close()

    def test_legacy_review_hold_row_does_not_block_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.sqlite3"
            db = sqlite3.connect(path)
            try:
                db.execute("CREATE TABLE review_hold "
                           "(id INTEGER PRIMARY KEY, session_id TEXT, reason TEXT)")
                db.execute("INSERT INTO review_hold VALUES "
                           "(1,'session-1','product_at_rim_but_basket_unconfirmed')")
                db.commit()
            finally:
                db.close()
            client = BackendClient("http://test", PI_DIR /
                                   "ai_10products_mapping.json", path,
                                   request=FakeBackend())
            try:
                self.assertEqual(client.connect(), "session-1")
                self.assertIsNotNone(client.cart)
            finally:
                client.close()

    def test_lost_response_retries_same_id_without_duplicate_cart_change(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = FakeBackend()
            mapping = PI_DIR / "ai_10products_mapping.json"
            state = Path(folder) / "pending.sqlite3"
            client = BackendClient("http://test", mapping, state, request=fake)
            try:
                client.connect()
                decision = Decision("event-1", "add", BARCODE, "giay uot", .95,
                                    "ai_only", "tof+gate+basket")
                with self.assertRaises(TimeoutError):
                    client.submit(decision)
                pending = client.store.get()
                self.assertEqual(pending["client_event_id"], "event-1")
                response = client.deliver_pending()
                self.assertEqual(response["cart"]["total_quantity"], 1)
                self.assertEqual(fake.calls, 2)
                self.assertIsNone(client.store.get())
                self.assertEqual(client.cart_counts()[BARCODE], 1)
            finally:
                client.close()

    def test_v2_decisions_commit_to_v1_database(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Database("sqlite:///" + str(Path(folder) / "cart.db"), .8)
            database.initialize()
            database.upsert_product(dict(
                barcode=BARCODE, sku="WET", name="Khan uot",
                vision_class="Khan uot Puri", price_vnd=5000,
                expected_weight_g=100, weight_tolerance_g=10, active=True))
            session = database.create_session()["id"]

            def request(base, method, path, payload=None):
                if path == "/api/v1/sessions/active":
                    return {"id": session}
                if path == "/api/v1/products":
                    return database.list_products()
                if path.startswith("/api/v1/cart/") and method == "GET":
                    return database.cart_snapshot(session)
                if path == "/api/v1/cart/decisions" and method == "POST":
                    return database.process_cart_decision(payload)
                raise AssertionError((method, path))

            client = BackendClient("http://test", PI_DIR /
                                   "ai_10products_mapping.json",
                                   Path(folder) / "pending.db", request=request)
            try:
                client.connect()
                self.assertEqual(client.catalog[BARCODE]["class"], "giay uot")
                self.assertEqual(client.catalog[BARCODE]["backend_class"],
                                 "Khan uot Puri")
                self.assertEqual(client.catalog[BARCODE]["expected_weight_g"], 100)
                self.assertEqual(client.catalog[BARCODE]["weight_tolerance_g"], 10)
                added = client.submit(Decision("physical-1", "add", BARCODE,
                                               "giay uot", .94, "ai_only",
                                               "tof+gate+basket+hx711", 95.0))
                self.assertEqual(added["decision"], "accepted")
                self.assertEqual(client.cart_counts()[BARCODE], 1)
                removed = client.submit(Decision("physical-2", "remove", BARCODE,
                                                 "giay uot", .96, "ai_only",
                                                 "tof+cam2_exit+hx711", -105.0))
                self.assertEqual(removed["decision"], "accepted")
                self.assertEqual(client.cart_counts()[BARCODE], 0)
                self.assertEqual(database.cart_snapshot(session)["total_quantity"], 0)
                mismatch = client.submit(Decision("wrong-weight", "add", BARCODE,
                                                   "giay uot", .96, "ai_only",
                                                   "tof+gate+hx711", 65.0))
                self.assertEqual(mismatch["decision"], "rejected")
                self.assertIn("weight_out_of_tolerance", mismatch["reasons"])
                # Barcode fallback must not bypass the SQL weight contract.
                mismatch_scan = client.submit(Decision("wrong-scan-weight", "add", BARCODE,
                                                        "giay uot", 0., "barcode_only",
                                                        "gm65+hx711", 200.0))
                self.assertEqual(mismatch_scan["decision"], "rejected")
                self.assertIn("weight_out_of_tolerance", mismatch_scan["reasons"])
                scan = client.submit(Decision("valid-scan-weight", "add", BARCODE,
                                               "giay uot", 0., "barcode_only",
                                               "gm65+hx711", 100.0))
                self.assertEqual(scan["decision"], "accepted")
                wrong_sign = client.submit(Decision("physical-3", "add", BARCODE,
                                                    "giay uot", .96, "ai_only",
                                                    "tof+gate+hx711", -20.0))
                self.assertEqual(wrong_sign["decision"], "rejected")
                self.assertIn("weight_direction_mismatch", wrong_sign["reasons"])
                # Sensor deltas / rejected scans must never become SQL standard weights.
                product = next(p for p in database.list_products() if p["barcode"] == BARCODE)
                self.assertEqual(product["expected_weight_g"], 100)
                self.assertEqual(product["weight_tolerance_g"], 10)
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
