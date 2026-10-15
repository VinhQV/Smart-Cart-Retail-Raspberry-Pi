"""Fast ADD requires independent cameras, fresh passage and SQL weight."""
from runtime_paths import PI_DIR

from collections import Counter, deque
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
import io
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from fusion_backend import AnomalyReporter, BackendClient
from fusion_core import FusionCoordinator, GateObservation, Policy
from fusion_hardware import FramePacket
from fusion_weight import WeightTracker
from product_labels import CLASS_NAMES_11
import gm65_tof_dual_online_v2 as runner
from test_gm65_runner import ImmediateExecutor

BARCODE = "8936079120382"
LABEL = "BIMBIMPOCA"
CATALOG = {BARCODE: {"class": LABEL, "name": "Poca", "expected_weight_g": 39.1,
                     "weight_tolerance_g": 3.}}


def engine():
    result = FusionCoordinator(CATALOG, Policy(require_weight=True, require_product_weight=True))
    result.tof_edge("enter", 10., None, Counter())
    result.tof_edge("clear", 11., None, None)
    result.weight_observation(11., "add", 39.1, -400000., -407820.)
    return result


def observation(result, **changes):
    values = dict(event_id=result.event.event_id, clear_at=11., now=11.9,
                  before=Counter(), before_at=9.8, after=Counter({LABEL: 1}), after_at=11.7,
                  scores={LABEL: .95}, gate=GateObservation(10.5, LABEL, .91, True),
                  raw_enter=9.95, raw_clear=10.9)
    values.update(changes)
    return result.fast_add_observation(**values)


def packet(sequence, stamp, count=0):
    return FramePacket(sequence, stamp, np.full((100, 100, 3), count, np.uint8))


class CartDetector:
    def __init__(self):
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return [((10 + i * 22, 20, 20, 25), CLASS_NAMES_11.index(LABEL), .95)
                for i in range(int(frame[0, 0, 0]))]


GATE = [(LABEL, .92, (10, 20, 35, 50)), ("tay", .9, (32, 15, 55, 55))]


class FastCoreTest(unittest.TestCase):
    def overlapping(self):
        result = engine()
        result.catalog = dict(result.catalog, nearby={"class": "CAFEG7", "name": "Near weight",
                             "expected_weight_g": 40., "weight_tolerance_g": 3.})
        return result

    def test_overlapping_weights_need_two_distinct_cart_frames_and_keep_real_scores(self):
        result = self.overlapping()
        first = dict(gate=None, allow_cart_weight=True, after_sequence=10)
        self.assertIsNone(observation(result, **first))
        self.assertEqual(result.fast_add_reason, "waiting_cart_confirmation")
        self.assertEqual(result.event.state, "observing")
        decision = observation(result, gate=None, allow_cart_weight=True, after_sequence=11,
                               after_at=11.85, now=11.95, scores={LABEL: .91})
        self.assertEqual(decision.barcode, BARCODE)
        self.assertEqual(decision.confidence, .91)
        self.assertIn("cart_confirmation", decision.evidence)
        self.assertIsNone(observation(result, **first))

    def test_overlapping_weights_do_not_slow_matching_dual_camera_proof(self):
        result = self.overlapping()
        decision = observation(result, allow_cart_weight=True, after_sequence=10)
        self.assertEqual(decision.barcode, BARCODE)
        self.assertIsNone(result.event.cart_weight_proof)
        self.assertIn("single_gate", decision.evidence)

    def test_duplicate_adjacent_or_stale_cart_frame_cannot_be_second_confirmation(self):
        for case in ("same", "adjacent", "stale"):
            with self.subTest(case=case):
                result = self.overlapping()
                self.assertIsNone(observation(result, gate=None, allow_cart_weight=True, after_sequence=10))
                kwargs = (dict(after_sequence=10) if case == "same" else
                          dict(after_sequence=11, after_at=11.75) if case == "adjacent" else
                          dict(after_sequence=11, after_at=14.1, now=14.2))
                self.assertIsNone(observation(result, gate=None, allow_cart_weight=True, **kwargs))
                self.assertEqual(result.event.state, "observing")

    def test_opposing_cart_frame_blocks_later_cherry_picked_agreement(self):
        result = self.overlapping()
        self.assertIsNone(observation(result, gate=None, allow_cart_weight=True, after_sequence=10))
        self.assertIsNone(observation(result, gate=None, allow_cart_weight=True,
            after_sequence=11, after_at=11.85, now=11.95,
            after=Counter({"CAFEG7": 1}), scores={"CAFEG7": .95}))
        self.assertEqual(result.fast_add_reason, "cart_confirmation_disagree")
        self.assertTrue(result.event.cart_weight_conflict)
        self.assertIsNone(observation(result, gate=None, allow_cart_weight=True,
            after_sequence=12, after_at=12., now=12.1))

    def test_new_clear_discards_prior_cart_confirmation(self):
        result = self.overlapping()
        self.assertIsNone(observation(result, gate=None, allow_cart_weight=True, after_sequence=10))
        self.assertIsNotNone(result.event.cart_weight_proof)
        result.tof_edge("enter", 12., None, Counter())
        result.tof_edge("clear", 12.5, None, None)
        self.assertIsNone(result.event.cart_weight_proof)
        self.assertFalse(result.event.cart_weight_conflict)

    def test_cart_weight_add_is_explicit_and_never_fabricates_gate_hand_proof(self):
        result = engine()
        decision = observation(result, gate=None, allow_cart_weight=True)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(decision.evidence, "tof+single_cart_before_after+sql_weight")
        self.assertFalse(result.event.crossing.rows)
        self.assertIsNone(observation(engine(), gate=None))

    def test_cart_weight_add_rejects_conflict_count_stock_weak_score_and_sql(self):
        for failure in ("conflict", "two", "old", "stock", "weak", "weight", "ambiguous", "multi_enter"):
            with self.subTest(failure=failure):
                result = engine()
                kwargs = dict(gate=None, allow_cart_weight=True)
                if failure == "conflict":
                    result.event.gate_hints["coca"] = .9
                elif failure == "two":
                    kwargs["after"] = Counter({LABEL: 2})
                elif failure == "old":
                    kwargs["now"] = 14.
                elif failure == "stock":
                    result.event.cart_before[BARCODE] = 1
                elif failure == "weak":
                    kwargs["scores"] = {LABEL: .89}
                elif failure == "weight":
                    result.event.delta_weight_g = 62.5
                elif failure == "ambiguous":
                    result.event.gate_ambiguous = True
                else:
                    result.event.enters = 2
                self.assertIsNone(observation(result, **kwargs))
                self.assertEqual(result.event.state, "observing")

    def test_one_frame_each_camera_plus_weight_commits_fusion(self):
        result = engine()
        decision = observation(result)
        self.assertEqual((decision.action, decision.barcode, decision.verification_mode),
                         ("add", BARCODE, "fusion"))
        self.assertEqual(decision.delta_weight_g, 39.1)
        self.assertEqual(result.event.state, "await_backend")
        self.assertIn("single_cart_before_after", decision.evidence)
        self.assertIsNone(observation(result))  # Cannot commit same event again.

    def test_invalid_evidence_leaves_event_untouched_for_buffer(self):
        cases = [dict(gate=None), dict(gate=GateObservation(10.5, LABEL, .79, True)),
                 dict(gate=GateObservation(10.5, LABEL, .92, False)),
                 dict(gate=GateObservation(10.5, "giay uot", .92, True)),
                 dict(scores={LABEL: .89}), dict(scores={LABEL: float("nan")}),
                 dict(gate=GateObservation(10.5, LABEL, float("nan"), True)),
                 dict(before=Counter({LABEL: 1})), dict(after=Counter({LABEL: 2})),
                 dict(after=Counter({LABEL: 1, "sua Vina": 1})),
                 dict(before=Counter({"sua Vina": 1}), after=Counter({LABEL: 1, "sua Vina": 1}))]
        for changes in cases:
            with self.subTest(changes=changes):
                result = engine()
                self.assertIsNone(observation(result, **changes))
                self.assertEqual(result.event.state, "observing")
                self.assertFalse(result.event.baseline_valid)
                self.assertIsNone(result.event.post)

    def test_weight_required_even_if_legacy_missing_weights_allowed(self):
        for delta, expected, tolerance in [(34., 39.1, 3.), (43., 39.1, 3.),
                                            (-39.1, 39.1, 3.), (39.1, None, None),
                                            (float("nan"), 39.1, 3.)]:
            with self.subTest(delta=delta, expected=expected):
                result = engine()
                result.policy = replace(result.policy, require_product_weight=False)
                result.catalog[BARCODE] = dict(CATALOG[BARCODE], expected_weight_g=expected,
                                               weight_tolerance_g=tolerance)
                result.event.delta_weight_g = delta
                self.assertIsNone(observation(result))
                self.assertEqual(result.event.state, "observing")

    def test_stale_or_wrong_passage_is_rejected(self):
        for changes in [dict(event_id="old"), dict(clear_at=11.1), dict(now=13.8),
                        dict(after_at=10.9), dict(before_at=10.1), dict(before_at=8.),
                        dict(gate=GateObservation(9.6, LABEL, .91, True)),
                        dict(gate=GateObservation(11.5, LABEL, .91, True)),
                        dict(raw_clear=9.9), dict(raw_enter=10.1)]:
            with self.subTest(changes=changes):
                self.assertIsNone(observation(engine(), **changes))

    def test_add_accepts_current_edge_buffer_before_enter_and_after_clear(self):
        for stamp in (9.9, 11.3):
            with self.subTest(stamp=stamp):
                self.assertIsNotNone(observation(engine(), gate=GateObservation(stamp, LABEL, .91, True)))

    def test_existing_product_cannot_count_as_new(self):
        result = engine()
        result.event.cart_before[BARCODE] = 1
        self.assertIsNone(observation(result))  # Hiding old Poca is not a new Poca.
        self.assertIsNone(observation(result, before=Counter({LABEL: 1})))
        self.assertIsNotNone(observation(result, before=Counter({LABEL: 1}),
                                         after=Counter({LABEL: 2})))

    def test_remove_reentry_ambiguity_or_other_carried_sku_needs_buffer(self):
        for field, value in [("weight_direction", "remove"), ("enters", 2),
                             ("gate_ambiguous", True), ("exit_ambiguous", True)]:
            result = engine()
            setattr(result.event, field, value)
            self.assertIsNone(observation(result))
        result = engine()
        result.event.crossing.add(GateObservation(10.6, "sua Vina", .92, True))
        self.assertIsNone(observation(result))


