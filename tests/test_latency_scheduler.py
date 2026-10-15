"""Early success keeps the existing fusion policy and fresh hardware checks."""
from runtime_paths import PI_DIR

from collections import Counter, deque
from concurrent.futures import Future, ThreadPoolExecutor
from copy import copy
from types import SimpleNamespace
import unittest
import threading
from unittest.mock import MagicMock, patch

import numpy as np

from fusion_core import FusionCoordinator, GateObservation, Policy
from fusion_hardware import FramePacket
import gm65_tof_dual_online_v2 as runner
from test_fast_add import BARCODE, CATALOG, GATE, LABEL, CartDetector, engine, packet, observation


class LiveCartPreparationTest(unittest.TestCase):
    def prepared(self):
        result = engine()
        result.event.weight_direction = None
        observer = runner.BasketObserver(CartDetector(), .9)
        after = packet(4, 11.4, 1)
        future = Future()
        executor = MagicMock()
        executor.submit.return_value = future
        preparation = runner.LiveCartPreparation()
        self.assertTrue(preparation.start(result.event, after, (0, 0), observer,
                                          executor, .55, 11.45))
        self.assertEqual(result.event.state, "observing")
        self.assertIsNone(preparation.take(result.event, (0, 0), 11.5))
        view = runner.sample_single_cart_view(observer, after, .55)
        future.set_result(view)
        return result, observer, preparation, after, view, executor

    def test_prepared_ai_does_not_decide_until_stable_weight_then_reuses_one_frame(self):
        result, observer, preparation, after, view, executor = self.prepared()
        self.assertEqual(preparation.take(result.event, (0, 0), 11.8), (after, view))
        before = packet(1, 9.8)
        observer.detect_packet(before)
        with patch("time.monotonic", return_value=11.8):
            decision, reason, _ = runner.attempt_live_cart_add(result, observer,
                before, after, (), {}, 9.95, 10.9, .55, .03, lambda: None, cached_after=True)
            self.assertIsNone(decision)
            self.assertEqual(reason, "live_not_ready")
            result.weight_observation(11., "add", 39.1, -400000., -407820.)
            decision, reason, views = runner.attempt_live_cart_add(result, observer,
                before, after, (), {}, 9.95, 10.9, .55, .03, lambda: None, cached_after=True)
        self.assertEqual(decision.barcode, BARCODE)
        self.assertEqual(sum(view.used for view in views), 0)
        self.assertEqual(observer.inference_calls, 2)
        self.assertIsNone(preparation.take(result.event, (0, 0), 11.8))
        executor.submit.assert_called_once()

    def test_prepared_frame_cannot_cross_clear_event_session_camera_or_expire(self):
        for failure in ("clear", "event", "reset", "camera", "stale", "backend"):
            with self.subTest(failure=failure):
                result, _, preparation, _, _, _ = self.prepared()
                restarts, now = (0, 0), 11.8
                if failure == "clear":
                    result.event.clear_at = 11.6
                elif failure == "event":
                    result.event.event_id = "other-event"
                elif failure == "reset":
                    preparation.reset()
                elif failure == "camera":
                    restarts = (1, 0)
                elif failure == "stale":
                    now = 13.401
                else:
                    result.event.state = "await_backend"
                self.assertIsNone(preparation.take(result.event, restarts, now))

    def test_running_interpreter_is_not_requeued_even_after_session_reset(self):
        result = engine()
        after = packet(4, 11.4, 1)
        future = Future()
        future.set_running_or_notify_cancel()
        executor = MagicMock()
        executor.submit.return_value = future
        preparation = runner.LiveCartPreparation()
        observer = runner.BasketObserver(CartDetector(), .9)
        self.assertTrue(preparation.start(result.event, after, (0, 0), observer, executor, .55, 11.5))
        preparation.reset()
        result.event.event_id = "new-session-event"
        self.assertFalse(preparation.start(result.event, after, (0, 0), observer, executor, .55, 11.5))
        future.set_result(runner.sample_single_cart_view(observer, after, .55))
        self.assertIsNone(preparation.take(result.event, (0, 0), 11.8))
        executor.submit.assert_called_once()

    def test_qualified_cache_can_stop_remaining_fallback_calls_between_inferences(self):
        result = engine()
        stopped, first_after, release = threading.Event(), threading.Event(), threading.Event()
        observer = runner.BasketObserver(CartDetector(), .9, should_interrupt=stopped.is_set)
        before = packet(1, 9.8)
        observer.detect_packet(before)
        after = [packet(i, stamp, 1) for i, stamp in ((2, 11.3), (3, 11.5), (4, 11.7))]
        def progress(p, rows):
            if p.sequence == 2:
                first_after.set()
                if not release.wait(2.):
                    raise AssertionError("Main did not examine the partial cache")
        observer.on_inference = progress
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(runner.sample_add_views, observer, None, after)
            try:
                self.assertTrue(first_after.wait(2.))
                self.assertFalse(future.done())
                decision = runner.retry_cached_fast_add(result, observer, before, after,
                    [packet(5, 10.5)], {5: GATE}, 9.95, 10.9, .55, .03, lambda: None, 11.9)
                self.assertEqual(decision.barcode, BARCODE)
                stopped.set()
            finally:
                release.set()
            future.result(timeout=2.)
        self.assertEqual(observer.inference_calls, 2)  # BEFORE + first AFTER only.


