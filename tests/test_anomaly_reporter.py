"""Anomaly transport must not block capture or clear an unresolved GM65 hold."""
from runtime_paths import PI_DIR

from concurrent.futures import ThreadPoolExecutor
import threading
import unittest

from fusion_backend import AnomalyReporter
from test_gm65_runner import ImmediateExecutor


class AnomalyReporterTest(unittest.TestCase):
    def reporter(self, request):
        result = AnomalyReporter("https://configured.example/", ImmediateExecutor(),
                                 request=request, log=lambda msg: self.logs.append(msg))
        self.addCleanup(result.close)
        return result

    def setUp(self):
        self.posts, self.logs = [], []
        self.active = "frontend-1"
        self.fail = False

    def network(self, base, method, path, payload=None):
        self.assertEqual(base, "https://configured.example")
        if method == "GET":
            self.assertEqual(path, "/api/v1/sessions/active")
            return {"id": self.active}
        self.assertEqual(path, AnomalyReporter.PATH)
        if self.fail:
            raise TimeoutError("lost anomaly ACK")
        self.posts.append(dict(payload))
        return {"status": "success", "data": {"hasUnscannedProduct": payload["detected"]}}

    def test_boolean_contract_dedup_and_owned_unlock_only(self):
        reporter = self.reporter(self.network)
        reporter.unlock()
        reporter.poll(0.)
        self.assertFalse(self.posts)  # Startup does not erase another warning.
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        for _ in range(20):
            reporter.lock(self.active, "event-1", "different local status")
            reporter.poll(1.)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(set(self.posts[0]), {"detected", "code", "reason", "message"})
        self.assertIs(self.posts[0]["detected"], True)
        self.assertEqual(self.posts[0]["code"], "pi_unrecognized_item")
        reporter.unlock()
        reporter.poll(2.)
        reporter.poll(2.)
        self.assertEqual(self.posts[-1], {"detected": False})
        self.assertEqual(len(self.posts), 2)

    def test_network_failure_retries_desired_state_after_two_seconds(self):
        reporter = self.reporter(self.network)
        self.fail = True
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.poll(0.)
        self.fail = False
        reporter.poll(1.)
        self.assertFalse(self.posts)
        reporter.poll(2.)
        reporter.poll(2.)
        self.assertEqual([p["detected"] for p in self.posts], [True])
        self.assertTrue(any("PENDING" in message for message in self.logs))

    def test_changed_frontend_prevents_old_unlock(self):
        reporter = self.reporter(self.network)
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.poll(0.)
        reporter.unlock()
        self.active = "frontend-2"
        reporter.poll(1.)
        reporter.poll(1.)
        reporter.reset_session()
        reporter.poll(10.)
        self.assertEqual([p["detected"] for p in self.posts], [True])

    def test_failed_unlock_retries_until_server_acknowledges_false(self):
        reporter = self.reporter(self.network)
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.poll(0.)
        self.fail = True
        reporter.unlock()
        reporter.poll(1.)
        reporter.poll(1.)
        self.fail = False
        reporter.poll(2.)
        self.assertEqual(len(self.posts), 1)
        reporter.poll(3.)
        reporter.poll(3.)
        self.assertEqual(self.posts[-1], {"detected": False})
        self.assertEqual(reporter.acknowledged, reporter.revision)

    def test_explicit_frontend_reset_clears_owned_old_alert_on_new_session(self):
        reporter = self.reporter(self.network)
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.poll(0.)
        self.active = "frontend-2"
        self.assertTrue(reporter.reset_session(self.active))
        reporter.poll(1.)
        reporter.poll(1.)
        self.assertEqual(self.posts[-1], {"detected": False})
        self.assertEqual(reporter.desired[0], self.active)

    def test_reset_without_owned_alert_does_not_erase_external_warning(self):
        reporter = self.reporter(self.network)
        self.assertFalse(reporter.reset_session("frontend-2"))
        reporter.poll(0.)
        self.assertFalse(self.posts)

    def test_new_event_cancels_pending_reset_clear(self):
        reporter = self.reporter(self.network)
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.poll(0.)
        self.active = "frontend-2"
        reporter.reset_session(self.active)
        reporter.lock(self.active, "event-2", "scan_required")
        reporter.poll(1.)
        reporter.poll(1.)
        self.assertEqual([p["detected"] for p in self.posts], [True, True])

    def test_reset_clear_waits_for_old_inflight_post_before_sending(self):
        entered, release = threading.Event(), threading.Event()
        def slow_post(*args):
            if args[1] == "POST" and args[3]["detected"]:
                entered.set()
                if not release.wait(3.):
                    raise TimeoutError("test release not signalled")
            return self.network(*args)
        with ThreadPoolExecutor(max_workers=1) as executor:
            reporter = AnomalyReporter("https://configured.example", executor,
                                       request=slow_post, log=self.logs.append)
            try:
                reporter.lock(self.active, "event-1", "scan_required")
                reporter.poll(0.)
                self.assertTrue(entered.wait(2.))
                old = reporter.future
                self.active = "frontend-2"
                reporter.reset_session(self.active)
                reporter.poll(1.)
                self.assertIs(reporter.future, old)
                release.set()
                old.result(timeout=2.)
                reporter.poll(1.)
                reporter.future.result(timeout=2.)
                reporter.poll(1.)
                self.assertEqual([p["detected"] for p in self.posts], [True, False])
                self.assertEqual(reporter.acknowledged, reporter.revision)
            finally:
                release.set()
                reporter.close()

    def test_new_hold_supersedes_unsent_clear_of_previous_event(self):
        reporter = self.reporter(self.network)
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.poll(0.)
        reporter.unlock()
        reporter.lock(self.active, "event-2", "scan_required")
        reporter.poll(1.)
        reporter.poll(1.)
        self.assertEqual([p["detected"] for p in self.posts], [True, True])

    def test_exit_never_sends_false_for_unresolved_product(self):
        reporter = self.reporter(self.network)
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.close()
        reporter.poll(10.)
        self.assertEqual([p["detected"] for p in self.posts], [True])

    def test_rejected_response_is_not_acknowledged(self):
        reporter = self.reporter(lambda *args: {"id": self.active} if args[1] == "GET"
                                 else {"status": "error", "message": "invalid"})
        reporter.lock(self.active, "event-1", "scan_required")
        reporter.poll(0.)
        reporter.poll(0.)
        self.assertIsNone(reporter.acknowledged)
        self.assertEqual(reporter.retry_at, 2.)

    def test_slow_http_does_not_block_main_and_obsolete_work_is_skipped(self):
        entered, release = threading.Event(), threading.Event()

        def slow_network(*args):
            if args[1] == "GET":
                entered.set()
                if not release.wait(3.):
                    raise TimeoutError("test release not signalled")
            return self.network(*args)

        with ThreadPoolExecutor(max_workers=1) as executor:
            reporter = AnomalyReporter("https://configured.example", executor,
                                       request=slow_network, log=self.logs.append)
            try:
                reporter.lock(self.active, "event-1", "scan_required")
                reporter.poll(0.)
                self.assertTrue(entered.wait(2.))
                old = reporter.future
                self.assertFalse(old.done())
                reporter.reset_session()
                release.set()
                old.result(timeout=2.)
                reporter.poll(1.)
                self.assertFalse(self.posts)
            finally:
                release.set()
                reporter.close()


if __name__ == "__main__":
    unittest.main()
