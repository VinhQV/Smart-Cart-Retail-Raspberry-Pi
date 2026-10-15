"""Keep-alive reduces TLS setup without replaying uncertain cart POSTs."""
from runtime_paths import PI_DIR

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import threading
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from fusion_backend import JsonHTTPTransport


def response(data=None, status=200, will_close=False):
    return MagicMock(status=status, will_close=will_close, reason="test", headers={},
                     read=MagicMock(return_value=json.dumps(data or {"ok": True}).encode()))


class HTTPTransportTest(unittest.TestCase):
    def setUp(self):
        self.proxy_patch = patch("urllib.request.getproxies", return_value={})
        self.proxy_patch.start()
        self.addCleanup(self.proxy_patch.stop)
        self.transport = JsonHTTPTransport()
        self.addCleanup(self.transport.close)

    def test_session_get_and_cart_post_reuse_https_connection(self):
        connection = MagicMock()
        connection.getresponse.side_effect = [response(), response()]
        with patch("http.client.HTTPSConnection", return_value=connection) as factory:
            self.transport.request("https://test.example", "GET", "/api/v1/sessions/active")
            self.transport.request("https://test.example", "POST", "/api/v1/cart/decisions", {"client_event_id": "same"})
        self.assertEqual(factory.call_count, 1)
        factory.assert_called_once_with("test.example", None, timeout=5)
        self.assertEqual(connection.request.call_count, 2)
        body = connection.request.call_args.kwargs["body"]
        self.assertEqual(json.loads(body), {"client_event_id": "same"})

    def test_lost_post_ack_is_not_replayed_by_transport(self):
        connection = MagicMock()
        connection.getresponse.side_effect = http.client.RemoteDisconnected("lost ACK")
        with patch("http.client.HTTPSConnection", return_value=connection) as factory:
            with self.assertRaises(http.client.RemoteDisconnected):
                self.transport.request("https://test.example", "POST", "/decisions", {"event": "same"})
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(connection.request.call_count, 1)
        self.assertTrue(connection.close.called)

    def test_get_reconnects_once_after_idle_connection_is_closed(self):
        old, new = MagicMock(), MagicMock()
        old.getresponse.side_effect = [response(), http.client.RemoteDisconnected("closed")]
        new.getresponse.return_value = response({"id": "frontend"})
        with patch("http.client.HTTPSConnection", side_effect=[old, new]) as factory:
            self.transport.request("https://test.example", "GET", "/active")
            result = self.transport.request("https://test.example", "GET", "/active")
        self.assertEqual(result, {"id": "frontend"})
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(new.request.call_count, 1)

    def test_http_rejection_not_retried_and_body_is_preserved(self):
        connection = MagicMock()
        connection.getresponse.return_value = response({"detail": "invalid weight"}, 422)
        with patch("http.client.HTTPSConnection", return_value=connection):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.transport.request("https://test.example", "GET", "/active")
        self.assertEqual(caught.exception.code, 422)
        self.assertEqual(json.load(caught.exception), {"detail": "invalid weight"})
        self.assertEqual(connection.request.call_count, 1)

    def test_server_connection_close_requires_new_connection(self):
        first, second = MagicMock(), MagicMock()
        first.getresponse.return_value = response(will_close=True)
        second.getresponse.return_value = response()
        with patch("http.client.HTTPConnection", side_effect=[first, second]) as factory:
            self.transport.request("http://localhost:8000/prefix", "GET", "/active?x=1")
            self.transport.request("http://localhost:8000/prefix", "GET", "/active")
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(first.request.call_args.args[:2], ("GET", "/prefix/active?x=1"))

    def test_threads_use_separate_connections(self):
        barrier = threading.Barrier(2)
        made = []
        def factory(*args, **kwargs):
            conn = MagicMock()
            conn.getresponse.return_value = response()
            made.append(conn)
            return conn
        def request():
            barrier.wait(2.)
            for _ in range(2):
                self.transport.request("https://test.example", "GET", "/active")
        with patch("http.client.HTTPSConnection", side_effect=factory), ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(request) for _ in range(2)]
            for future in futures:
                future.result()
        self.assertEqual(len(made), 2)
        self.assertEqual([conn.request.call_count for conn in made], [2, 2])

    def test_configured_proxy_keeps_urllib_route(self):
        self.transport.proxies = {"https": "http://proxy:8080"}
        with patch("urllib.request.proxy_bypass", return_value=False), \
             patch("fusion_backend._request_json_urlopen", return_value={"ok": True}) as legacy:
            self.transport.request("https://test.example", "GET", "/active")
        legacy.assert_called_once_with("https://test.example", "GET", "/active", None)


if __name__ == "__main__":
    unittest.main()