class LiveCartAddTest(unittest.TestCase):
    def test_fixed_before_hand_or_wrong_time_skips_after_and_gate_inference(self):
        for failure in ("hand", "time"):
            for strict in (False, True):
                with self.subTest(failure=failure, strict=strict):
                    result = engine()
                    observer = runner.BasketObserver(CartDetector(), .9)
                    before = packet(1, 10.1 if failure == "time" else 9.8)
                    observer.detection_cache[(before.sequence, before.stamp)] = (
                        [((20, 20, 30, 30), 10, .9)] if failure == "hand" else [])
                    executor, infer, validate = MagicMock(), MagicMock(), MagicMock()
                    if strict:
                        decision, reason, views = runner.attempt_fast_add(result, observer,
                            before, packet(2, 11.7, 1), packet(3, 10.5), infer,
                            9.95, 10.9, .55, .03, validate, executor=executor)
                    else:
                        with patch("time.monotonic", return_value=11.9):
                            decision, reason, views = runner.attempt_live_cart_add(result, observer,
                                before, packet(2, 11.7, 1), (), {}, 9.95, 10.9,
                                .55, .03, validate, executor=executor)
                    self.assertIsNone(decision)
                    self.assertEqual(reason, "cart_hand_present" if failure == "hand"
                                     else "stale_or_wrong_passage_frame")
                    self.assertFalse(views)
                    executor.submit.assert_not_called()
                    infer.assert_not_called()
                    validate.assert_not_called()
                    self.assertEqual(result.event.state, "observing")

    def test_geometry_diagnostic_names_only_clipped_products_without_modifying_view(self):
        observer = runner.BasketObserver(CartDetector(), .9)
        view = runner.single_cart_view(observer, packet(1, 11.7), [
            ((0, 20, 20, 25), 0, .95), ((40, 20, 20, 25), 1, .95),
            ((10, 20, 20, 25), 2, .89)], .55)
        self.assertEqual(runner.clipped_cart_labels(view), (LABEL,))
        self.assertIsNone(view.counts)
        self.assertEqual(view.failure, "clipped_cart_item")
        self.assertEqual(view.frame_counts, (Counter({LABEL: 1, "CAFEG7": 1}),))

    def run_live(self, gates=(), before_count=0, after_count=1,
                 guard=lambda: None, result=None):
        result = result or engine()
        detector = CartDetector()
        observer = runner.BasketObserver(detector, .9)
        before, after = packet(1, 9.8, before_count), packet(2, 11.7, after_count)
        observer.detect_packet(before)  # ENTER prefetch
        gate = packet(3, 10.5)
        with patch("time.monotonic", return_value=11.9):
            decision, reason, views = runner.attempt_live_cart_add(
                result, observer, before, after, [gate], {3: gates}, 9.95, 10.9,
                .55, .03, guard)
        return decision, reason, views, detector.calls, result

    def test_cached_gate_is_used_and_only_one_after_inference_is_new(self):
        for gates, evidence in ((GATE, "single_gate"), ((), "sql_weight")):
            with self.subTest(gates=gates):
                decision, reason, views, calls, _ = self.run_live(gates=gates)
                self.assertEqual(decision.barcode, BARCODE)
                self.assertIn(evidence, decision.evidence)
                self.assertEqual((reason, calls, views[0].used, views[1].used),
                                 ("confirmed", 2, 0, 1))

    def test_conflicting_gate_cannot_be_treated_as_a_miss_even_without_hand(self):
        for gates in ([('coca', .9, GATE[0][2])],
                      [('coca', .9, GATE[0][2]), GATE[1]], GATE + [('coca', .9, GATE[0][2])]):
            with self.subTest(gates=gates):
                decision, _, _, _, result = self.run_live(gates=gates)
                self.assertIsNone(decision)
                self.assertEqual(result.event.state, "observing")

    def test_same_sku_add_requires_visible_quantity_to_exceed_locked_count(self):
        result = engine()
        result.event.cart_before[BARCODE] = 1
        decision, _, _, _, _ = self.run_live(before_count=1, after_count=2, result=result)
        self.assertEqual(decision.barcode, BARCODE)
        result = engine()
        result.event.cart_before[BARCODE] = 1
        decision, _, _, _, _ = self.run_live(before_count=0, after_count=1, result=result)
        self.assertIsNone(decision)

    def test_no_matching_sql_or_hardware_failure_skips_extra_cart_ai(self):
        result = engine()
        result.event.delta_weight_g = 62.5
        decision, _, views, calls, _ = self.run_live(result=result)
        self.assertIsNone(decision)
        self.assertFalse(views)
        self.assertEqual(calls, 1)
        decision, reason, views, calls, _ = self.run_live(guard=lambda: "tof_changed_during_ai")
        self.assertIsNone(decision)
        self.assertEqual(reason, "tof_changed_during_ai")
        self.assertEqual(calls, 1)


