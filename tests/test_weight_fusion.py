"""HX711 direction and two-camera decisions on covered products."""
from runtime_paths import PI_DIR

from collections import Counter
import unittest
import threading
from unittest.mock import patch

from fusion_core import FusionCoordinator, GateObservation, Policy
from fusion_weight import HX711Worker, WeightTracker


CATALOG = {
    "wet": {"class": "giay uot", "name": "Puri"},
    "milk": {"class": "sua Vina", "name": "Vinamilk"},
    "pho": {"class": "pho goi", "name": "Vifon"},
}


class HX711ClockTest(unittest.TestCase):
    def worker(self, value=0):
        class GPIO:
            HIGH, LOW = 1, 0

            def __init__(self):
                self.bits = iter([0] + [(value >> shift) & 1
                                       for shift in range(23, -1, -1)])
                self.outputs = []

            def input(self, pin):
                if not self.outputs or self.outputs[-1] != self.LOW:
                    raise AssertionError("DOUT must be sampled with SCK LOW")
                return next(self.bits)

            def output(self, pin, state):
                self.outputs.append(state)

        worker = HX711Worker.__new__(HX711Worker)
        worker.gpio = GPIO()
        worker.sck_pin, worker.dt_pin = 24, 23
        worker.stopping = threading.Event()
        worker.clock_faults = 0
        return worker

    def test_valid_signed_frame_and_gain_pulse(self):
        worker = self.worker((1 << 24) - 400000)
        with patch("fusion_weight.time.perf_counter_ns", return_value=0):
            self.assertEqual(worker._read_one(), -400000)
        self.assertEqual(worker.gpio.outputs.count(1), 25)
        self.assertEqual(worker.gpio.outputs[-1], 0)

    def test_delayed_data_or_gain_clock_resets_and_discards_frame(self):
        for pulse in (0, 24):
            with self.subTest(pulse=pulse):
                worker = self.worker()
                times = [0, 1000] * pulse + [0, 70_000]
                with patch("fusion_weight.time.perf_counter_ns", side_effect=times), \
                        patch("fusion_weight.time.sleep") as sleep:
                    with self.assertRaisesRegex(TimeoutError, "sample discarded"):
                        worker._read_one()
                    sleep.assert_called_once_with(.0001)
                self.assertEqual(worker.clock_faults, 1)
                self.assertEqual(worker.gpio.outputs[-1], 0)

    def test_reset_conversions_are_drained_without_entering_weight_history(self):
        worker = self.worker()
        worker.tracker = WeightTracker(-200)
        worker.settle_until = .40
        worker.discarded_settling = 0
        worker.last_error = "reset"
        values = iter([1234567, -7654321, -400000])
        def read():
            value = next(values)
            if value == -400000:
                worker.stopping.set()
            return value
        worker._read_one = read
        with patch("fusion_weight.time.monotonic", side_effect=[.10, .39, .41]):
            worker._run()
        self.assertEqual(worker.discarded_settling, 2)
        self.assertEqual([(row.stamp, row.raw) for row in worker.tracker.rows], [(.41, -400000)])
        self.assertIsNone(worker.last_error)

    def test_clock_reset_marks_a_new_conversion_epoch(self):
        worker = self.worker()
        worker.tracker = WeightTracker(-200)
        worker.tracker.append(-400000, 9.9)
        with patch("fusion_weight.time.perf_counter_ns", side_effect=[0, 70000]), \
                patch("fusion_weight.time.monotonic", return_value=10.), \
                patch("fusion_weight.time.sleep"):
            with self.assertRaises(TimeoutError):
                worker._clock(True)
        self.assertEqual(worker.settle_until, 10.4)
        self.assertEqual(worker.tracker.valid_since, 10.4)
        self.assertIsNone(worker.tracker.current(10.))

    def test_ready_timeout_resets_adc_and_invalidates_previous_plateau(self):
        worker = self.worker()
        worker.tracker = WeightTracker(-200)
        for index in range(5):
            worker.tracker.append(-400000, 9.1 + index * .1)
        with patch.object(worker.gpio, "input", return_value=1), \
                patch.object(worker.stopping, "wait", return_value=False), \
                patch("fusion_weight.time.monotonic", side_effect=[10., 10.2, 11.1, 11.1]), \
                patch("fusion_weight.time.sleep") as sleep:
            with self.assertRaisesRegex(TimeoutError, "ADC reset"):
                worker._read_one()
        sleep.assert_called_once_with(.0001)
        self.assertEqual(worker.ready_timeouts, 1)
        self.assertEqual(worker.adc_resets, 1)
        self.assertAlmostEqual(worker.settle_until, 11.5)
        self.assertIsNone(worker.tracker.current(11.1))
        self.assertEqual(worker.gpio.outputs[-1], 0)

    def test_adc_rail_values_are_rejected_and_invalidate_old_samples(self):
        for value in (0x7fffff, 0x800000):
            with self.subTest(value=value):
                worker = self.worker(value)
                worker.tracker = WeightTracker(-200)
                worker.tracker.append(-400000, 9.9)
                with patch("fusion_weight.time.perf_counter_ns", return_value=0), \
                        patch("fusion_weight.time.monotonic", return_value=10.):
                    with self.assertRaisesRegex(ValueError, "saturated"):
                        worker._read_one()
                self.assertEqual(worker.saturated_samples, 1)
                self.assertFalse(worker.tracker.healthy(10.))
                self.assertIsNone(worker.tracker.current(10.))

    def test_transient_timeout_retries_promptly_and_reader_recovers(self):
        worker = self.worker()
        worker.tracker = WeightTracker(-200)
        worker.settle_until = .40
        worker.last_error = None
        attempts = []
        def read():
            attempts.append(True)
            if len(attempts) == 1:
                raise TimeoutError("reset")
            worker.stopping.set()
            return -400000
        worker._read_one = read
        with patch.object(worker.stopping, "wait", return_value=False) as wait, \
                patch("fusion_weight.time.monotonic", return_value=.41):
            worker._run()
        wait.assert_called_once_with(.005)
        self.assertIsNone(worker.last_error)
        self.assertTrue(worker.tracker.healthy(.41))


