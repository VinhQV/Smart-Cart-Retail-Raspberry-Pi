from runtime_paths import PI_DIR
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(PI_DIR.parent / "v3"))
from local_result import LocalResult, load_weights
from fusion_hardware import FramePacket
from fusion_weight import WeightTracker


LABEL = "BIMBIMPOCA"
FRAME = np.zeros((480, 640, 3), np.uint8)


class LocalResultTest(unittest.TestCase):
    def test_exhausted_recovery_releases_unknown_item_without_fixed_eight_second_wait(self):
        result, tracker = self.prepare()
        result.recovery_grace = .5
        result.clear(10.8)
        self.assertIsNotNone(result.tick(tracker, 11.41, True, recovery_complete=True))
        outcome = result.take_outcome()
        self.assertFalse(outcome.identified)
        self.assertEqual(outcome.direction, 'add')
        self.assertEqual(result.confirmed_actions, {'add': 0, 'remove': 0})

    def test_exhaustion_does_not_cut_short_pending_ai_or_blocked_tof(self):
        for complete, clear in ((False, True), (True, False)):
            result, tracker = self.prepare()
            result.recovery_grace = .5
            result.clear(10.8)
            self.assertIsNone(result.tick(tracker, 11.41, clear, recovery_complete=complete))
            self.assertIsNotNone(result.event)

    def test_exhaustion_does_not_close_before_delayed_product_lands(self):
        result, tracker = self.prepare(0.)
        result.recovery_grace = .5
        result.clear(10.8)
        self.observe(result, 'cart', score=.6)
        self.assertIsNone(result.tick(tracker, 11.41, True, recovery_complete=True))
        self.assertIsNotNone(result.event)

    def test_confirmed_action_counts_increment_once_and_exclude_unconfirmed_turns(self):
        for delta,direction in ((39.1,'add'),(-39.1,'remove')):
            result,tracker = self.prepare(delta)
            self.observe(result,'cart')
            self.observe(result,'gate',stamp=10.6)
            result.clear(10.8)
            self.assertIsNotNone(result.tick(tracker,11.41,True))
            self.assertEqual(result.confirmed_actions[direction],1)
            self.assertEqual(sum(result.confirmed_actions.values()),1)
            self.assertIsNone(result.tick(tracker,11.42,True))
            self.assertEqual(sum(result.confirmed_actions.values()),1)
        result,tracker = self.prepare(0.)
        result.event.cameras.update(('cart','gate'))
        result.clear(10.8)
        result.tick(tracker,11.41,True,recovery_complete=True)
        self.assertEqual(result.confirmed_actions,{'add':0,'remove':0})

    def test_transient_tof_gap_without_plateau_preserves_before_and_confirms_same_action(self):
        result,tracker = self.prepare()
        result.transient_clear_seconds = .35
        result.clear(10.2)
        text = result.enter(10.3,tracker)
        self.assertIn('RESUME',text)
        self.assertEqual(result.number,1)
        self.assertEqual(result.event.before_raw,-400000)
        self.assertEqual(result.event.started,10.)
        self.assertIsNone(result.event.clear_at)
        self.observe(result,'cart',stamp=10.4)
        self.observe(result,'gate',stamp=10.6)
        result.clear(10.8)
        self.assertIn('BỎ VÀO',result.tick(tracker,11.41,True))

    def test_transient_gap_cannot_bridge_transport_fault_or_invalid_identity(self):
        for kind in ('reset','invalid','long'):
            result,tracker = self.prepare()
            result.transient_clear_seconds = .35
            result.clear(10.2)
            if kind == 'reset':
                tracker.mark_discontinuity(10.25)
            if kind == 'invalid':
                result.invalidate('camera failure')
            result.enter(10.7 if kind == 'long' else 10.3,tracker)
            self.assertEqual(result.number,2)
            self.assertFalse(result.event.labels)

    def test_distinct_post_clear_stable_load_is_not_merged_with_next_action(self):
        result,tracker = self.prepare()
        result.transient_clear_seconds = .7
        result.clear(10.5)
        for stamp in (10.51,10.61,10.71,10.81,10.91,11.01):
            tracker.append(-407820,stamp)
        result.enter(11.2,tracker)
        self.assertEqual(result.number,2)
        self.assertEqual(result.event.before_raw,-407820)

    def test_trace_explains_rounded_point_65_that_does_not_reach_support_threshold(self):
        import io
        from contextlib import redirect_stdout
        result,tracker = self.prepare()
        result.trace = True
        self.observe(result,'gate')
        output = io.StringIO()
        with redirect_stdout(output):
            self.observe(result,'cart',score=.64988,stamp=10.6)
        self.assertEqual(result.identity_hits(LABEL),1)
        self.assertIn('score=0.64988 < support=0.65',output.getvalue())
        self.observe(result,'cart',score=.65,stamp=10.6)
        self.assertEqual(result.identity_hits(LABEL),2)

    def test_slow_passage_waits_for_clear_and_requires_late_identity_refresh(self):
        result,tracker = self.prepare()
        result.max_duration,result.identity_max_clear_age = 30.,1.5
        self.observe(result,'cart',stamp=10.4)
        self.observe(result,'gate',stamp=10.6)
        self.assertIsNone(result.tick(tracker,24.,False)) # holding for 14s does not time out
        result.clear(25.)
        for stamp in (25.1,25.2,25.3,25.4,25.5):
            tracker.append(-407820,stamp)
        self.assertFalse(result.identity_ready())
        self.assertIsNone(result.tick(tracker,25.51,True))
        self.assertIn('cuối lượt chậm',result.status)
        result.observe('cart',FramePacket(100,24.8,FRAME),[((100,100,100,100),0,.9)],
                       25.51,buffer_token=1)
        self.assertTrue(result.identity_ready())
        self.assertIn('BỎ VÀO',result.tick(tracker,25.51,True))

    def prepare(self, delta=39.1):
        tracker = WeightTracker(-200)
        for stamp in (8.8, 9., 9.2, 9.4, 9.6, 9.8):
            tracker.append(-400000, stamp)
        result = LocalResult({LABEL: 39.1, "pho goi": 79.8})
        result.enter(10., tracker)
        for stamp in (11., 11.1, 11.2, 11.3, 11.4):
            tracker.append(round(-400000 + tracker.factor*delta), stamp)
        return result, tracker

    def observe(self, result, source="cart", label=LABEL, score=.9, stamp=10.4):
        packet = FramePacket(1, stamp, FRAME)
        rows = [((100, 100, 100, 100), 0, score), ((90, 90, 50, 50), 10, .9)] if source == "cart" else [
            (label, score, (100, 100, 200, 200)), ("tay", .9, (90, 90, 140, 140))]
        result.observe(source, packet, rows, 10.9)

    def test_first_qualified_identity_plus_both_views_and_stable_scale_confirms_once(self):
        result, tracker = self.prepare()
        self.observe(result)
        result.observe("gate", FramePacket(2, 10.5, FRAME), [("tay", .9, (0, 0, 50, 50))], 10.9)
        result.clear(10.8)
        self.assertIsNone(result.tick(tracker, 11.41, True))
        self.observe(result, score=.74, stamp=10.6)
        message = result.tick(tracker, 11.41, True)
        self.assertIn("BỎ VÀO: BIMBIMPOCA", message)
        self.assertIn("+39.1 g", message)
        self.assertIsNone(result.tick(tracker, 11.41, True))

    def test_single_camera_result_is_provisional_until_other_view_checked(self):
        result, tracker = self.prepare()
        self.observe(result)
        result.clear(10.8)
        self.assertIsNone(result.tick(tracker, 11.41, True))
        self.assertIn("camera còn lại", result.status)

    def test_conflicting_camera_identity_is_not_resolved_by_weight(self):
        result, tracker = self.prepare()
        self.observe(result)
        self.observe(result, "gate", "pho goi")
        result.clear(10.8)
        self.assertIsNone(result.tick(tracker, 11.41, True))
        self.assertIn("khác sản phẩm", result.status)

    def test_wrong_weight_cannot_confirm_high_confidence_identity(self):
        result, tracker = self.prepare(100)
        self.observe(result)
        self.observe(result, "gate")
        result.clear(10.8)
        self.assertIsNone(result.tick(tracker, 11.41, True))
        self.assertIn("không khớp", result.status)

    def test_holding_hand_in_tof_and_unstable_weight_never_confirm(self):
        result, tracker = self.prepare()
        self.observe(result); self.observe(result, "gate"); result.clear(10.8)
        self.assertIsNone(result.tick(tracker, 11.41, False))
        self.assertIsNone(result.tick(tracker, 11.01, True))

    def test_stale_ai_low_score_and_hand_only_do_not_name_a_product(self):
        result, tracker = self.prepare()
        self.observe(result, score=.6)
        result.observe("gate", FramePacket(3, 8, FRAME), [(LABEL, .99, (0, 0, 50, 50))], 10.9)
        result.clear(10.8)
        self.assertIsNone(result.tick(tracker, 11.41, True))
        self.assertFalse(result.event.labels)

    def test_adc_reset_and_camera_failure_invalidate_passage(self):
        for kind in ("adc", "camera"):
            result, tracker = self.prepare()
            self.observe(result); self.observe(result, "gate"); result.clear(10.8)
            if kind == "adc":
                tracker.valid_since = 10.2
            else:
                result.invalidate("Camera mất kết nối")
            message = result.tick(tracker, 11.41, True)
            if kind == "adc":
                self.assertIn("reset", message)
                self.assertIsNone(result.event)
            else:
                self.assertIsNone(message)
            self.assertIn("reset" if kind == "adc" else "mất kết nối", result.status)

    def test_remove_and_unchanged_are_distinct_from_add(self):
        for delta, word in ((-39.1, "LẤY RA"), (0., "KHÔNG THAY ĐỔI")):
            result, tracker = self.prepare(delta)
            if delta:
                self.observe(result); self.observe(result, "gate")
            else:
                result.event.cameras = {"cart", "gate"}
            result.clear(10.8)
            self.assertIn(word, result.tick(tracker, 11.41, True, recovery_complete=True))

    def test_weak_product_or_pending_buffer_prevents_premature_no_change(self):
        result, tracker = self.prepare(0.)
        result.event.cameras = {"cart","gate"}
        result.clear(10.8)
        self.assertIsNone(result.tick(tracker,11.41,True))
        self.observe(result,score=.77,stamp=10.4)
        self.assertIsNone(result.tick(tracker,11.41,True,recovery_complete=True))
        self.assertIsNotNone(result.event)

    def test_recognized_product_with_zero_change_waits_for_landing(self):
        result, tracker = self.prepare(0.)
        self.observe(result); self.observe(result, "gate"); result.clear(10.8)
        self.assertIsNone(result.tick(tracker, 11.41, True))
        self.assertIsNotNone(result.event)
        self.assertIn("đặt xuống", result.status)

    def test_missing_before_baseline_does_not_invent_zero(self):
        result = LocalResult({LABEL: 39.1})
        tracker = WeightTracker(-200)
        result.enter(10., tracker)
        self.observe(result); self.observe(result, "gate"); result.clear(10.8)
        self.assertIn("Thiếu mốc", result.tick(tracker, 11.41, True))
        self.assertIsNone(result.event)
        self.assertIn("Thiếu mốc", result.status)

    def test_fresh_idle_plateau_is_used_only_with_matching_recent_pre_enter_samples(self):
        result, tracker = self.prepare()
        result.event = None
        result.remember_ready(tracker, 9.81)
        with patch.object(tracker, "before_info", return_value=None):
            result.enter(10., tracker)
        self.assertEqual(result.event.before_raw, -400000)

    def test_cached_before_cannot_cross_adc_reset_or_changed_pre_enter_samples(self):
        for kind in ("reset", "change", "stale"):
            result, tracker = self.prepare()
            result.event = None
            result.remember_ready(tracker, 9.81)
            if kind == "reset":
                tracker.mark_discontinuity(9.9)
            elif kind == "change":
                tracker.append(-407820, 9.85)
            with patch.object(tracker, "before_info", return_value=None):
                result.enter(12. if kind == "stale" else 10., tracker)
            self.assertIsNone(result.event.before_raw)

    def test_duplicate_enter_without_clear_keeps_baseline(self):
        result, tracker = self.prepare()
        baseline = result.event.before_raw
        result.enter(11., tracker)
        self.assertEqual(result.event.before_raw, baseline)
        self.assertIsNone(result.event.clear_at)
        result.clear(10.8)
        result.event.cameras = {"cart", "gate"}
        self.assertIsNone(result.tick(tracker, 11.41, True))
        self.assertIn("Chưa nhận diện", result.status)

    def test_remove_add_remove_cannot_merge_into_one_18_second_event(self):
        result, tracker = self.prepare()
        self.observe(result)
        result.clear(10.8)
        # The first add lacks a second identity frame; a new physical action starts.
        for stamp in (11.5, 11.6, 11.7, 11.8, 11.9):
            tracker.append(-407820, stamp)
        previous = result.enter(12., tracker)
        self.assertIn("đóng lượt cũ", previous)
        self.assertEqual(result.event.number, 2)
        self.assertEqual(result.event.before_raw, -407820)
        self.assertFalse(result.event.labels)
        result.observe("cart", FramePacket(2, 12.3, FRAME), [((100,100,100,100),0,.9)], 12.7)
        result.observe("gate", FramePacket(3, 12.5, FRAME), [(LABEL,.9,(100,100,200,200))], 12.7)
        result.clear(12.8)
        for stamp in (13., 13.1, 13.2, 13.3, 13.4):
            tracker.append(-400000, stamp)
        self.assertIn("LẤY RA", result.tick(tracker, 13.41, True))
        result.enter(14., tracker)
        self.assertEqual(result.event.number, 3)
        self.assertEqual(result.event.before_raw, -400000)
        self.assertFalse(result.event.labels)

    def test_previous_clear_bounds_new_baseline_and_old_buffer_token(self):
        result, tracker = self.prepare()
        result.clear(10.8)
        result.enter(11., tracker)
        self.assertIsNone(result.event.before_raw)  # old pre-add plateau is not baseline for new action
        result.observe("cart", FramePacket(1,10.7,FRAME), [((1,1,50,50),0,.99)], 11., buffer_token=1)
        self.assertFalse(result.event.labels)

    def test_absolute_deadline_stops_stuck_tof_event(self):
        result, tracker = self.prepare()
        message = result.tick(tracker, 22.01, False)
        self.assertIn("Quá thời gian", message)
        self.assertIsNone(result.event)

    def test_adc_fault_ends_passage_and_next_enter_gets_new_baseline_and_identity(self):
        result, tracker = self.prepare()
        self.observe(result)
        tracker.mark_discontinuity(10.2)
        result.clear(10.8)
        self.assertIn("reset", result.tick(tracker, 11.41, True))
        self.assertIsNone(result.event)
        for stamp in (11.5, 11.6, 11.7, 11.8, 11.9):
            tracker.append(-407820, stamp)
        result.enter(12., tracker)
        self.assertEqual(result.event.number, 2)
        self.assertEqual(result.event.before_raw, -407820)
        self.assertEqual(result.event.labels, {})

    def test_shipped_weights_match_recorded_user_measurements(self):
        values = load_weights(PI_DIR.parent / "v3/product_weights.json")
        original = load_weights(PI_DIR.parent / "tools/measured_product_weights.json")
        self.assertEqual(values, original)


if __name__ == "__main__":
    unittest.main()