class CachedDecisionTest(unittest.TestCase):
    def test_refresh_can_restore_unchanged_locked_edge_item_without_ignoring_new_geometry(self):
        result = engine()
        result.catalog = dict(result.catalog, old={"class": "muoi say iot", "name": "Salt",
                             "expected_weight_g": 523.1, "weight_tolerance_g": 5.})
        result.event.cart_before["old"] = 1
        detector = CartDetector()
        original = detector.detect
        detector.detect = lambda frame: original(frame) + [((0, 60, 20, 25), 5, .95)]
        observer = runner.BasketObserver(detector, .9)
        before, old_after, latest = packet(1, 9.8), packet(2, 11.7, 1), packet(4, 12.1, 1)
        observer.detect_packet(before)
        # Old salt was hidden in the first AFTER. A fresh AFTER shows its
        # unchanged quantity; clipping the locked old SKU remains qualified
        # only through the complete BEFORE/AFTER check already in policy.
        observer.detection_cache[(old_after.sequence, old_after.stamp)] = original(old_after.frame)
        gate = packet(3, 10.5)
        with patch("time.monotonic", return_value=12.2):
            reports = []
            self.assertIsNone(runner.retry_cached_fast_add(result, observer,
                before, [old_after], [gate], {3: GATE}, 9.95, 10.9,
                .55, .03, lambda: None, 12.2, report=reports.append))
            self.assertEqual(reports[-1], "before:clipped_cart_item")
            decision, reason, view = runner.refresh_fast_add_after(result, observer,
                before, [gate], {3: GATE}, 9.95, 10.9, .55, .03,
                lambda: latest, lambda: None)
        self.assertEqual((decision.barcode, reason, view.used), (BARCODE, "confirmed", 1))
        self.assertEqual(decision.confidence, .95)
        self.assertEqual(observer.inference_calls, 2)

    def refresh(self, result, gates=GATE, validate=lambda: None,
                after_count=1, after_stamp=14.35, before_count=0, detector_hook=None):
        detector = CartDetector()
        observer = runner.BasketObserver(detector, .9)
        before = packet(1, 9.8, before_count)
        observer.detect_packet(before)
        observer.detect_packet(packet(2, 11.7, 1))
        gate = packet(3, 10.5)
        latest = MagicMock(return_value=packet(4, after_stamp, after_count))
        detect = detector.detect
        def infer(frame):
            rows = detect(frame)
            if detector_hook:
                detector_hook()
            return rows
        with patch("time.monotonic", return_value=14.4), patch.object(detector, "detect", infer):
            decision, reason, view = runner.refresh_fast_add_after(
                result, observer, before, [gate], {3: gates}, 9.95, 10.9,
                .55, .03, latest, validate)
        return decision, reason, view, observer.inference_calls, latest.call_count

    def test_late_gate_needs_only_one_fresh_after_and_preserves_strict_evidence(self):
        result = engine()
        decision, reason, view, calls, snapshots = self.refresh(result)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(reason, "confirmed")
        self.assertEqual((calls, view.used, snapshots), (3, 1, 1))
        self.assertIn("single_cart_before_after", decision.evidence)

    def test_refresh_does_not_infer_for_weak_hand_weight_or_stock_evidence(self):
        for failure in ("weak", "no_hand", "clipped", "weight", "stock", "conflict", "hardware"):
            with self.subTest(failure=failure):
                result = engine()
                kwargs = {}
                if failure == "weak":
                    kwargs["gates"] = [(LABEL, .79, GATE[0][2]), GATE[1]]
                elif failure == "no_hand":
                    kwargs["gates"] = [GATE[0]]
                elif failure == "clipped":
                    kwargs["gates"] = [(LABEL, .92, (0, 20, 35, 50)), GATE[1]]
                elif failure == "weight":
                    result.event.delta_weight_g = 62.5
                elif failure == "stock":
                    result.event.cart_before[BARCODE] = 1
                elif failure == "conflict":
                    result.event.gate_hints["coca"] = .9
                else:
                    kwargs["validate"] = lambda: "tof_changed_during_ai"
                decision, reason, view, calls, snapshots = self.refresh(result, **kwargs)
                self.assertIsNone(decision)
                self.assertIsNone(view)
                self.assertEqual(calls, 2)
                self.assertEqual(snapshots, 0)
                self.assertEqual(result.event.state, "observing")

    def test_fresh_after_miss_or_two_items_keeps_fallback(self):
        for count in (0, 2):
            with self.subTest(count=count):
                result = engine()
                decision, reason, view, calls, _ = self.refresh(result, after_count=count)
                self.assertIsNone(decision)
                self.assertEqual(reason, "weak_or_different_identity" if count == 0
                                 else "not_a_clean_single_add")
                self.assertEqual((calls, view.used), (3, 1))
                self.assertEqual(result.event.state, "observing")

    def test_refresh_rechecks_hardware_after_inference_and_rejects_stale_snapshot(self):
        for failure in ("tof_changed_during_ai", "camera_restarted_during_ai",
                        "weight_delta_changed_during_ai", "event_changed_during_ai"):
            with self.subTest(failure=failure):
                result = engine()
                changed = []
                decision, reason, view, calls, _ = self.refresh(result,
                    validate=lambda: failure if changed else None,
                    detector_hook=lambda: changed.append(True))
                self.assertIsNone(decision)
                self.assertEqual(reason, failure)
                self.assertEqual(calls, 3)
                self.assertEqual(result.event.state, "observing")
        decision, reason, view, calls, _ = self.refresh(engine(), after_stamp=11.7)
        self.assertIsNone(decision)
        self.assertEqual(reason, "camera_unavailable_during_ai")
        self.assertEqual(calls, 2)

    def retry(self, result, before=None, after=None, gates=None, validate=lambda: None,
              now=11.9, report=None):
        observer = runner.BasketObserver(CartDetector(), .9)
        before = before or packet(1, 9.8)
        after = after or packet(2, 11.7, 1)
        observer.detect_packet(before)
        observer.detect_packet(after)
        gate = packet(3, 10.5)
        with patch.object(observer.detector, "detect", side_effect=AssertionError("cache only")):
            decision = runner.retry_cached_fast_add(
                result, observer, before, [after], [gate], {3: GATE if gates is None else gates},
                9.95, 10.9, .55, .03, validate, now, report=report)
        self.assertEqual(observer.inference_calls, 2)
        return decision

    def test_later_gate_evidence_can_commit_without_any_new_inference(self):
        result = engine()
        result.fast_add_reason = "gate_frame_unconfirmed"
        decision = self.retry(result)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(result.event.state, "await_backend")
        self.assertIsNone(self.retry(result))

    def test_cache_does_not_relax_threshold_count_passage_weight_or_hardware(self):
        for failure in ("weak", "two", "old", "weight", "stock", "hardware"):
            with self.subTest(failure=failure):
                result = engine()
                kwargs = {}
                if failure == "weak":
                    kwargs["gates"] = [(LABEL, .79, GATE[0][2]), GATE[1]]
                elif failure == "two":
                    kwargs["after"] = packet(2, 11.7, 2)
                elif failure == "old":
                    kwargs["now"] = 14.
                elif failure == "weight":
                    result.event.delta_weight_g = 62.5
                elif failure == "stock":
                    result.event.cart_before[BARCODE] = 1
                else:
                    kwargs["validate"] = lambda: "tof_changed_during_ai"
                self.assertIsNone(self.retry(result, **kwargs))
                self.assertEqual(result.event.state, "observing")

    def test_retry_reports_real_count_stock_and_stale_failures_without_extra_ai(self):
        for kwargs, expected in [({"after": packet(2, 11.7, 2)}, "not_a_clean_single_add"),
                                 ({"now": 14.}, "after_frame_not_cached_or_stale"),
                                 ({"validate": lambda: "tof_changed_during_ai"},
                                  "tof_changed_during_ai")]:
            reports = []
            result = engine()
            self.assertIsNone(self.retry(result, report=reports.append, **kwargs))
            self.assertEqual(reports, [expected])
            self.assertEqual(result.event.state, "observing")

    def remove_engine(self, delta=-39.1):
        result = FusionCoordinator(CATALOG, Policy(require_weight=True, require_product_weight=True))
        result.tof_edge("enter", 10., None, Counter({BARCODE: 1}))
        result.tof_edge("clear", 11., None, None)
        result.weight_observation(11., "remove", delta)
        result.exit_observation(11., {LABEL: [GateObservation(10.8, LABEL, .92, True)]},
                                raw_clear_at=10.9)
        return result

    def test_remove_success_uses_existing_rule_without_waiting_for_extra_buffer(self):
        result = self.remove_engine()
        decision = runner.probe_fusion_decision(result, 11.9)
        self.assertEqual((decision.action, decision.barcode), ("remove", BARCODE))
        self.assertEqual(result.event.state, "await_backend")

    def test_probe_does_not_lock_gm65_or_drop_event_when_more_evidence_is_needed(self):
        result = self.remove_engine(delta=-72.)
        original = result.event
        self.assertIsNone(runner.probe_fusion_decision(result, 11.9))
        self.assertIs(result.event, original)
        self.assertEqual(result.event.state, "observing")
        self.assertIsNone(result.event.pending_scan)
        self.assertIsNone(result.notice)

    def test_weight_candidates_keep_all_overlapping_labels_and_only_locked_remove(self):
        result = engine()
        result.catalog.update({"other": {"class": "other", "expected_weight_g": 38.,
                                         "weight_tolerance_g": 3.},
                               "far": {"class": "far", "expected_weight_g": 62.5,
                                       "weight_tolerance_g": 3.}})
        self.assertEqual(runner.weight_candidate_labels(result), {LABEL, "other"})
        result.event.weight_direction = "remove"
        result.event.delta_weight_g = -39.1
        result.event.cart_before[BARCODE] = 1
        self.assertEqual(runner.weight_candidate_labels(result), {LABEL})