class WeightTrackerTest(unittest.TestCase):
    def test_new_stable_tail_does_not_wait_for_earlier_nearby_load_to_expire(self):
        for factor in (-200., 200.):
            for direction, delta in (("add", 39.1), ("remove", -39.1)):
                with self.subTest(factor=factor, direction=direction):
                    tracker = WeightTracker(factor)
                    raw = -400000 + factor * delta
                    for index in range(9):
                        tracker.append(round(raw + factor * 4.5), 10.01 + index * .025)
                    for index in range(17):
                        tracker.append(round(raw + factor * (1 if index % 2 else -1)),
                                       10.235 + index * .025)
                    result = tracker.after(10., -400000, 10.636)
                    self.assertIsNotNone(result)
                    self.assertEqual(result.direction, direction)
                    self.assertAlmostEqual(result.delta_g, delta, delta=1.)
                    self.assertLessEqual(result.spread_g, 5.)

    def test_recent_gap_cannot_be_bridged_by_short_window_inliers(self):
        tracker = WeightTracker(-200)
        for stamp in (10., 10.05, 10.10, 10.40, 10.45):
            tracker.append(-400000, stamp)
        self.assertIsNone(tracker.current(10.46))
        self.assertIsNone(tracker.after(9.9, -407820, 10.46))
        for stamp in (10.50, 10.60, 10.70, 10.80):
            tracker.append(-400000, stamp)
        self.assertEqual(tracker.after(9.9, -407820, 10.81).direction, "remove")

    def test_repeated_spikes_in_short_window_are_not_filtered_into_stability(self):
        tracker = WeightTracker(-200)
        for index in range(9):
            raw = -380000 if index in (1, 4) else -400000
            tracker.append(raw, 10. + index * .06)
        self.assertIsNone(tracker.current(10.49))
        self.assertIsNone(tracker.after(9.9, -407820, 10.49))

    def test_clean_low_rate_signal_can_still_establish_before_and_after(self):
        for interval in (.20, .25):
            with self.subTest(interval=interval):
                tracker = WeightTracker(-200)
                for index in range(5):
                    tracker.append(-400000, 10. + index * interval)
                enter = 10. + 4 * interval + .15
                before = tracker.before(enter)
                self.assertEqual(before, -400000.)
                for index in range(5):
                    tracker.append(-407820, 12. + index * interval)
                now = 12. + 4 * interval + .01
                result = tracker.after(11.8, before, now)
                self.assertEqual(result.direction, "add")
                self.assertAlmostEqual(result.delta_g, 39.1)
                self.assertIsNone(tracker.current(now + .25))

    def test_tracker_rejects_nonfinite_gain_or_thresholds_and_too_few_samples(self):
        for kwargs in (dict(factor=float("nan")), dict(factor=float("inf")),
                       dict(factor=0), dict(min_change_g=float("nan")),
                       dict(stable_spread_g=float("inf")), dict(sample_count=4),
                       dict(sample_count=5.5)):
            with self.subTest(kwargs=kwargs):
                values = dict(factor=-200)
                values.update(kwargs)
                with self.assertRaises(ValueError):
                    WeightTracker(**values)

    def test_adc_reset_cannot_join_old_samples_or_reuse_a_previous_plateau(self):
        tracker = WeightTracker(-200)
        for i in range(5):
            tracker.append(-400000, 9.2 + i * .1)
        tracker.last_settled = (-400000, 9.6, 9.)
        tracker.mark_discontinuity(9.8)
        tracker.append(-400000, 9.81)
        tracker.append(-400000, 9.91)
        self.assertIsNone(tracker.current(9.95))
        self.assertEqual([row.stamp for row in tracker.samples_since(9.0, 10.0)], [9.81, 9.91])
        self.assertIsNone(tracker.before_info(10.1, after_stamp=9.))
        self.assertIsNone(tracker.last_settled)

    def test_add_and_remove_recover_after_reset_with_full_new_stable_window(self):
        for raw, direction in [(-407820, "add"), (-392180, "remove")]:
            with self.subTest(direction=direction):
                tracker = WeightTracker(-200)
                for i in range(5):
                    tracker.append(1000000, 11.25 + i * .1)
                tracker.mark_discontinuity(11.8)
                for i in range(4):
                    tracker.append(raw, 11.81 + i * .1)
                self.assertIsNone(tracker.after(11., -400000, 12.12))
                tracker.append(raw, 12.21)
                result = tracker.after(11., -400000, 12.22)
                self.assertEqual(result.direction, direction)
                self.assertAlmostEqual(abs(result.delta_g), 39.1)
                self.assertEqual(result.spread_g, 0.)

    def test_after_can_confirm_at_650ms_without_weakening_stability(self):
        tracker = WeightTracker(-200)
        for index in range(5):
            tracker.append(-402000, 10.25 + index * .1)
        self.assertEqual(tracker.after(10., -400000, 10.65).direction, "add")
        tracker.append(-405000, 10.66)
        self.assertIsNone(tracker.after(10., -400000, 10.67))

    def test_stable_after_clear_uses_first_complete_plateau_without_fixed_delay(self):
        for raw, direction in ((-407820, "add"), (-392180, "remove")):
            with self.subTest(direction=direction):
                tracker = WeightTracker(-200)
                for i in range(4):
                    tracker.append(raw, 10.01 + i * .1)
                self.assertIsNone(tracker.after(10., -400000, 10.32))
                tracker.append(raw, 10.41)
                self.assertEqual(tracker.after(10., -400000, 10.42).direction, direction)
                self.assertIsNone(tracker.after(10., -400000, 10.7))  # Stale plateau.

    def test_low_rate_isolated_spike_can_use_longer_window_for_current_and_before(self):
        tracker = WeightTracker(-200)
        for i in range(6):
            tracker.append(-380000 if i == 1 else -400000, 10. + i * .12)
        self.assertEqual(tracker.current(10.61).raw, -400000.)
        self.assertEqual(tracker.before(10.8), -400000.)

    def test_longer_window_rejects_multiple_spikes_and_missing_sample_gap(self):
        for rows in ([(10. + i * .12, -380000 if i in (1, 2) else -400000) for i in range(6)],
                     [(stamp, -400000) for stamp in (10., 10.3, 10.42, 10.54, 10.66)]):
            tracker = WeightTracker(-200)
            for stamp, raw in rows:
                tracker.append(raw, stamp)
            self.assertIsNone(tracker.current(rows[-1][0] + .01))

    def test_single_raw_spike_is_ignored_when_recent_tail_is_stable(self):
        tracker = WeightTracker(-200)
        for stamp, raw in ((10.25, -402000), (10.35, -380000),
                           (10.45, -402000), (10.55, -402000),
                           (10.65, -402000), (10.75, -402000),
                           (10.85, -402000)):
            tracker.append(raw, stamp)
        result = tracker.after(10., -400000, 10.85)
        self.assertIsNotNone(result)
        self.assertEqual(result.direction, "add")
        self.assertEqual(result.spread_g, 0.)

    def test_latest_raw_spikes_are_not_hidden_by_old_stable_samples(self):
        tracker = WeightTracker(-200)
        for stamp, raw in ((10.25, -402000), (10.35, -402000),
                           (10.45, -402000), (10.55, -402000),
                           (10.65, -402000), (10.75, -380000),
                           (10.85, -380000)):
            tracker.append(raw, stamp)
        self.assertIsNone(tracker.after(10., -400000, 10.85))

    def test_quick_motion_uses_recent_stable_plateau_before_tof_enter(self):
        tracker = WeightTracker(-200)
        for index in range(8):
            tracker.append(-400000 + index % 2, 8.35 + index * .10)
        for index in range(4):
            tracker.append(-405000 - index * 5000, 9.15 + index * .10)
        baseline, ended = tracker.before_info(9.6)
        self.assertAlmostEqual(baseline, -400000, delta=1)
        self.assertLess(ended, 9.15)

    def test_previous_clear_prevents_reusing_old_cart_weight(self):
        tracker = WeightTracker(-200)
        for index in range(8):
            tracker.append(-400000 + index % 2, 8.35 + index * .10)
        for index in range(4):
            tracker.append(-405000 - index * 5000, 9.15 + index * .10)
        self.assertIsNone(tracker.before(9.6, after_stamp=9.0))

    def test_quick_next_event_uses_confirmed_weight_with_fresh_matching_sample(self):
        tracker = WeightTracker(-200)
        for index in range(7):
            tracker.append(-400000 + index % 2, 8.4 + index * .1)
        first_before = tracker.before(9.2)
        self.assertIsNotNone(first_before)
        for index in range(7):
            tracker.append(-420000 + index % 2, 9.7 + index * .1)
        first_result = tracker.after(9.5, first_before, 10.4)
        self.assertEqual(first_result.direction, "add")
        # Chi co 2 mau sau CLEAR: qua ngan de tu tao plateau 0.35s.
        tracker.append(-420001, 11.51)
        tracker.append(-420000, 11.61)
        next_before = tracker.before(11.8, after_stamp=9.5)
        self.assertAlmostEqual(next_before, -420000, delta=1)
        for index in range(7):
            tracker.append(-400000 + index % 2, 12.2 + index * .1)
        second_result = tracker.after(12.0, next_before, 12.9)
        self.assertEqual(second_result.direction, "remove")
        self.assertLess(second_result.delta_g, -99)

    def test_cached_weight_is_not_reused_if_recent_sample_disagrees(self):
        tracker = WeightTracker(-200)
        tracker.last_settled = (-420000, 10.2, 9.5)
        tracker.append(-420000, 10.51)
        tracker.append(-400001, 10.61)
        self.assertIsNone(tracker.before(10.8, after_stamp=9.5))

    def test_stable_samples_immediately_after_previous_clear_can_be_next_baseline(self):
        tracker = WeightTracker(-200)
        for index in range(5):
            tracker.append(-420000 + index % 2, 10.0 + index * .1)
        self.assertAlmostEqual(tracker.before(10.6, after_stamp=10.0),
                               -420000, delta=1)

    def test_ten_gram_threshold_accepts_both_directions(self):
        tracker = WeightTracker(-200, min_change_g=10)
        for index in range(6):
            tracker.append(-402000, 10.3 + index * .1)
        self.assertEqual(tracker.after(10.0, -400000, 10.9).direction, "add")
        self.assertEqual(tracker.after(10.0, -404000, 10.9).direction, "remove")

    def test_quick_remove_uses_frozen_plateau_and_detects_negative_change(self):
        tracker = WeightTracker(-200)
        for index in range(8):
            tracker.append(-420000 + index % 2, 8.35 + index * .10)
        for index in range(4):
            tracker.append(-418000 + index * 4000, 9.15 + index * .10)
        baseline = tracker.before(9.6)
        self.assertIsNotNone(baseline)
        for index in range(7):
            tracker.append(-400000 + index % 2, 10.4 + index * .10)
        result = tracker.after(10.1, baseline, 11.0)
        self.assertEqual(result.direction, "remove")
        self.assertLess(result.delta_g, -90)

    def test_no_stable_plateau_still_rejects_event(self):
        tracker = WeightTracker(-200)
        for index in range(15):
            tracker.append(-400000 + index * 3000, 8.1 + index * .10)
        self.assertIsNone(tracker.before(9.6))

    def test_trace_before_shows_when_load_started_without_mutating_samples(self):
        tracker = WeightTracker(-200)
        for stamp, raw in ((8.5, -400000), (8.9, -400010),
                           (9.2, -400020), (9.5, -420000),
                           (9.65, -420100)):
            tracker.append(raw, stamp)
        trace = tracker.trace_before(9.6)
        self.assertIn("-0.10s:+100.0g", trace)
        self.assertEqual(len(tracker.rows), 5)

    def test_provisional_remove_starts_ai_before_stable_weight_decision(self):
        tracker = WeightTracker(-208.674, min_change_g=10, stable_spread_g=5)
        baseline = -420000
        tracker.append(-414000, 10.61)
        tracker.append(-413950, 10.72)
        self.assertEqual(tracker.provisional_direction(10.5, baseline, 10.72),
                         "remove")
        self.assertIsNone(tracker.after(10.5, baseline, 10.72))

    def test_provisional_direction_ignores_small_scale_noise(self):
        tracker = WeightTracker(-208.674, min_change_g=10, stable_spread_g=5)
        tracker.append(-400500, 10.61)
        tracker.append(-400450, 10.72)
        self.assertIsNone(tracker.provisional_direction(10.5, -400000, 10.72))

    def test_negative_calibration_factor_gives_correct_direction(self):
        tracker = WeightTracker(-208.674, min_change_g=10, stable_spread_g=5)
        for index, raw in enumerate((-399105, -399101, -399110, -399107,
                                     -399103, -399105, -399106)):
            tracker.append(raw, 8.8 + index * .1)
        before = tracker.before(9.6)
        self.assertIsNotNone(before)
        for index, raw in enumerate((-419900, -419960, -419950, -419970,
                                     -419955, -419960)):
            tracker.append(raw, 10.8 + index * .1)
        result = tracker.after(10.5, before, 11.4)
        self.assertEqual(result.direction, "add")
        self.assertGreater(result.delta_g, 90)

    def test_unstable_after_does_not_decide(self):
        tracker = WeightTracker(-208.674, stable_spread_g=5)
        for index, raw in enumerate((-401000, -405000, -400000, -408000, -399000)):
            tracker.append(raw, 10.8 + index * .1)
        self.assertIsNone(tracker.after(10.5, -399105, 11.3))


