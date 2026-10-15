"""Explicit Ctrl+C resets the active server cart; unknown ACK must not look successful."""
from runtime_paths import PI_DIR
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from fusion_backend import BackendClient
from gm65_tof_dual_online_v2 import reset_cart_on_ctrl_c


class ResetTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.active, self.calls, self.fail_at = "old", [], None
        self.new_items = []
        self.completed_id = "old"
        self.client = BackendClient("https://test.example", PI_DIR / "ai_10products_mapping.json",
                                    Path(self.folder.name) / "pending.db", request=self.network)
        self.client.session = "old"
        self.client.cart = {"items": [{"barcode": "sku", "quantity": 1}]}
        self.client.store.put({"session_id": "old", "client_event_id": "event-old"})
        self.addCleanup(self.client.close)

    def network(self, base, method, path, payload=None):
        self.calls.append((method, path, payload))
        if path == self.fail_at:
            raise TimeoutError("lost ACK")
        if method == "GET" and path == "/api/v1/sessions/active":
            return {"id": self.active}
        if path == "/api/v1/sessions/old/complete":
            return {"id": self.completed_id, "status": "completed"}
        if method == "POST" and path == "/api/v1/sessions":
            self.active = "new"
            return {"id": "new", "status": "active"}
        if path == "/api/v1/cart/new":
            return {"session_id": "new", "items": self.new_items, "total_quantity": len(self.new_items)}
        if path == "/api/iot/set-weight-anomaly":
            return {"status": "success", "data": {"hasUnscannedProduct": False}}
        raise AssertionError((method, path))

    def test_reset_retire_old_session_cancel_its_journal_and_create_empty_cart(self):
        self.assertEqual(self.client.reset_active_cart(), "new")
        self.assertEqual(self.client.cart["items"], [])
        self.assertIsNone(self.client.store.get())
        self.assertEqual(self.calls[-1], ("POST", "/api/iot/set-weight-anomaly", {"detected": False}))
        self.assertFalse(any(path == "/api/v1/cart/decisions" for _, path, _ in self.calls))
        self.assertEqual(sum(path == "/api/v1/sessions" for _, path, _ in self.calls), 1)

    def test_lost_completion_ack_retains_journal_and_does_not_create_or_unlock(self):
        self.fail_at = "/api/v1/sessions/old/complete"
        with self.assertRaises(TimeoutError):
            self.client.reset_active_cart()
        self.assertIsNotNone(self.client.store.get())
        self.assertFalse(any(path == "/api/v1/sessions" for _, path, _ in self.calls))

    def test_wrong_completed_session_retains_journal(self):
        self.completed_id = "other"
        with self.assertRaisesRegex(RuntimeError, "not acknowledged"):
            self.client.reset_active_cart()
        self.assertIsNotNone(self.client.store.get())

    def test_lost_create_ack_not_replayed_or_reported_unlocked(self):
        self.fail_at = "/api/v1/sessions"
        with self.assertRaises(TimeoutError):
            self.client.reset_active_cart()
        self.assertIsNone(self.client.store.get())  # Old completion was acknowledged.
        self.assertEqual(sum(path == "/api/v1/sessions" for _, path, _ in self.calls), 1)
        self.assertFalse(any(path.endswith("set-weight-anomaly") for _, path, _ in self.calls))

    def test_nonempty_new_cart_cannot_report_reset_success(self):
        self.new_items = [{"barcode": "sku", "quantity": 1}]
        with self.assertRaisesRegex(RuntimeError, "not confirmed empty"):
            self.client.reset_active_cart()
        self.assertFalse(any(path.endswith("set-weight-anomaly") for _, path, _ in self.calls))

    def test_ctrl_c_stops_alert_worker_before_reset_and_surfaces_network_failure(self):
        anomaly = MagicMock()
        self.fail_at = "/api/v1/sessions/old/complete"
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as error:
            with reset_cart_on_ctrl_c(self.client, anomaly):
                raise KeyboardInterrupt()
        anomaly.close.assert_called_once()
        self.assertEqual(error.exception.code, 1)
        self.assertIn("CTRL+C RESET FAILED", output.getvalue())
        self.assertNotIn("RESET OK", output.getvalue())


if __name__ == "__main__":
    unittest.main()