class RemoveSchedulingTest(unittest.TestCase):
    def packets(self):
        return [packet(i, 10.1+i*.1) for i in range(9)]

    def test_first_qualified_exit_frame_stops_search_but_still_checks_three_tail_frames(self):
        packets = self.packets()
        cache, seen = {}, []
        def infer(p):
            seen.append(p.sequence)
            cache[p.sequence] = GATE
            return GATE
        choices, ambiguous, _, calls = runner.analyze_remove_exit(
            packets, cache, infer, {LABEL}, .55, .8, .03, max_missing=5, min_hits=1)
        self.assertEqual(set(choices), {LABEL})
        self.assertFalse(ambiguous)
        self.assertEqual(calls, 4)  # One discovery + the unchanged 3 tail probes.
        self.assertEqual(seen, [0, 5, 7, 8])

    def test_conflicting_tail_item_still_blocks_unambiguous_remove(self):
        packets = self.packets()
        cache = {}
        other = [("sua Vina", .96, GATE[0][2]), GATE[1]]
        def infer(p):
            cache[p.sequence] = other if p.sequence == 8 else GATE
            return cache[p.sequence]
        _, ambiguous, _, _ = runner.analyze_remove_exit(
            packets, cache, infer, {LABEL}, .55, .8, .03, max_missing=5, min_hits=1)
        self.assertTrue(ambiguous)

    def test_missing_product_keeps_original_search_budget(self):
        packets = self.packets()
        cache = {}
        def infer(p):
            cache[p.sequence] = []
            return []
        choices, _, _, calls = runner.analyze_remove_exit(
            packets, cache, infer, {LABEL}, .55, .8, .03, max_missing=5, min_hits=1)
        self.assertFalse(choices)
        self.assertEqual(calls, 5)

    def test_adaptive_buffer_stops_only_after_progress_callback_confirms_success(self):
        packets, cache, calls = self.packets(), {}, []
        def infer(p):
            calls.append(p.sequence)
            return GATE
        analyzed, used, _ = runner.analyze_gate_buffer(
            packets, cache, infer, {LABEL}, .55, .8, max_missing=6,
            on_progress=lambda rows: len(rows) >= 1)
        self.assertEqual((used, len(calls), len(analyzed)), (1, 1, 1))

    def test_sql_preference_changes_neighbor_order_without_excluding_other_items(self):
        packets = [packet(i, 10.+i*.1) for i in range(12)]
        other = [("sua Vina", .99, GATE[0][2]), GATE[1]]
        cache = {2: other, 8: [(LABEL, .61, GATE[0][2]), GATE[1]]}
        calls = []
        def infer(p):
            calls.append(p.stamp)
            return []
        runner.analyze_gate_buffer(packets, cache, infer, {LABEL, "sua Vina"}, .55, .8,
            max_missing=2, preferred_labels={LABEL})
        self.assertTrue(all(abs(stamp-10.8) <= .25 for stamp in calls))
        self.assertEqual(set(cache[2][0][:1]), {"sua Vina"})