class WeightFusionTest(unittest.TestCase):
    def buffered_second_milk(self, gate_rows=(), exit_rows=(), exit_ambiguous=False):
        engine = FusionCoordinator(CATALOG, Policy(require_weight=True))
        engine.tof_edge("enter", 10., None, Counter({"milk": 1, "wet": 1, "pho": 1}))
        for row in gate_rows:
            engine.gate_observation(row)
        engine.tof_edge("clear", 10.9, None, None)
        engine.exit_observation(10.9, {"sua Vina": list(exit_rows)},
                                ambiguous=exit_ambiguous, raw_clear_at=10.35)
        engine.tof_edge("enter", 11.3, None, None)
        engine.tof_edge("clear", 12.35, None, None)
        engine.exit_observation(12.35, {}, raw_clear_at=11.75)
        engine.weight_observation(12.35, "add", 196.2)
        engine.gate_batch_processed("clear", 12.35)
        engine.basket_observation(Counter({"sua Vina": 2,
                                          "giay uot": 1, "pho goi": 1}),
                                  12.8, {"sua Vina": .95, "giay uot": .94,
                                         "pho goi": .94})
        return engine

    def test_6f78f5fe_second_milk_uses_retained_exit_evidence(self):
        rows = (GateObservation(10.1, "sua Vina", .83, True),
                GateObservation(10.2, "sua Vina", .89, True))
        engine = self.buffered_second_milk((rows[1],), rows)
        self.assertEqual(engine.event.crossing.hand_hits("sua Vina"), 1)
        self.assertEqual(engine.event.exit_evidence.hand_hits("sua Vina"), 2)
        decision = engine.tick(12.9)
        self.assertEqual((decision.action, decision.barcode), ("add", "milk"))
        self.assertEqual(decision.delta_weight_g, 196.2)
        self.assertIn("cart_post+backend_inventory", decision.evidence)

    def test_same_frame_in_enter_and_exit_is_not_two_votes(self):
        row = GateObservation(10.2, "sua Vina", .89, True)
        engine = self.buffered_second_milk((row,), (row,))
        self.assertIsNone(engine.tick(14.))
        self.assertEqual(engine.event.pending_scan[0], "add")

    def test_different_enter_exit_frames_can_supply_two_votes(self):
        engine = self.buffered_second_milk(
            (GateObservation(10.2, "sua Vina", .89, True),),
            (GateObservation(10.1, "sua Vina", .83, True),))
        self.assertEqual(engine.tick(12.9).barcode, "milk")

    def test_expired_exit_frame_cannot_supply_missing_vote(self):
        row = GateObservation(10.2, "sua Vina", .89, True)
        engine = self.buffered_second_milk((row,), (row,))
        engine.event.exit_evidence.add(GateObservation(8., "sua Vina", .97, True))
        self.assertIsNone(engine.tick(14.))
        self.assertEqual(engine.event.pending_scan[0], "add")

    def test_conflicting_or_ambiguous_exit_does_not_confirm_add(self):
        rows = (GateObservation(10.1, "sua Vina", .83, True),
                GateObservation(10.2, "sua Vina", .89, True))
        engine = self.buffered_second_milk((rows[1],), rows, exit_ambiguous=True)
        self.assertIsNone(engine.tick(14.))
        self.assertEqual(engine.event.pending_scan[0], "add")
        engine = self.buffered_second_milk(
            (GateObservation(10.2, "giay uot", .95, True),), rows)
        self.assertIsNone(engine.tick(14.))
        self.assertEqual(engine.event.pending_scan[0], "add")

    def test_old_frames_from_long_interaction_do_not_confirm_new_add(self):
        rows = (GateObservation(10.1, "sua Vina", .83, True),
                GateObservation(10.2, "sua Vina", .89, True))
        engine = self.buffered_second_milk(rows, rows)
        engine.event.clear_at = 16.
        engine.event.post_at = 16.5
        self.assertIsNone(engine.add_without_baseline_label(engine.event))

    def reveal_event(self, before, after, cart, gate_score=.92, gate_hits=2):
        catalog = dict(CATALOG, g7={"class": "CAFEG7", "name": "G7"},
                       snack={"class": "BIMBIMPOCA", "name": "Poca"})
        engine = FusionCoordinator(catalog, Policy(require_weight=True))
        engine.tof_edge("enter", 10., Counter(before), Counter(cart))
        for index in range(gate_hits):
            engine.gate_observation(GateObservation(10.1 + index * .1,
                                                    "sua Vina", gate_score, True))
        engine.gate_hint(10.2, "sua Vina", gate_score)
        engine.tof_edge("clear", 10.5, None, None)
        engine.weight_observation(10.5, "add", 198.9)
        engine.gate_batch_processed("clear", 10.5)
        engine.basket_observation(Counter(after), 10.9,
                                  {label: .95 for label in after})
        return engine

    def test_first_milk_log_does_not_add_revealed_g7_or_pho(self):
        engine = self.reveal_event(
            {"BIMBIMPOCA": 1},
            {"BIMBIMPOCA": 1, "CAFEG7": 1, "pho goi": 1, "sua Vina": 1},
            {"snack": 1, "g7": 1, "pho": 1, "wet": 1})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "milk"))

    def test_second_milk_log_does_not_add_revealed_puri(self):
        engine = self.reveal_event(
            {"BIMBIMPOCA": 1, "CAFEG7": 1, "pho goi": 1, "sua Vina": 1},
            {"BIMBIMPOCA": 1, "CAFEG7": 1, "pho goi": 1,
             "sua Vina": 2, "giay uot": 1},
            {"snack": 1, "g7": 1, "pho": 1, "wet": 1, "milk": 1},
            gate_score=.81, gate_hits=1)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "milk"))

    def test_reveals_are_not_ignored_when_quantity_exceeds_backend(self):
        engine = self.reveal_event(
            {"BIMBIMPOCA": 1}, {"BIMBIMPOCA": 1, "CAFEG7": 2, "sua Vina": 1},
            {"snack": 1, "g7": 1})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "scan_required:multiple_or_conflicting_items")
        self.assertTrue(engine.scan_locked)

    def test_carried_existing_sku_is_not_discarded_as_a_reveal(self):
        engine = self.reveal_event(
            {}, {"CAFEG7": 1, "sua Vina": 1}, {"g7": 1})
        engine.gate_observation(GateObservation(10.2, "CAFEG7", .95, True))
        engine.gate_observation(GateObservation(10.3, "CAFEG7", .95, True))
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "scan_required:multiple_or_conflicting_items")
        self.assertTrue(engine.scan_locked)

    def missing_before_add(self, after=None, cart=None, carried=("giay uot",)):
        engine = FusionCoordinator(CATALOG, Policy(require_weight=True, gate_hits=1))
        engine.tof_edge("enter", 10., None, Counter(cart or {"milk": 1}))
        for label in carried:
            engine.gate_observation(GateObservation(10.15, label, .97, True))
            engine.gate_observation(GateObservation(10.30, label, .96, True))
        engine.tof_edge("clear", 10.5, None, None)
        engine.weight_observation(10.5, "add", 85.5)
        engine.gate_batch_processed("clear", 10.5)
        counts = Counter(after if after is not None else {"giay uot": 1, "sua Vina": 1})
        engine.basket_observation(counts, 10.9, {label: .94 for label in counts})
        return engine

    def test_puri_log_add_survives_missing_cam0_before(self):
        engine = self.missing_before_add()
        self.assertFalse(engine.event.baseline_valid)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "wet"))
        self.assertIn("cart_post+backend_inventory", decision.evidence)

    def test_missing_before_add_keeps_hidden_locked_products(self):
        engine = self.missing_before_add(after={"giay uot": 1})
        self.assertEqual(engine.tick(11.).barcode, "wet")
        self.assertEqual(engine.event.cart_before, Counter({"milk": 1}))

    def test_missing_before_add_rejects_unsupported_quantity_or_identity(self):
        cases = (
            ({"giay uot": 2}, None, ("giay uot",)),
            ({"giay uot": 1}, {"wet": 1}, ("giay uot",)),
            ({"giay uot": 1, "pho goi": 1}, None, ("giay uot",)),
            ({"giay uot": 1}, None, ("giay uot", "pho goi")),
            ({"giay uot": 1}, None, ()),
        )
        for after, cart, carried in cases:
            with self.subTest(after=after, cart=cart, carried=carried):
                engine = self.missing_before_add(after, cart, carried)
                self.assertIsNone(engine.tick(12.1))
                self.assertEqual(engine.event.pending_scan,
                                 ("add", None, "cam0_before_unavailable_add"))

    def test_missing_before_add_waits_for_scale_and_clear_screen(self):
        engine = self.missing_before_add()
        engine.event.weight_direction = None
        self.assertIsNone(engine.tick(11.))
        engine.weight_observation(10.5, "add", 85.5)
        engine.event.clear_processed = False
        self.assertIsNone(engine.tick(11.))
        engine.gate_batch_processed("clear", 10.5)
        self.assertEqual(engine.tick(11.).barcode, "wet")

    def test_missing_before_does_not_add_for_rearrangement_or_negative_scale(self):
        engine = self.missing_before_add()
        engine.weight_observation(10.5, "unchanged", 2.)
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "rearrangement_no_weight_change")
        engine = self.missing_before_add()
        engine.weight_observation(10.5, "remove", -85.5)
        engine.exit_observation(10.5, {})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.event.pending_scan[0], "remove")

    def test_remove_freshness_uses_raw_clear_not_three_sensor_debounce(self):
        for evidence_at, accepted in ((10.8, True), (10.1, False)):
            with self.subTest(evidence_at=evidence_at):
                engine = FusionCoordinator(CATALOG, Policy(require_weight=True,
                                                           gate_hits=1))
                engine.tof_edge("enter", 10., Counter(), Counter({"milk": 1}))
                engine.tof_edge("clear", 11.6, None, None)
                engine.weight_observation(11.6, "remove", -190)
                engine.exit_observation(11.6, {"sua Vina": [
                    GateObservation(evidence_at, "sua Vina", .95, True)]},
                    raw_clear_at=11.)
                decision = engine.tick(12.)
                if accepted:
                    self.assertEqual((decision.action, decision.barcode),
                                     ("remove", "milk"))
                else:
                    self.assertIsNone(decision)
                    self.assertEqual(engine.event.state, "pending_scan")

    def test_fast_add_screen_requires_single_visible_confident_item(self):
        from gm65_tof_dual_online_v2 import clean_add_label
        engine = self.engine({}, {}, {"pho goi": 1}, "add", 79)
        self.assertEqual(clean_add_label(engine.event, CATALOG), "pho goi")
        engine.event.post_scores["pho goi"] = .85
        self.assertIsNone(clean_add_label(engine.event, CATALOG))
        engine.event.post_scores["pho goi"] = .95
        engine.event.baseline["giay uot"] = 1
        self.assertIsNone(clean_add_label(engine.event, CATALOG))
        engine.event.baseline.clear()
        engine.event.enters = 2
        self.assertIsNone(clean_add_label(engine.event, CATALOG))

    def engine(self, before, cart, after, direction, delta):
        engine = FusionCoordinator(CATALOG, Policy(require_weight=True))
        engine.tof_edge("enter", 10., Counter(before), Counter(cart))
        engine.tof_edge("clear", 10.5, None, None)
        engine.gate_batch_processed("clear", 10.5)
        engine.weight_observation(10.5, direction, delta)
        engine.basket_observation(Counter(after), 10.9,
                                  {label: .95 for label in after})
        return engine

    def test_add_pho_over_wipes_despite_old_item_at_rim(self):
        engine = self.engine({"giay uot": 1, "sua Vina": 1},
                             {"wet": 1, "milk": 1},
                             {"pho goi": 1, "sua Vina": 1}, "add", 65)
        engine.gate_observation(GateObservation(10.2, "pho goi", .91, True))
        engine.gate_observation(GateObservation(10.3, "giay uot", .90, True))
        engine.gate_ambiguity(10.3)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.4, "giay uot", .92, True)]})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))
        self.assertEqual(decision.delta_weight_g, 65)
        self.assertEqual(engine.event.locked_hidden, Counter({"giay uot": 1}))

    def test_cover_add_ignores_third_class_hint_not_carried(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1},
                             {"pho goi": 1}, "add", 79)
        engine.gate_observation(GateObservation(10.2, "pho goi", .94, True))
        engine.gate_observation(GateObservation(10.3, "sua Vina", .84, False))
        engine.gate_hint(10.3, "sua Vina", .84)
        self.assertEqual(engine.tick(11.).barcode, "pho")

    def test_remove_hidden_milk_uses_cam2_not_cam0(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1, "milk": 1},
                             {"giay uot": 1}, "remove", -180)
        engine.exit_observation(10.5, {"sua Vina": [
            GateObservation(10.42, "sua Vina", .93, True)]})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("remove", "milk"))

    def test_negative_scale_keeps_remove_when_hand_exits_empty(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1},
                             {"giay uot": 1}, "remove", -96)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.16, "giay uot", .98, True)]},
            empty_hand_at=10.40)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("remove", "wet"))

    def test_rearrangement_never_changes_cart(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1}, {}, "unchanged", 2)
        engine.exit_observation(10.5, {"giay uot": [
            GateObservation(10.42, "giay uot", .95, True)]})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "rearrangement_no_weight_change")

    def test_negative_weight_without_cam2_identity_requires_scan(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1}, {}, "remove", -30)
        engine.exit_observation(10.5, {})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.event.state, "pending_scan")
        self.assertEqual(engine.event.pending_scan[2], "cam2_outward_unconfirmed")

    def test_no_weight_result_cannot_mutate_cart(self):
        engine = self.engine({}, {}, {"pho goi": 1}, "add", 65)
        engine.event.weight_direction = None
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.event.state, "observing")

    def test_two_new_product_classes_are_not_silently_counted_as_one(self):
        engine = self.engine({}, {}, {"pho goi": 1}, "add", 90)
        engine.gate_observation(GateObservation(10.2, "pho goi", .91, True))
        engine.gate_observation(GateObservation(10.3, "sua Vina", .90, True))
        engine.gate_observation(GateObservation(10.4, "sua Vina", .92, True))
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "scan_required:multiple_or_conflicting_items")
        self.assertTrue(engine.scan_locked)

    def test_real_log_pho_add_ignores_wipes_false_hint_without_hand(self):
        engine = self.engine({}, {}, {"pho goi": 1}, "add", 79)
        engine.gate_observation(GateObservation(10.2, "pho goi", .94, True))
        engine.gate_observation(GateObservation(10.3, "giay uot", .83, False))
        engine.gate_hint(10.3, "giay uot", .83)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))

    def test_cam2_can_add_one_item_when_cam0_misses_it(self):
        engine = self.engine({"giay uot": 1}, {"wet": 1},
                             {"giay uot": 1}, "add", 70)
        engine.gate_observation(GateObservation(10.2, "pho goi", .91, True))
        engine.gate_observation(GateObservation(10.3, "pho goi", .92, True))
        engine.exit_observation(10.5, {})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))

    def test_positive_weight_without_identity_requests_scan_at_timeout(self):
        engine = self.engine({}, {}, {}, "add", 97)
        engine.exit_observation(10.5, {})
        engine.event.post_final = False
        self.assertIsNone(engine.tick(22.1))
        self.assertEqual(engine.event.pending_scan,
                         ("add", None, "weight_add_identity_unconfirmed"))

    def test_second_unit_can_be_added_when_first_is_hidden(self):
        engine = self.engine({}, {"milk": 1}, {"sua Vina": 1}, "add", 180)
        engine.gate_observation(GateObservation(10.2, "sua Vina", .91, True))
        self.assertEqual(engine.tick(11.).barcode, "milk")


if __name__ == "__main__":
    unittest.main()
