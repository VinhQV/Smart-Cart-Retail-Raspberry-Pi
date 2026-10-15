from runtime_paths import PI_DIR
import unittest
from collections import Counter

from fusion_core import FusionCoordinator, GateObservation, Policy, StableBasket
from fusion_hardware import RangeGate


BARCODE = "8936040077271"
CATALOG = {BARCODE: {"class": "giay uot", "name": "Khan uot"}}


def observed(coordinator, start=10.):
    coordinator.gate_observation(GateObservation(start + .10, "giay uot", .93, True))
    coordinator.gate_observation(GateObservation(start + .18, "giay uot", .95, True))


class FusionTest(unittest.TestCase):
    def test_real_log_wipes_add_over_milk_with_cam2_hint_064(self):
        catalog = {"wet": {"class": "giay uot", "name": "Puri"},
                   "milk": {"class": "sua Vina", "name": "Vinamilk"}}
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10., Counter({"sua Vina": 2}),
                        Counter({"milk": 2}))
        engine.gate_hint(10.1, "giay uot", .64)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1, "sua Vina": 1}),
                                  10.7, {"giay uot": .94})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "wet"))
        self.assertEqual(engine.event.crossing.hits("giay uot"), 0)
        self.assertEqual(engine.event.locked_hidden, Counter({"sua Vina": 2}))

    def test_low_cam2_hint_does_not_create_occluded_add(self):
        catalog = {"wet": {"class": "giay uot", "name": "Puri"},
                   "milk": {"class": "sua Vina", "name": "Vinamilk"}}
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10., Counter({"sua Vina": 2}),
                        Counter({"milk": 2}))
        engine.gate_hint(10.1, "giay uot", .59)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1, "sua Vina": 1}),
                                  10.7, {"giay uot": .94})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "multiple_or_conflicting_items")

    def test_real_log_pho_add_keeps_hidden_wipes_locked_across_events(self):
        catalog = {
            "dry": {"class": "giay kho", "name": "Premier"},
            "wet": {"class": "giay uot", "name": "Puri"},
            "pho": {"class": "pho goi", "name": "Vifon"},
            "milk": {"class": "sua Vina", "name": "Vinamilk"},
            "th": {"class": "sua TH", "name": "TH"},
        }
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10.,
                        Counter({"giay kho": 1, "giay uot": 1, "sua Vina": 2}),
                        Counter({"dry": 1, "wet": 1, "milk": 2}))
        engine.gate_observation(GateObservation(10.1, "pho goi", .90, False))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(
            Counter({"giay kho": 1, "pho goi": 1, "sua Vina": 2}),
            10.7, {"pho goi": .93})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))
        self.assertEqual(decision.evidence, "tof+cart+gate+locked_inventory")
        self.assertEqual(engine.event.locked_hidden, Counter({"giay uot": 1}))
        engine.backend_accepted()

        # The hidden wipes remain in the backend when another item is added.
        engine.tof_edge("enter", 20.,
                        Counter({"giay kho": 1, "pho goi": 1, "sua Vina": 2}),
                        Counter({"dry": 1, "wet": 1, "pho": 1, "milk": 2}))
        engine.gate_observation(GateObservation(20.1, "sua TH", .91, False))
        engine.tof_edge("clear", 20.3, None, None)
        engine.gate_batch_processed("clear", 20.3)
        engine.basket_observation(
            Counter({"giay kho": 1, "sua TH": 1, "sua Vina": 2}),
            20.7, {"sua TH": .94})
        second = engine.tick(21.)
        self.assertEqual((second.action, second.barcode), ("add", "th"))
        self.assertEqual(engine.event.locked_hidden, Counter({"pho goi": 1}))

    def test_locked_inventory_never_duplicates_a_reappearing_new_class(self):
        catalog = {"wet": {"class": "giay uot", "name": "Puri"},
                   "pho": {"class": "pho goi", "name": "Vifon"}}
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1, "pho": 1}))
        engine.gate_observation(GateObservation(10.1, "pho goi", .90, False))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"pho goi": 1}), 10.7,
                                  {"pho goi": .93})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "cart_already_matches_basket")

    def test_mixed_add_rejects_a_different_handheld_gate_product(self):
        catalog = {"wet": {"class": "giay uot", "name": "Puri"},
                   "pho": {"class": "pho goi", "name": "Vifon"},
                   "milk": {"class": "sua Vina", "name": "Vinamilk"}}
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({"wet": 1}))
        engine.gate_observation(GateObservation(10.1, "pho goi", .90, False))
        engine.gate_observation(GateObservation(10.2, "sua Vina", .92, True))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"pho goi": 1}), 10.7,
                                  {"pho goi": .93})
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "multiple_or_conflicting_items")

    def test_add_when_new_item_visibly_covers_existing_item(self):
        catalog = {**CATALOG, "234": {"class": "sua Vina", "name": "Sua Vina"}}
        engine = FusionCoordinator(catalog)
        before = tuple({"sua Vina": ((10, 10, 40, 40),)} for _ in range(3))
        after = tuple({"giay uot": ((15, 15, 35, 35),)} for _ in range(3))
        engine.tof_edge("enter", 10., Counter({"sua Vina": 1}),
                        Counter({"234": 1}), before)
        observed(engine)
        engine.gate_observation(GateObservation(10.2, "sua Vina", .91, False))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.7,
                                  {"giay uot": .95}, after)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(decision.evidence, "tof+cart+gate+occlusion")

    def test_locked_old_item_does_not_block_new_add_when_boxes_are_uncertain(self):
        catalog = {**CATALOG, "234": {"class": "sua Vina", "name": "Sua Vina"}}
        engine = FusionCoordinator(catalog)
        before = tuple({"sua Vina": ((10, 10, 40, 40),)} for _ in range(3))
        after = tuple({"giay uot": ((100, 100, 30, 30),)} for _ in range(3))
        engine.tof_edge("enter", 10., Counter({"sua Vina": 1}),
                        Counter({"234": 1}), before)
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.7,
                                  {"giay uot": .95}, after)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(decision.evidence, "tof+cart+gate+locked_inventory")
        self.assertEqual(engine.event.locked_hidden, Counter({"sua Vina": 1}))

    def test_strong_visual_cover_adds_when_gate_misses_new_product(self):
        catalog = {**CATALOG, "234": {"class": "sua Vina", "name": "Sua Vina"}}
        engine = FusionCoordinator(catalog)
        before = tuple({"sua Vina": ((10, 10, 40, 40),)} for _ in range(3))
        after = tuple({"giay uot": ((15, 15, 35, 35),)} for _ in range(3))
        engine.tof_edge("enter", 10., Counter({"sua Vina": 1}),
                        Counter({"234": 1}), before)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.7,
                                  {"giay uot": .95}, after)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(decision.evidence,
                         "tof+cart+occlusion+locked_inventory")
        self.assertEqual(engine.event.locked_hidden, Counter({"sua Vina": 1}))

    def test_visual_cover_does_not_hide_real_outward_movement(self):
        catalog = {**CATALOG, "234": {"class": "sua Vina", "name": "Sua Vina"}}
        engine = FusionCoordinator(catalog)
        before = tuple({"sua Vina": ((10, 10, 40, 40),)} for _ in range(3))
        after = tuple({"giay uot": ((15, 15, 35, 35),)} for _ in range(3))
        engine.tof_edge("enter", 10., Counter({"sua Vina": 1}),
                        Counter({"234": 1}), before)
        engine.tof_edge("clear", 10.3, None, None)
        engine.exit_observation(10.3, {"sua Vina": [
            GateObservation(10.1, "sua Vina", .92, True),
            GateObservation(10.2, "sua Vina", .94, True)]})
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.7,
                                  {"giay uot": .95}, after)
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "simultaneous_add_remove_possible")

    def test_one_incidental_hidden_product_hit_does_not_block_pho_add(self):
        catalog = {"wet": {"class": "giay uot", "name": "Puri"},
                   "milk": {"class": "sua Vina", "name": "Vinamilk"},
                   "pho": {"class": "pho goi", "name": "Vifon"}}
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10.,
                        Counter({"giay uot": 1, "sua Vina": 1}),
                        Counter({"wet": 1, "milk": 1}))
        engine.gate_hint(10.1, "pho goi", .64)
        engine.gate_observation(GateObservation(10.2, "giay uot", .86, True))
        engine.gate_observation(GateObservation(10.25, "giay uot", .85, True))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(
            Counter({"pho goi": 1, "sua Vina": 1}), 10.7,
            {"pho goi": .93})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", "pho"))
        self.assertEqual(engine.event.locked_hidden, Counter({"giay uot": 1}))

    def test_wipes_then_milk_then_pho_covering_wipes(self):
        catalog = {"wet": {"class": "giay uot", "name": "Puri"},
                   "milk": {"class": "sua Vina", "name": "Vinamilk"},
                   "pho": {"class": "pho goi", "name": "Vifon"}}
        engine = FusionCoordinator(catalog)
        steps = [
            (10., Counter(), Counter(), Counter({"giay uot": 1}),
             "wet"),
            (20., Counter({"giay uot": 1}), Counter({"wet": 1}),
             Counter({"giay uot": 1, "sua Vina": 1}), "milk"),
            (30., Counter({"giay uot": 1, "sua Vina": 1}),
             Counter({"wet": 1, "milk": 1}),
             Counter({"sua Vina": 1, "pho goi": 1}), "pho"),
        ]
        for at, before, locked, after, barcode in steps:
            old_boxes = ()
            new_boxes = ()
            if barcode == "pho":
                old_boxes = tuple({"giay uot": ((10, 10, 40, 40),)}
                                  for _ in range(3))
                new_boxes = tuple({"pho goi": ((15, 15, 35, 35),)}
                                  for _ in range(3))
            engine.tof_edge("enter", at, before, locked, old_boxes)
            engine.tof_edge("clear", at + .3, None, None)
            engine.gate_batch_processed("clear", at + .3)
            engine.basket_observation(after, at + .7,
                                      {catalog[barcode]["class"]: .95},
                                      new_boxes)
            decision = engine.tick(at + 1.)
            self.assertEqual((decision.action, decision.barcode),
                             ("add", barcode))
            if barcode == "pho":
                self.assertEqual(engine.event.locked_hidden,
                                 Counter({"giay uot": 1}))
            engine.backend_accepted()

    def test_unconfirmed_old_count_cannot_be_locked(self):
        catalog = {**CATALOG, "234": {"class": "sua Vina", "name": "Sua Vina"}}
        engine = FusionCoordinator(catalog)
        before = tuple({"sua Vina": ((10, 10, 30, 30), (100, 100, 30, 30))}
                       for _ in range(3))
        after = tuple({"sua Vina": ((10, 10, 30, 30),),
                       "giay uot": ((12, 12, 30, 30),)} for _ in range(3))
        engine.tof_edge("enter", 10., Counter({"sua Vina": 2}),
                        Counter({"234": 1}), before)
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"sua Vina": 1, "giay uot": 1}),
                                  10.7, {"giay uot": .95}, after)
        self.assertIsNone(engine.tick(11.))
        self.assertEqual(engine.notice, "hidden_item_not_locked")
        self.assertEqual(engine.notice_detail, ("sua Vina", 2, 1))

    def test_same_class_occlusion_without_count_increase_stays_unconfirmed(self):
        engine = FusionCoordinator(CATALOG, Policy(event_seconds=2.))
        boxes = tuple({"giay uot": ((10, 10, 30, 30),)} for _ in range(3))
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}),
                        Counter({BARCODE: 1}), boxes)
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.7,
                                  {"giay uot": .95}, boxes)
        self.assertIsNone(engine.tick(13.))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "product_at_rim_but_basket_unconfirmed")

    def test_unstable_pre_event_basket_warns_without_holding(self):
        engine = FusionCoordinator(CATALOG)
        self.assertTrue(engine.tof_edge("enter", 10., None, Counter()))
        self.assertFalse(engine.event.baseline_valid)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        self.assertIsNone(engine.tick(15.))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "basket_baseline_unavailable")

    def test_add_waits_for_clear_burst_and_stable_post_state(self):
        engine = FusionCoordinator(CATALOG)
        self.assertTrue(engine.tof_edge("enter", 10., Counter(), Counter()))
        observed(engine)
        engine.tof_edge("clear", 10.3, Counter(), Counter())
        engine.basket_observation(Counter({"giay uot": 1}), 10.5)
        self.assertIsNone(engine.tick(11.))  # Buffered exit frames still pending.
        engine.gate_batch_processed("clear", 10.3)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(decision.verification_mode, "ai_only")
        engine.backend_accepted()
        self.assertIsNone(engine.event)

    def test_one_strong_handheld_gate_frame_plus_stable_basket_adds(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.gate_observation(GateObservation(10.1, "giay uot", .93, True))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))

    def test_add_uses_camera0_when_gate_only_has_one_lower_score_frame(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.gate_observation(GateObservation(10.1, "giay uot", .89, True))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))
        self.assertEqual(decision.confidence, .90)

    def test_add_uses_camera0_even_if_gate_does_not_see_hand(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.gate_observation(GateObservation(10.1, "giay uot", .95, False))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        self.assertEqual(engine.tick(11.).action, "add")

    def test_add_uses_stable_cart_without_gate_product_and_reports_its_score(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6,
                                  {"giay uot": .94})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.confidence, decision.evidence),
                         ("add", .94, "tof+cart"))

    def test_camera0_selects_add_product_despite_conflicting_gate_label(self):
        catalog = {**CATALOG, "234": {"class": "sua Vina", "name": "Sua Vina"}}
        engine = FusionCoordinator(catalog)
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.gate_observation(GateObservation(10.1, "giay uot", .93, True))
        engine.gate_observation(GateObservation(10.2, "sua Vina", .90, True))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.barcode), ("add", BARCODE))

    def test_camera_reappearance_does_not_duplicate_existing_backend_item(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter({BARCODE: 1}))
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        self.assertIsNone(engine.tick(11.))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "cart_already_matches_basket")
        self.assertEqual(engine.notice_detail, ("add", "giay uot", 0, 1, 1))
        self.assertIsNone(engine.scan(BARCODE, 11.2))

    def test_mismatched_absolute_count_requires_reconciliation(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter({BARCODE: 2}))
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        self.assertIsNone(engine.tick(11.))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "cart_camera_disagreement")

    def test_without_r_remove_requires_scan(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}), Counter({BARCODE: 1}))
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter(), 10.6)
        self.assertIsNone(engine.tick(11.))
        engine.tof_edge("enter", 11.2, None, None)
        engine.tof_edge("clear", 11.5, None, None)
        engine.exit_observation(11.5, {})
        engine.gate_batch_processed("clear", 11.5)
        engine.basket_observation(Counter(), 11.7)
        self.assertIsNone(engine.tick(12.))
        self.assertEqual(engine.event.state, "pending_scan")
        decision = engine.scan(BARCODE, 12.)
        self.assertEqual((decision.action, decision.verification_mode),
                         ("remove", "barcode_only"))

    def test_unknown_gate_requires_scan_but_scan_alone_does_nothing(self):
        engine = FusionCoordinator(CATALOG)
        self.assertIsNone(engine.scan(BARCODE, 1.))
        engine.tof_edge("enter", 10., Counter({"giay uot": 1}), Counter({BARCODE: 1}))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter(), 10.6)
        self.assertIsNone(engine.tick(23.))
        self.assertEqual(engine.event.state, "pending_scan")
        self.assertIsNotNone(engine.scan(BARCODE, 24.))

    def test_early_scan_is_used_only_after_physical_change_needs_fallback(self):
        engine = FusionCoordinator(CATALOG)
        self.assertIsNone(engine.scan(BARCODE, 9.))
        engine.tof_edge("enter", 10., Counter(), Counter())
        self.assertIsNone(engine.scan(BARCODE, 10.2))
        self.assertEqual(engine.event.state, "observing")
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6,
                                  {"giay uot": .89})
        decision = engine.tick(11.)
        self.assertEqual((decision.action, decision.verification_mode),
                         ("add", "barcode_only"))

    def test_multiple_gate_products_do_not_override_camera0_add(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        observed(engine)
        engine.gate_ambiguity(10.15)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        self.assertEqual(engine.tick(11.).action, "add")

    def test_no_change_and_multiple_changes_never_commit(self):
        engine = FusionCoordinator(CATALOG, Policy(event_seconds=2.))
        engine.tof_edge("enter", 10., Counter(), Counter())
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter(), 10.6)
        self.assertIsNone(engine.tick(13.))
        self.assertIsNone(engine.event)
        self.assertIn("basket_unconfirmed", engine.notice)
        # The next physical event can start without a session reset.
        engine.tof_edge("enter", 20., Counter(), Counter())
        engine.tof_edge("clear", 20.3, None, None)
        engine.gate_batch_processed("clear", 20.3)
        engine.basket_observation(Counter({"giay uot": 2}), 20.6)
        self.assertIsNone(engine.tick(21.))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "multiple_or_conflicting_items")

    def test_backend_rejection_warns_and_allows_next_event(self):
        engine = FusionCoordinator(CATALOG)
        engine.tof_edge("enter", 10., Counter(), Counter())
        observed(engine)
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter({"giay uot": 1}), 10.6)
        self.assertIsNotNone(engine.tick(11.))
        engine.backend_rejected()
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "backend_rejected")
        self.assertTrue(engine.tof_edge("enter", 20., Counter(), Counter()))

    def test_bystander_product_without_hand_does_not_hold_cart(self):
        engine = FusionCoordinator(CATALOG, Policy(event_seconds=2.))
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.gate_observation(GateObservation(10.1, "giay uot", .95, False))
        engine.gate_observation(GateObservation(10.2, "giay uot", .94, False))
        engine.tof_edge("clear", 10.3, None, None)
        engine.gate_batch_processed("clear", 10.3)
        engine.basket_observation(Counter(), 10.6)
        self.assertIsNone(engine.tick(13.))
        self.assertIsNone(engine.event)
        self.assertEqual(engine.notice, "empty_or_unconfirmed_tof_event")

    def test_stale_burst_cannot_influence_new_event(self):
        engine = FusionCoordinator(CATALOG, Policy(event_seconds=1.))
        engine.tof_edge("enter", 10., Counter(), Counter())
        engine.tick(12.)
        engine.tof_edge("enter", 20., Counter(), Counter())
        observed(engine, start=10.)
        self.assertEqual(engine.event.crossing.hits("giay uot"), 0)

    def test_basket_and_tof_debounce(self):
        basket = StableBasket(3)
        self.assertIsNone(basket.observe({"giay uot": 1}, 1.))
        self.assertIsNone(basket.observe({"giay uot": 1}, 2.))
        self.assertEqual(basket.observe({"giay uot": 1}, 3.), Counter({"giay uot": 1}))
        gate = RangeGate(600, 1, 3)
        self.assertEqual(gate.update(372), "enter")
        self.assertIsNone(gate.update(8190))
        self.assertIsNone(gate.update(8190))
        self.assertEqual(gate.update(8190), "clear")


if __name__ == "__main__":
    unittest.main()