class FreshHardwareTest(unittest.TestCase):
    def test_prepared_add_and_remove_wait_only_within_same_event_and_bounded_time(self):
        for action in ("add", "remove"):
            result = engine()
            result.event.weight_direction = action
            result.event.state = "await_backend"
            decision = SimpleNamespace(event_id=result.event.event_id, action=action,
                                       verification_mode="fusion")
            self.assertTrue(runner.fusion_decision_can_wait(result.event, decision, 12., 13.9))
            self.assertFalse(runner.fusion_decision_can_wait(result.event, decision, 12., 14.01))
            self.assertFalse(runner.fusion_decision_can_wait(result.event, decision, 12., 11.9))
            for change in ({"event_id": "old"}, {"clear_at": None}, {"state": "observing"},
                           {"weight_direction": "unchanged"}, {"pending_scan": (action, None, "test")}):
                event = copy(result.event)
                for key, value in change.items():
                    setattr(event, key, value)
                self.assertFalse(runner.fusion_decision_can_wait(event, decision, 12., 12.1))

    def test_waiting_weight_proof_expires_and_cannot_cross_event_or_clear(self):
        result = engine()
        decision = observation(result)
        self.assertTrue(runner.fast_add_proof_is_fresh(result.event, decision, 13.7))
        self.assertFalse(runner.fast_add_proof_is_fresh(result.event, decision, 13.701))
        self.assertFalse(runner.fast_add_proof_is_fresh(None, decision, 12.))
        result.event.clear_at = 12.
        self.assertFalse(runner.fast_add_proof_is_fresh(result.event, decision, 12.))

    def test_overlapping_proof_wait_requires_both_original_frames_to_remain_fresh(self):
        result = engine()
        result.catalog["nearby"] = dict(CATALOG[BARCODE], **{"class": "CAFEG7"})
        self.assertIsNone(observation(result, gate=None, allow_cart_weight=True, after_sequence=10))
        decision = observation(result, gate=None, allow_cart_weight=True, after_sequence=11,
                               after_at=11.85, now=11.95)
        self.assertTrue(runner.fast_add_proof_is_fresh(result.event, decision, 13.7))
        self.assertFalse(runner.fast_add_proof_is_fresh(result.event, decision, 13.71))
        result.event.cart_weight_proof = None
        self.assertFalse(runner.fast_add_proof_is_fresh(result.event, decision, 12.))

    def test_add_exit_is_deferred_but_remove_and_explicit_fallback_are_not(self):
        event = engine().event
        scale = SimpleNamespace(tracker=MagicMock())
        scale.tracker.provisional_direction.return_value = "add"
        self.assertTrue(runner.defer_exit_for_add("exit", event, 11., scale, -400000., 12.))
        self.assertFalse(runner.defer_exit_for_add("exit_forced", event, 11., scale, -400000., 12.))
        event.weight_direction = "remove"
        self.assertFalse(runner.defer_exit_for_add("exit", event, 11., scale, -400000., 12.))
        event.weight_direction = None
        self.assertTrue(runner.defer_exit_for_add("exit", event, 11., scale, -400000., 12.))
        scale.tracker.provisional_direction.return_value = "remove"
        self.assertFalse(runner.defer_exit_for_add("exit", event, 11., scale, -400000., 12.))

    def check(self, failure=None):
        result = CachedDecisionTest().remove_engine()
        fresh = SimpleNamespace(direction="remove", delta_g=-39.1)
        scale = SimpleNamespace(tracker=MagicMock())
        scale.tracker.after.return_value = fresh
        tof, bursts = MagicMock(), MagicMock()
        tof.snapshot.return_value = ((8191,)*3, None)
        tof.is_clear.return_value = True
        bursts.error = None
        bursts.drain.return_value = []
        cameras = [MagicMock(), MagicMock()]
        for camera in cameras:
            camera.restarts.return_value = 0
            camera.snapshot.return_value = (packet(50, 11.9), 25., None)
        if failure == "edge":
            bursts.drain.return_value = [("edge", "enter", 11.95, (200, 8191, 8191))]
        elif failure == "restart":
            cameras[0].restarts.return_value = 1
        elif failure == "camera":
            cameras[0].snapshot.return_value = (packet(50, 10.), 25., None)
        elif failure == "unstable":
            scale.tracker.after.return_value = None
        elif failure == "direction":
            fresh.direction = "add"
        elif failure == "delta":
            fresh.delta_g = -60.
        elif failure == "sql":
            fresh.delta_g = -43.1  # Within stable spread, outside SQL tolerance.
        elif failure == "event":
            result.event = None
        with patch("time.monotonic", return_value=12.):
            return runner.validate_fusion_hardware(result.event, "bad" if failure == "id" else
                result.event.event_id if result.event else "old", 11., "remove", -39.1,
                scale, -400000., tof, bursts, deque(), cameras, (0, 0), 5., CATALOG[BARCODE])

    def test_remove_can_submit_with_fresh_scale_and_cameras(self):
        self.assertIsNone(self.check())

    def test_reentry_restart_stale_camera_unstable_weight_and_sql_change_block_post(self):
        for failure in ("edge", "restart", "camera", "unstable", "direction", "delta",
                        "sql", "event", "id"):
            with self.subTest(failure=failure):
                self.assertIsNotNone(self.check(failure))


if __name__ == "__main__":
    unittest.main()