class FastFrameTest(unittest.TestCase):
    def test_cart_interpreter_runs_concurrently_with_gate_and_search_stops_at_match(self):
        started, gate_started = threading.Event(), threading.Event()
        worker_threads = []
        class Detector(CartDetector):
            def detect(self, frame):
                worker_threads.append(threading.get_ident())
                started.set()
                if not gate_started.wait(2.):
                    raise AssertionError("CAM0 was not running alongside CAM2")
                return super().detect(frame)
        calls = []
        candidates = [packet(10, 10.2), packet(11, 10.5), packet(12, 10.7)]
        def infer(p):
            self.assertTrue(started.wait(2.))
            gate_started.set()
            calls.append(p.sequence)
            return [] if p.sequence == 10 else GATE
        with ThreadPoolExecutor(max_workers=1) as executor, patch("time.monotonic", return_value=11.9):
            decision, reason, views = runner.attempt_fast_add(
                engine(), runner.BasketObserver(Detector(), .9), packet(1, 9.8),
                packet(2, 11.7, 1), candidates[0], infer, 9.95, 10.9, .55, .03,
                lambda: None, gate_packets=candidates, executor=executor)
        self.assertIsNotNone(decision)
        self.assertEqual(reason, "confirmed")
        self.assertEqual(calls, [10, 11])
        self.assertEqual(sum(view.used for view in views), 2)
        self.assertTrue(all(identity != threading.get_ident() for identity in worker_threads))

    def test_candidate_search_respects_soft_time_budget(self):
        clock = [11.9]
        calls = []
        candidates = [packet(10, 10.2), packet(11, 10.5)]
        def infer(p):
            calls.append(p.sequence)
            clock[0] += .3
            return []
        with ImmediateExecutor() as executor, patch("time.monotonic", side_effect=lambda: clock[0]):
            decision, reason, _ = runner.attempt_fast_add(
                engine(), runner.BasketObserver(CartDetector(), .9), packet(1, 9.8),
                packet(2, 11.7, 1), candidates[0], infer, 9.95, 10.9, .55, .03,
                lambda: None, gate_packets=candidates, executor=executor, max_gate_seconds=.25)
        self.assertIsNone(decision)
        self.assertEqual(calls, [10])

    def test_fast_and_buffer_reuse_model_results_for_same_packets(self):
        detector = CartDetector()
        basket = runner.BasketObserver(detector, .90)
        packets = [packet(1, 11.3, 1), packet(2, 11.5, 1), packet(3, 11.7, 1)]
        view = runner.sample_single_cart_view(basket, packets[-1], .55)
        self.assertEqual(view.used, 1)
        counts, _, used = basket.sample_packets(packets)
        self.assertEqual(counts, Counter({LABEL: 1}))
        self.assertEqual((used, detector.calls), (2, 3))

    def test_fallback_keeps_cached_after_and_requires_two_other_spaced_frames(self):
        detector = CartDetector()
        basket = runner.BasketObserver(detector, .9)
        packets = [packet(i, stamp, 1) for i, stamp in enumerate(
            [11.3, 11.5, 11.7, 12.1, 12.3, 12.5, 12.7])]
        basket.detect_packet(packets[2])  # Fast AFTER, outside the later 0.8s window.
        _, after = runner.sample_add_views(basket, None, packets, Counter())
        selected = [p.stamp for p, _ in after.samples]
        self.assertEqual(after.counts, Counter({LABEL: 1}))
        self.assertEqual(after.used, 2)
        self.assertIn(11.7, selected)
        self.assertEqual(selected[-1], 12.7)
        self.assertEqual(len(set(selected)), 3)
        self.assertTrue(all(b-a >= .12 for a, b in zip(selected, selected[1:])))

    def test_cached_missed_after_is_not_discarded_to_force_agreement(self):
        basket = runner.BasketObserver(CartDetector(), .9)
        packets = [packet(i, stamp, count) for i, (stamp, count) in enumerate(
            [(11.3, 0), (11.5, 0), (11.7, 0), (12.1, 1), (12.3, 1), (12.7, 1)])]
        basket.detect_packet(packets[2])
        _, after = runner.sample_add_views(basket, None, packets, Counter())
        self.assertIsNone(after.counts)
        self.assertIn("disagree", after.failure)
        self.assertEqual(after.used, 2)

    def test_no_cache_fallback_preserves_recent_window_instead_of_early_transient(self):
        basket = runner.BasketObserver(CartDetector(), .9)
        packets = [packet(i, stamp, count) for i, (stamp, count) in enumerate(
            [(11.3, 0), (11.5, 0), (11.7, 0), (12.1, 1), (12.3, 1), (12.7, 1)])]
        _, after = runner.sample_add_views(basket, None, packets, Counter())
        self.assertEqual(after.counts, Counter({LABEL: 1}))
        self.assertTrue(all(p.stamp >= 11.9 for p, _ in after.samples))

    def test_cache_reuse_excludes_old_or_restarted_packet_and_keeps_newest(self):
        rows = [packet(i, stamp) for i, stamp in enumerate([8., 10.4, 10.6, 10.8])]
        default = rows[1:]
        for cache in ({(0, 8.): []}, {(1, 9.4): []}):
            selected = runner.select_cached_cart_packets(rows, cache, 3, default)
            self.assertEqual([p.stamp for p in selected], [10.4, 10.6, 10.8])

    def test_clipped_cart_product_or_hand_is_not_fast_evidence(self):
        for detections in [[((0, 20, 20, 20), CLASS_NAMES_11.index(LABEL), .95)],
                           [((10, 20, 20, 20), 10, .9)]]:
            detector = MagicMock()
            detector.detect.return_value = detections
            view = runner.sample_single_cart_view(runner.BasketObserver(detector, .9),
                                                   packet(1, 11.7), .55)
            self.assertIsNone(view.counts)

    def old_edge_case(self, old_count=1, locked_count=1, new_clipped=False, hand=False):
        result = engine()
        result.catalog = dict(result.catalog, old={"class": "muoi say iot", "name": "Salt",
            "expected_weight_g": 523.1, "weight_tolerance_g": 5.})
        result.event.cart_before["old"] = locked_count
        detector = CartDetector()
        original = detector.detect
        def detect(frame):
            rows = original(frame)
            if new_clipped and rows:
                rows[0] = ((0, 20, 20, 25), rows[0][1], rows[0][2])
            rows += [((0, 60, 20, 25), 5, .95)] * old_count
            if hand:
                rows.append(((30, 5, 20, 25), 10, .9))
            return rows
        detector.detect = detect
        observer = runner.BasketObserver(detector, .9)
        gate = packet(3, 10.5)
        with patch("time.monotonic", return_value=11.9):
            decision, reason, views = runner.attempt_live_cart_add(result, observer,
                packet(1, 9.8), packet(2, 11.7, 1), (gate,), {3: GATE},
                9.95, 10.9, .55, .03, lambda: None)
        return result, observer, detector, decision, reason, views

    def test_locked_unchanged_old_item_at_edge_does_not_force_three_frame_add(self):
        _, _, detector, decision, reason, _ = self.old_edge_case()
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertIn("single_gate", decision.evidence)
        self.assertEqual(reason, "confirmed")
        self.assertEqual(detector.calls, 2)  # One frozen BEFORE, exactly one AFTER.

    def test_edge_exception_does_not_allow_cut_new_item_hand_or_unlocked_stock(self):
        for kwargs in ({"new_clipped": True}, {"hand": True}, {"locked_count": 0},
                       {"old_count": 2, "locked_count": 1}):
            with self.subTest(kwargs=kwargs):
                result, _, _, decision, reason, _ = self.old_edge_case(**kwargs)
                self.assertIsNone(decision)
                self.assertIn(reason, ("clipped_cart_item", "cart_hand_present"))
                self.assertEqual(result.event.state, "observing")

    def test_cached_fast_retry_applies_the_same_old_item_geometry_rule_without_ai(self):
        result, observer, detector, _, _, _ = self.old_edge_case()
        result.event.state = "observing"
        with patch("time.monotonic", return_value=11.9):
            decision = runner.retry_cached_fast_add(result, observer, packet(1, 9.8),
                (packet(2, 11.7, 1),), (packet(3, 10.5),), {3: GATE},
                9.95, 10.9, .55, .03, lambda: None, 11.9)
        self.assertEqual(decision.barcode, BARCODE)
        self.assertEqual(detector.calls, 2)

    def test_clipped_multiple_or_unheld_gate_products_need_buffer(self):
        for detections in [[(LABEL, .92, (0, 20, 35, 50)), GATE[1]],
                           GATE + [("sua Vina", .93, (55, 20, 75, 50))],
                           [GATE[0]], [(LABEL, .79, GATE[0][2]), GATE[1]]]:
            self.assertIsNone(runner.single_gate_observation(packet(1, 10.5), detections,
                                                             .55, .80, .03))

    def test_frame_selection_stays_in_current_passage_and_reuses_cached_hand_evidence(self):
        packets = [packet(1, 8.), packet(2, 10.1), packet(3, 10.5), packet(4, 11.1)]
        chosen = runner.select_fast_gate_packets(packets, {2: GATE}, 9.95, 10.9, .55, .8, .03)
        self.assertEqual(chosen[0].sequence, 2)
        self.assertFalse(runner.select_fast_gate_packets(packets[:1], {}, 9.95, 10.9, .55, .8, .03))

    def test_clipped_hint_prioritizes_neighbor_images_without_qualifying_the_hint(self):
        packets = [packet(i, stamp) for i, stamp in enumerate(
            [9.9, 10.2, 10.35, 10.5, 10.66, 10.9, 11.1])]
        clipped = [(LABEL, .94, (0, 20, 35, 50)), GATE[1]]
        cache = {3: clipped}
        selected = runner.select_fast_gate_packets(packets, cache, 9.95, 10.9,
                                                    .55, .8, .03, limit=3)
        self.assertEqual([p.sequence for p in selected[:2]], [2, 4])
        self.assertIsNone(runner.single_gate_observation(packets[3], clipped, .55, .8, .03))
        self.assertEqual(len({p.sequence for p in selected}), 3)

    def test_weak_product_can_choose_neighbors_but_cannot_confirm_add(self):
        packets = [packet(i, stamp) for i, stamp in enumerate([10.2, 10.5, 10.66, 10.9])]
        weak = [(LABEL, .71, (10, 20, 35, 50)), GATE[1]]
        selected = runner.select_fast_gate_packets(packets, {1: weak}, 9.95,
                                                    10.9, .55, .8, .03, limit=2)
        self.assertEqual([p.sequence for p in selected], [0, 2])
        self.assertIsNone(runner.single_gate_observation(packets[1], weak, .55, .8, .03))
        self.assertIsNone(observation(engine(), gate=GateObservation(10.5, LABEL, .71, True)))

    def test_stale_hint_does_not_move_selection_outside_current_passage(self):
        packets = [packet(i, stamp) for i, stamp in enumerate([8., 8.2, 10.2, 10.5, 10.7])]
        weak = [(LABEL, .75, GATE[0][2]), GATE[1]]
        selected = runner.select_fast_gate_packets(packets, {0: weak}, 9.95,
                                                    10.9, .55, .8, .03, limit=3)
        self.assertTrue(all(p.stamp >= 9.6 for p in selected))
        self.assertEqual(selected[0].stamp, 10.2)

    def test_cached_failures_do_not_consume_new_candidate_slots(self):
        packets = [packet(i, stamp) for i, stamp in enumerate([10.2, 10.4, 10.6, 10.8])]
        selected = runner.select_fast_gate_packets(packets, {0: [], 2: []},
                                                   9.95, 10.9, .55, .8, .03)
        self.assertEqual({p.sequence for p in selected}, {1, 3})

    def test_sql_priority_selects_images_without_dropping_rival_identity(self):
        packets = [packet(i, 10.+i*.1) for i in range(10)]
        cache = {2: [(LABEL, .71, GATE[0][2])],
                 7: [("sua Vina", .99, (0, 20, 35, 50))]}
        selected = runner.select_fast_gate_packets(packets, cache, 9.95, 10.9,
                                                   .55, .8, .03, limit=8,
                                                   weight_labels={LABEL})
        self.assertLess(selected[0].stamp, 10.5)
        self.assertTrue(any(p.stamp > 10.5 for p in selected))
        self.assertIsNone(runner.single_gate_observation(packets[2], cache[2], .55, .8, .03))

    def test_live_prefetch_spreads_budget_across_slow_passage(self):
        frames = [(packet(1, 10.2), [])]
        self.assertFalse(runner.live_fast_gate_due(packet(2, 10.3), frames, {}, 10., .2))
        self.assertTrue(runner.live_fast_gate_due(packet(3, 10.6), frames, {}, 10., .2))
        frames.append((packet(3, 10.6), [(LABEL, .71, GATE[0][2])]))
        self.assertFalse(runner.live_fast_gate_due(packet(4, 10.7), frames, {}, 10., .4))
        self.assertTrue(runner.live_fast_gate_due(packet(5, 10.8), frames, {}, 10., .4))
        self.assertFalse(runner.live_fast_gate_due(packet(5, 10.8), frames, {}, 10., 1.25))
        self.assertFalse(runner.live_fast_gate_due(packet(5, 10.8), frames, {5: []}, 10., .4))
        frames.append((packet(5, 10.8), []))
        self.assertFalse(runner.live_fast_gate_due(packet(6, 12.), frames, {}, 10., .6))
        self.assertFalse(runner.live_fast_gate_due(packet(7, 10.05), [], {}, 10., 0.))

    def test_changed_hardware_during_ai_cannot_commit(self):
        result = engine()
        decision, reason, views = runner.attempt_fast_add(
            result, runner.BasketObserver(CartDetector(), .9), packet(1, 9.8),
            packet(2, 11.7, 1), packet(3, 10.5), lambda p: GATE, 9.95, 10.9,
            .55, .03, lambda: "tof_changed_during_ai")
        self.assertIsNone(decision)
        self.assertEqual(reason, "tof_changed_during_ai")
        self.assertEqual(len(views), 2)
        self.assertEqual(result.event.state, "observing")


class FastRunnerTest(unittest.TestCase):
    def simulate(self, change_during_ai=False, change_before_post=False, disable=False,
                 weight_change_during_ai=False, weight_change_before_post=False,
                 stale_camera_before_post=False, gate_first_missed=False,
                 gate_only_in_tail=False, separate_enter=False,
                 gate_all_missed=False, gate_late=False, gate_dynamic=False,
                 late_stale_after=False, refresh_edge=False, live_add=False,
                 cart_change_during_ai=False, live_wrong_weight=False,
                 live_session_change=False, live_overlap=False, late_exit=False,
                 weight_gap_at_post=False, weight_gap_during_ai=False,
                 weight_gap_recovery="stable", fusion_weight_gap_at_post=False,
                 old_edge_item=False, remove_event=False, provisional_prepare=False,
                 partial_fallback=False, add_strategy=None, new_clipped_item=False,
                 catalog_weight=39.1, catalog_tolerance=3., remove_scan=False,
                 scan_during_exit=False, stale_barcode=False, scan_before_weight=False):
        state = SimpleNamespace(clock=11.8, phase=-1, weight_gap=False, scan_ready=False)
        baseline_raw = -407820 if remove_event else -400000
        settled_raw = -400000 if remove_event else -407820
        after_count = 0 if remove_event else 1
        tracker = WeightTracker(-200.)
        for i in range(5):
            tracker.append(baseline_raw, 11.35 + i * .1)
        before = [packet(i, stamp, int(remove_event)) for i, stamp in enumerate([9.4, 9.6, 9.8])]
        after = [packet(10+i, stamp, after_count) for i, stamp in enumerate([11.3, 11.5, 11.7])]
        gate_packets = [packet(20, 10.5)]
        if remove_event:
            gate_packets = [packet(20+i, 10.2+i*.1) for i in range(7)]
        if gate_first_missed:
            gate_packets = [packet(20, 10.2), packet(21, 10.5, 1), packet(22, 10.7, 1)]
        elif gate_only_in_tail:
            gate_packets = [packet(20, 11.2)]
        elif gate_late:
            gate_packets = [packet(20+i, stamp, int(i == 4))
                            for i, stamp in enumerate([10.1, 10.3, 10.5, 10.7, 10.85])]
        elif gate_dynamic:
            gate_packets = [packet(20+i, stamp, 2 if i == 0 else 1 if i == 1 else 0)
                            for i, stamp in enumerate([10.2, 10.36, 10.5, 10.6, 10.7, 10.8, 10.9])]
        cart = MagicMock()
        cart.snapshot.side_effect = lambda: (
            before[-1] if separate_enter and state.phase == 0 else after[-1], 25., None)
        cart.window.side_effect = lambda start, end: [p for p in after if start <= p.stamp <= end]
        cart.restarts.side_effect = lambda: int(
            state.weight_gap and state.phase >= 2 and weight_gap_recovery == "restart")
        gate = MagicMock()
        gate.snapshot.side_effect = lambda: (
            gate_packets[0] if separate_enter and state.phase <= 0 else packet(30, state.clock -
                (2. if stale_camera_before_post and state.phase == 1 else 0.)), 25., None)
        gate.window.side_effect = lambda start, end: [p for p in gate_packets if start <= p.stamp <= end]
        gate.restarts.return_value = 0
        tof = MagicMock()
        tof.snapshot.return_value = ((8191, 8191, 8191), None)
        tof.is_clear.return_value = True
        queue = deque()
        bursts = MagicMock()
        bursts.error = None
        def drain():
            result = list(queue)
            queue.clear()
            return result
        bursts.drain.side_effect = drain
        bursts.interaction_clip.return_value = None
        cart_detector = CartDetector()
        original_detect = cart_detector.detect
        def detect_cart(frame):
            rows = original_detect(frame)
            if new_clipped_item:
                rows = [((0, 20, 20, 25), class_id, score) for _, class_id, score in rows]
            if old_edge_item:
                rows.append(((0, 60, 20, 25), 5, .95))
            if weight_gap_during_ai and not state.weight_gap and frame[0, 0, 0] == 1:
                state.weight_gap = True
                tracker.rows.clear()
            if live_add and cart_change_during_ai and frame[0, 0, 0] == 1:
                queue.append(("edge", "enter", state.clock, (200, 8191, 8191)))
            return rows
        cart_detector.detect = detect_cart
        gate_detector = MagicMock(names=CLASS_NAMES_11, size=416,
                                  input_info={"dtype": np.float32})
        def change_weight():
            # +4 g nam trong spread 5 g nhung vuot tolerance SQL 3 g.
            tracker.rows.clear()
            for i in range(5):
                tracker.append(-408620, 11.35 + i * .1)
        def detect(*args):
            if scan_during_exit:
                state.scan_ready = True
                return []
            if gate_dynamic:
                marker = args[0][0, 0, 0]
                return ([(LABEL, .94, (0, 20, 35, 50)), GATE[1]] if marker == 2
                        else GATE if marker == 1 else [])
            if gate_all_missed:
                return []
            if gate_late and args[0][0, 0, 0] == 0:
                return []
            if late_stale_after:
                # Inference CAM2 den muon: AFTER cu het han; camera/can van cap nhat.
                state.clock = 14.4
                after.append(packet(50, 14.35, 1))
                tracker.rows.clear()
                for i in range(5):
                    tracker.append(-407820, 13.95 + i * .1)
                if refresh_edge:
                    queue.append(("edge", "enter", 14.4, (200, 8191, 8191)))
            if change_during_ai:
                queue.append(("edge", "enter", 11.85, (200, 8191, 8191)))
            if weight_change_during_ai:
                change_weight()
            if gate_first_missed and args[0][0, 0, 0] == 0:
                return []
            return GATE
        gate_detector.detect.side_effect = detect
        posts = []
        active_gets = []
        original_guard = runner.validate_fusion_hardware
        def validate(*args, **kwargs):
            current = args[0]
            if (fusion_weight_gap_at_post and not state.weight_gap and current is not None
                    and current.state == "await_backend"):
                state.weight_gap = True
                tracker.rows.clear()
            return original_guard(*args, **kwargs)
        def network(base, method, path, payload=None):
            if path == "/api/iot/set-weight-anomaly":
                return {"status": "success", "data": {"hasUnscannedProduct": payload["detected"]}}
            if path == "/api/v1/sessions/active":
                active_gets.append(path)
                if change_before_post and state.phase >= 1:
                    queue.append(("edge", "enter", 11.85, (200, 8191, 8191)))
                if weight_change_before_post and state.phase == 1:
                    change_weight()
                if weight_gap_at_post and state.phase == 1 and not state.weight_gap:
                    state.weight_gap = True
                    tracker.rows.clear()
                if state.weight_gap and state.phase >= 2 and weight_gap_recovery == "session":
                    return {"id": "frontend-2"}
                return {"id": "frontend-2" if live_session_change and state.phase >= 1 else "frontend-1"}
            if path == "/api/v1/products":
                products = [dict(CATALOG[BARCODE], barcode=BARCODE, active=True, vision_class=LABEL,
                                 expected_weight_g=catalog_weight, weight_tolerance_g=catalog_tolerance)]
                if old_edge_item:
                    products.append(dict(barcode="8936120311028", name="Salt", active=True,
                        vision_class="muoi say iot", expected_weight_g=523.1, weight_tolerance_g=5.))
                if live_overlap:
                    products.append(dict(barcode="8935024120187", name="G7", active=True, vision_class="CAFEG7",
                                         expected_weight_g=40., weight_tolerance_g=3.))
                return products
            if method == "GET" and path.startswith("/api/v1/cart/"):
                barcode = BARCODE if remove_event else "8936120311028" if old_edge_item else None
                name = "Poca" if remove_event else "Salt"
                return {"items": [{"barcode": barcode, "name": name, "quantity": 1}] if barcode else [],
                        "total_quantity": 1 if barcode else 0}
            if method == "POST":
                posts.append(payload)
                return {"decision": "accepted", "client_event_id": payload["client_event_id"],
                        "cart": {"items": [], "total_quantity": 0}}
            raise AssertionError((method, path))
        class Keys:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self):
                state.phase += 1
                recovery_phase = 2 if weight_gap_at_post or fusion_weight_gap_at_post else 1
                if state.weight_gap and state.phase >= recovery_phase:
                    state.clock = 14. if weight_gap_recovery == "expired" else 12.
                    after.append(packet(110 + state.phase, state.clock - .05, after_count))
                    tracker.rows.clear()
                    for i in range(5):
                        tracker.append(-408620 if weight_gap_recovery == "delta" else settled_raw,
                                       state.clock - .45 + i * .1)
                    if weight_gap_recovery == "edge":
                        queue.append(("edge", "enter", state.clock, (200, 8191, 8191)))
                if late_exit and state.phase == 1:
                    state.clock = 11.8
                    queue.append(("exit", "clear", 11., (gate_packets, 10.9)))
                if live_overlap and state.phase == 1:
                    state.clock = 12.
                    after.append(packet(100, 11.95, 1))
                    tracker.rows.clear()
                    for i in range(5):
                        tracker.append(-407820, 11.55 + i * .1)
                if state.phase == 0:
                    queue.extend([("baseline", "enter", 10., before),
                                  ("weight_baseline", "enter", 10., ((float(baseline_raw), 9.8), "ok", 9.95)),
                                  ("edge", "enter", 10., (250, 8191, 8191))])
                    if separate_enter:
                        state.clock = 10.55
                if provisional_prepare and state.phase == 1:
                    state.clock = 11.8
                    after.append(packet(100, 11.75, after_count))
                    tracker.rows.clear()
                    for i in range(5):
                        tracker.append(settled_raw, 11.35 + i * .1)
                if (state.phase == (1 if separate_enter else 0)):
                    tracker.rows.clear()
                    for i in range(5):
                        tracker.append(-412500 if live_wrong_weight else settled_raw, 11.35 + i * .1)
                    state.clock = 11.8
                    queue.append(("edge", "clear", 11., (8191, 8191, 8191)))
                    if late_exit:
                        state.clock = 11.4  # CLEAR before scale has settled; EXIT arrives later.
                    else:
                        queue.append(("exit", "clear", 11., (gate_packets, 10.9)))
                    if gate_all_missed or gate_late:
                        queue.extend([("burst", "enter", 10., gate_packets),
                                      ("burst", "clear", 11., gate_packets)])
                    if provisional_prepare:
                        state.clock = 11.45
                        after[:] = [packet(100, 11.4, after_count)]
                        tracker.rows.clear()
                        for i in range(3):
                            tracker.append(settled_raw, 11.25 + i * .1)
                stop_at = 4 if gate_all_missed or gate_late else 3 if separate_enter or live_overlap else 2
                if provisional_prepare:
                    stop_at = max(stop_at, 3)
                if late_exit or weight_gap_at_post or weight_gap_during_ai:
                    stop_at = 4 if weight_gap_recovery != "expired" else 3
                if fusion_weight_gap_at_post:
                    stop_at = 6 if weight_gap_recovery != "expired" else 3
                return ("q", state.clock) if state.phase >= stop_at else (None, None)
        scanner = MagicMock()
        def scan(now):
            if (remove_scan and not state.scan_ready and not scan_during_exit and
                    (not scan_before_weight or state.phase == 0)):
                state.scan_ready = True
            if state.scan_ready:
                state.scan_ready = False
                scanner.last_read_stamp = 9. if stale_barcode else state.clock
                return BARCODE
            return None
        scanner.read.side_effect = scan
        pending_workers = []
        class ControlledExecutor(ImmediateExecutor):
            def submit(self, function, *args):
                if partial_fallback and function is runner.sample_add_views:
                    # AFTER from the first fast trial is already cached, while
                    # the consensus job is still running. It must not gate a
                    # later matching CAM2 frame or the backend POST.
                    future = Future()
                    future.set_running_or_notify_cancel()
                    pending_workers.append((future, args[0]))
                    return future
                return super().submit(function, *args)
        with tempfile.TemporaryDirectory() as folder:
            with patch("sys.argv", ["v2", "--backend-url", "http://test", "--vision-only", "--technical-log",
                                   "--gate-model", str(PI_DIR / "models/best_4.tflite"),
                                   "--no-adaptive-gate"]):
                args = runner.arguments()
            args.vision_only, args.no_fast_add = False, disable
            # Existing tests cover the original strict two-camera scheduling path.
            args.no_fast_cart_weight = not live_add
            args.weight_calibration = PI_DIR / "hx711_calibration.json"
            args.state_file = Path(folder) / "state.db"
            client = BackendClient(args.backend_url, args.mapping, args.state_file, request=network)
            output = io.StringIO()
            with ExitStack() as mocks:
                for target, value in [
                    ("arguments", lambda: args), ("BackendClient", lambda *a: client),
                    ("AnomalyReporter", lambda base,executor: AnomalyReporter(base,executor,request=network)),
                    ("ThreadPoolExecutor", ControlledExecutor),
                    ("HX711Worker", lambda *a: SimpleNamespace(tracker=tracker, last_error=None,
                                                             clock_faults=0, close=lambda: None)),
                    ("LiteRTDetector", lambda *a, **k: gate_detector),
                    ("CameraWorker", lambda name, *a, **k: cart if name == "cart" else gate),
                    ("ToFWorker", lambda *a, **k: tof), ("BurstCollector", lambda *a, **k: bursts),
                    ("validate_fusion_hardware", validate),
                    ("Scanner", lambda *a: scanner), ("TerminalKeys", Keys)]:
                    mocks.enter_context(patch.object(runner, target, value))
                samples = mocks.enter_context(patch.object(runner, "sample_add_views", wraps=runner.sample_add_views))
                mocks.enter_context(patch("cart_detector.ProductDetector", return_value=cart_detector))
                mocks.enter_context(patch("time.sleep"))
                mocks.enter_context(patch("time.monotonic", side_effect=lambda: state.clock))
                mocks.enter_context(redirect_stdout(output))
                runner.main(add_strategy=add_strategy)
                calls = samples.call_count
        if partial_fallback:
            self.assertTrue(pending_workers)
            self.assertTrue(all(not future.done() for future, _ in pending_workers))
            self.assertTrue(all(observer.should_interrupt() for _, observer in pending_workers))
        return posts, output.getvalue(), cart_detector.calls, gate_detector.detect.call_count, calls

    def test_actual_loop_posts_fast_without_six_frame_worker(self):
        posts, output, ai0, ai2, fallback = self.simulate()
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 1, 0))
        self.assertEqual(posts[0]["verification_mode"], "fusion")
        self.assertEqual(posts[0]["session_id"], "frontend-1")
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)
        self.assertIn("FAST ADD | confirmed", output)

    def test_live_add_posts_with_one_after_and_no_cam0_consensus_when_gate_misses(self):
        posts, output, ai0, ai2, fallback = self.simulate(live_add=True, gate_all_missed=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 0, 0))
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)
        self.assertEqual(posts[0]["session_id"], "frontend-1")
        self.assertIn("LIVE ADD | confirmed", output)
        self.assertIn("CAM0 + SQL", output)
        self.assertNotIn("CAM2 CLEAR", output)

    def test_live_cart_ai_is_prepared_during_weight_wait_and_reused_without_reinvoke(self):
        posts, output, ai0, ai2, fallback = self.simulate(
            live_add=True, provisional_prepare=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 0, 0))
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)
        self.assertLess(output.index("CAM0 PREPARE"), output.index("HX711 AFTER"))
        self.assertIn("LIVE ADD | confirmed | CAM0 new AI 0", output)
        self.assertIn("cam0_prepare_started +0.450s", output)
        self.assertIn("cam0_prepare_done +0.450s", output)

    def test_new_motion_or_frontend_session_invalidates_weight_wait_preparation(self):
        for failure in ({"cart_change_during_ai": True}, {"live_session_change": True}):
            with self.subTest(failure=failure):
                posts, _, _, _, _ = self.simulate(live_add=True, provisional_prepare=True, **failure)
                self.assertFalse(posts)

    def test_late_gate_can_post_from_cache_while_consensus_worker_is_still_running(self):
        posts, output, ai0, _, fallback = self.simulate(gate_late=True, partial_fallback=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, fallback), (2, 0))
        self.assertIn("EARLY ADD", output)
        self.assertIn("AI0 2", output)
        self.assertEqual(posts[0]["verification_mode"], "fusion")

    def test_late_exit_arriving_after_stable_add_does_not_run_remove_ai_first(self):
        posts, output, ai0, ai2, fallback = self.simulate(live_add=True, late_exit=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 0, 0))
        self.assertNotIn("CAM2 EXIT", output)
        self.assertIn("LIVE ADD | confirmed", output)

    def test_scale_gap_after_session_get_retains_decision_without_repeating_ai(self):
        posts, output, ai0, ai2, fallback = self.simulate(live_add=True, weight_gap_at_post=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 0, 0))
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)
        self.assertEqual(output.count("LIVE ADD | confirmed"), 1)
        self.assertIn("FAST ADD WAIT WEIGHT", output)
        self.assertIn("POST weight wait", output)
        self.assertNotIn("FAST ADD RECHECK", output)

    def test_scale_gap_during_live_ai_retries_same_cached_after_without_extra_inference(self):
        posts, output, ai0, ai2, fallback = self.simulate(live_add=True, weight_gap_during_ai=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 0, 0))
        self.assertIn("LIVE ADD | confirmed | CAM0 new AI 0", output)
        self.assertIn("FAST ADD WAIT WEIGHT", output)

    def test_retained_fast_decision_still_rejects_new_motion_session_restart_delta_and_expiry(self):
        for recovery in ("edge", "session", "restart", "delta", "expired"):
            with self.subTest(recovery=recovery):
                posts, output, _, _, _ = self.simulate(live_add=True, weight_gap_at_post=True,
                                                      weight_gap_recovery=recovery)
                self.assertFalse(posts)
                self.assertIn("FAST ADD WAIT WEIGHT", output)
                if recovery == "expired":
                    self.assertIn("stale_or_wrong_passage_frame", output)

    def test_live_add_reuses_enter_hand_product_and_sends_without_more_gate_ai(self):
        posts, output, ai0, ai2, fallback = self.simulate(live_add=True, separate_enter=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 1, 0))
        self.assertIn("CAM0 + CAM2 + SQL", output)
        self.assertNotIn("FAST ADD |", output)

    def test_live_add_overlapping_sql_waits_for_one_extra_live_frame_without_consensus(self):
        posts, output, ai0, ai2, fallback = self.simulate(live_add=True, live_overlap=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (3, 0, 0))
        self.assertIn("LIVE ADD | waiting_cart_confirmation", output)
        self.assertIn("LIVE ADD | confirmed", output)
        self.assertNotIn("FAST ADD |", output)

    def test_live_overlap_session_change_before_second_frame_cannot_use_old_proof(self):
        posts, output, _, _, _ = self.simulate(live_add=True, live_overlap=True, live_session_change=True)
        self.assertFalse(posts)

    def test_live_add_new_edge_during_cart_ai_or_before_post_prevents_submit(self):
        for flags in ({"cart_change_during_ai": True}, {"change_before_post": True},
                      {"weight_change_before_post": True}, {"stale_camera_before_post": True},
                      {"live_session_change": True}, {"live_wrong_weight": True}):
            with self.subTest(flags=flags):
                posts, output, _, _, _ = self.simulate(live_add=True, **flags)
                self.assertFalse(posts)

    def test_actual_loop_first_missed_gate_frame_recovers_without_normal_worker(self):
        posts, output, ai0, ai2, fallback = self.simulate(gate_first_missed=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 2, 0))
        self.assertIn("FAST ADD | confirmed", output)

    def test_actual_loop_new_clipped_hint_redirects_search_to_unplanned_good_frame(self):
        # Ba moc tinh deu miss; hint tu infer dau chi ra anh lan can 10.36s.
        posts, output, ai0, ai2, fallback = self.simulate(gate_dynamic=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 2, 0))
        self.assertEqual(posts[0]["session_id"], "frontend-1")
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)
        self.assertIn("FAST ADD | confirmed", output)

    def test_actual_loop_late_good_frame_retries_from_cache_and_skips_clear_ai(self):
        posts, output, ai0, ai2, fallback = self.simulate(gate_late=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["session_id"], "frontend-1")
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)
        self.assertEqual(posts[0]["verification_mode"], "fusion")
        self.assertIn("FAST ADD | gate_frame_unconfirmed", output)
        self.assertIn("EARLY ADD", output)
        self.assertNotIn("CAM2 CLEAR", output)
        self.assertEqual((ai0, ai2, fallback), (6, 5, 1))

    def test_actual_loop_late_gate_refreshes_stale_after_once_and_posts_early(self):
        posts, output, ai0, ai2, fallback = self.simulate(
            gate_late=True, late_stale_after=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["session_id"], "frontend-1")
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)
        self.assertIn("FAST ADD REFRESH | confirmed | CAM0 new AI 1", output)
        self.assertIn("EARLY ADD", output)
        self.assertNotIn("CAM2 CLEAR", output)
        self.assertEqual((ai0, ai2, fallback), (7, 5, 1))

    def test_actual_loop_late_gate_new_tof_edge_prevents_refresh_and_post(self):
        posts, output, ai0, ai2, fallback = self.simulate(
            gate_late=True, late_stale_after=True, refresh_edge=True)
        self.assertFalse(posts)
        self.assertNotIn("FAST ADD REFRESH | confirmed", output)
        self.assertNotIn("EARLY ADD", output)

    def test_actual_loop_refresh_success_still_rechecks_before_backend_post(self):
        posts, output, ai0, ai2, fallback = self.simulate(
            gate_late=True, late_stale_after=True, change_before_post=True)
        self.assertFalse(posts)
        self.assertIn("FAST ADD REFRESH | confirmed", output)
        self.assertIn("FAST ADD RECHECK | tof_changed_during_ai", output)

    def test_actual_loop_product_below_tof_in_clear_tail_can_confirm_fast(self):
        posts, output, ai0, ai2, fallback = self.simulate(gate_only_in_tail=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 1, 0))
        self.assertIn("FAST ADD | confirmed", output)

    def test_enter_prefetch_is_reused_and_does_not_add_extra_fast_calls(self):
        posts, output, ai0, ai2, fallback = self.simulate(separate_enter=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((ai0, ai2, fallback), (2, 1, 0))
        self.assertIn("BEFORE prefetch=on", output)
        self.assertIn("CAM2 PREFETCH", output)
        self.assertIn("CAM0 new AI 1; CAM2 new AI 0", output)
        self.assertIn("cam0_before_prefetched", output)

    def test_failed_fast_trial_returns_to_consensus_and_applies_cart_before_gate_burst(self):
        posts, output, ai0, _, fallback = self.simulate(gate_all_missed=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(ai0, 6)
        self.assertEqual(fallback, 1)
        self.assertIn("FAST ADD | gate_frame_unconfirmed", output)
        self.assertLess(output.index("CAM0 BEFORE:"), output.index("CAM2 ENTER"))

    def test_actual_loop_reentry_during_ai_prevents_post(self):
        posts, output, *_ = self.simulate(change_during_ai=True)
        self.assertFalse(posts)
        self.assertIn("tof_changed_during_ai", output)

    def test_actual_loop_reentry_during_session_get_prevents_post(self):
        posts, output, *_ = self.simulate(change_before_post=True)
        self.assertFalse(posts)
        self.assertIn("FAST ADD RECHECK", output)

    def test_actual_loop_rechecks_sql_weight_after_inference(self):
        posts, output, *_ = self.simulate(weight_change_during_ai=True)
        self.assertFalse(posts)
        self.assertIn("FAST ADD | weight_out_of_tolerance", output)

    def test_actual_loop_rechecks_sql_weight_after_session_get(self):
        posts, output, *_ = self.simulate(weight_change_before_post=True)
        self.assertFalse(posts)
        self.assertIn("FAST ADD RECHECK | weight_out_of_tolerance", output)

    def test_actual_loop_stale_camera_without_error_prevents_fast_post(self):
        posts, output, *_ = self.simulate(stale_camera_before_post=True)
        self.assertFalse(posts)
        self.assertIn("FAST ADD RECHECK | camera_unavailable_during_ai", output)

    def test_no_fast_add_flag_uses_original_multiframe_worker(self):
        posts, output, _, _, fallback = self.simulate(disable=True)
        self.assertGreater(fallback, 0)
        self.assertNotIn("FAST ADD | confirmed", output)

    def test_normal_fusion_waits_for_scale_without_repeating_cart_inference(self):
        reference = self.simulate(disable=True, gate_all_missed=True)
        posts, output, ai0, ai2, fallback = self.simulate(disable=True, gate_all_missed=True,
                                                       fusion_weight_gap_at_post=True)
        self.assertEqual(len(posts), 1)
        self.assertIn("FUSION WAIT WEIGHT", output)
        self.assertEqual((ai0, ai2, fallback), reference[2:])
        self.assertEqual(posts[0]["delta_weight_g"], 39.1)

    def test_actual_loop_old_edge_stock_keeps_single_gate_and_single_cart_after(self):
        posts, output, ai0, ai2, fallback = self.simulate(live_add=True, separate_enter=True,
                                                       old_edge_item=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["action"], "add")
        self.assertEqual((ai0, ai2, fallback), (2, 1, 0))
        self.assertIn("CAM0 + CAM2 + SQL", output)

    def test_actual_loop_remove_reuses_exit_proof_after_temporary_scale_gap(self):
        reference = self.simulate(disable=True, remove_event=True)
        posts, output, ai0, ai2, fallback = self.simulate(disable=True, remove_event=True,
                                                       fusion_weight_gap_at_post=True)
        self.assertEqual(len(reference[0]), 1)
        self.assertEqual(len(posts), 1)
        self.assertEqual((posts[0]["action"], posts[0]["delta_weight_g"]), ("remove", -39.1))
        self.assertIn("FUSION WAIT WEIGHT", output)
        self.assertEqual((ai0, ai2, fallback), reference[2:])

    def test_waiting_normal_fusion_rejects_reentry_session_restart_or_new_delta(self):
        for recovery in ("edge", "session", "restart", "delta", "expired"):
            with self.subTest(recovery=recovery):
                posts, _, _, _, _ = self.simulate(disable=True, gate_all_missed=True,
                    fusion_weight_gap_at_post=True,
                    weight_gap_recovery=recovery)
                self.assertFalse(posts)

    def test_remove_barcode_and_stable_sql_weight_commit_without_any_exit_ai(self):
        posts, output, ai0, ai2, _ = self.simulate(remove_event=True, remove_scan=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual((posts[0]["action"], posts[0]["verification_mode"]), ("remove", "barcode_only"))
        self.assertLessEqual(ai0, 1)  # BEFORE co the da prefetch truoc khi biet huong can.
        self.assertEqual(ai2, 0)
        self.assertIn("GM65 REMOVE SỚM", output)

    def test_barcode_arriving_during_exit_inference_stops_next_invoke(self):
        posts, output, _, ai2, _ = self.simulate(remove_event=True, scan_during_exit=True)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["verification_mode"], "barcode_only")
        self.assertEqual(ai2, 1)
        self.assertIn("GM65 REMOVE SỚM", output)

    def test_stale_barcode_cannot_take_early_remove_path(self):
        posts, output, _, ai2, _ = self.simulate(remove_event=True, remove_scan=True, stale_barcode=True)
        self.assertNotIn("GM65 REMOVE SỚM", output)
        self.assertGreater(ai2, 0)
        self.assertTrue(all(p["verification_mode"] != "barcode_only" for p in posts))

    def test_early_barcode_remove_rechecks_tof_and_sql_after_session_get(self):
        for options in ({"change_before_post": True}, {"weight_change_before_post": True},
                        {"live_session_change": True}):
            with self.subTest(options=options):
                posts, _, *_ = self.simulate(remove_event=True, remove_scan=True, **options)
                self.assertFalse(posts)


if __name__ == "__main__":
    unittest.main()
