"""Actual SQLite + V2 backend client + V3 LocalResult and online state machine.

Physical GPIO/cameras are simulated; this is not a hardware accuracy benchmark.
"""
from runtime_paths import PI_DIR
from collections import Counter,deque
from concurrent.futures import Future
from dataclasses import replace
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
sys.path.insert(0,str(PI_DIR.parent/'v3'))
sys.path.insert(0,str(PI_DIR.parent/'backend'))
from database import Database,DomainError
from final_online import BackendActor,FinalOnline,SubmissionGuard,validate_mapping
from local_result import LocalResult,LocalOutcome
from fusion_hardware import FramePacket
from fusion_weight import WeightTracker

NAMES=['BIMBIMPOCA','CAFEG7','giay uot','sua Vina','sua dac','tay']
MAPPING=json.loads((PI_DIR/'ai_10products_mapping.json').read_text())['barcode_to_model_class']
CODES={v:k for k,v in MAPPING.items()}
MASSES={'BIMBIMPOCA':39.1,'CAFEG7':62.5,'giay uot':97.7,'sua Vina':197.7,'sua dac':176.8}


class Scanner:
    def __init__(self):
        self.codes=deque();self.last_read_stamp=None
    def start(self):pass
    def close(self):pass
    def begin_transaction(self):self.codes.clear();self.last_read_stamp=None
    def read(self,now):
        if self.codes and self.codes[0][1] <= now:
            code,self.last_read_stamp=self.codes.popleft();return code
        return None


class Alarm:
    def __init__(self):
        self.guard=threading.Lock();self.desired=None;self.revision=0;self.acknowledged=None
        self.bind_session=False;self.acks=True
    def lock(self,session,event,reason):
        state=(session,event,True,reason)
        if self.desired!=state:self.desired=state;self.revision+=1
    def unlock(self):
        if self.desired and self.desired[2]:
            self.desired=(*self.desired[:2],False,self.desired[3]);self.revision+=1
    def poll(self,now):
        if self.acks:self.acknowledged=self.revision
    def reset_session(self,session):self.desired=None;self.revision+=1
    def close(self):pass


class Harness:
    def __init__(self,test,initial=None):
        self.folder=tempfile.TemporaryDirectory();test.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        self.db=Database('sqlite:///'+str(self.root/'cart.db'),.8);self.db.initialize()
        for label,mass in MASSES.items():
            self.db.upsert_product(dict(barcode=CODES[label],sku=label,name=label,
                vision_class='SQL '+label,price_vnd=1000,expected_weight_g=mass,
                weight_tolerance_g=5.,active=True))
        self.session=self.db.create_session()['id']
        initial=initial or {}
        for label,count in initial.items():
            for i in range(count):self.db.process_cart_decision(dict(client_event_id=f'seed-{label}-{i}',
                session_id=self.session,action='add',barcode=CODES[label],verification_mode='barcode_only'))
        self.now=10.;self.raw=round(-400000-sum(MASSES[k]*v for k,v in initial.items())*200)
        self.tracker=WeightTracker(-200)
        for i in range(12):self.tracker.append(self.raw,self.now-.6+i*.05)
        self.posts=[];self.requests=[];self.lose_ack=False;self.preflight_hook=None;self.force_reject=False
        self.corrupt_ack=False
        self.block_post=threading.Event();self.block_post.set()
        self.config=SimpleNamespace(backend_url='http://test',mapping=PI_DIR/'ai_10products_mapping.json',
            state_file=self.root/'pending.sqlite3',session_id='',catalog_refresh_seconds=30.,
            port='',baud=9600,dedupe_seconds=2.)
        self.actor=BackendActor(self.config,request=self.request)
        self.scanner,self.alarm=Scanner(),Alarm()
        self.beeps=[]
        self.buzzer=SimpleNamespace(notify=lambda session,event:self.beeps.append((session,event)))
        self.log=[];self.online=FinalOnline(self.config,NAMES,-400000.,actor=self.actor,
            scanner=self.scanner,anomaly=self.alarm,log=self.log.append,clock=lambda:self.now,
            buzzer=self.buzzer)
        test.addCleanup(self.close)
        self.local=self.new_local();self.number=0

    def new_local(self):
        return LocalResult({name:None for name in NAMES[:-1]},class_names=NAMES,
            product_only=True,confirm_while_trigger=True,verify_product_weight=False,
            min_identity_frames=1,require_both_views=False,retain_add_candidates=True,
            reuse_confirmed_baseline=True,max_duration=30.,weight_guided=True)

    def close(self):
        self.block_post.set();self.online.close()

    def request(self,base,method,path,payload=None):
        self.requests.append((method,path,payload))
        if path=='/health':return {'cart_decision_contract':{'current_session_guard':True,'session_bound_anomaly':True}}
        if path=='/api/v1/sessions/active':return self.db.latest_active_session()
        if path=='/api/v1/products':return self.db.list_products()
        if path.startswith('/api/v1/cart/') and method=='GET':
            if self.preflight_hook:
                hook,self.preflight_hook=self.preflight_hook,None;hook()
            return self.db.cart_snapshot(path.split('/')[-1])
        if path=='/api/v1/cart/decisions':
            self.posts.append(deepcopy(payload));self.block_post.wait(2.)
            result=self.db.process_cart_decision(payload)
            if self.corrupt_ack:
                result['cart']['session_id']='wrong-session'
            if self.force_reject and result['decision']=='accepted':
                raise AssertionError('Use a SQL rejection, not a fabricated ACK')
            if self.lose_ack:
                self.lose_ack=False;raise TimeoutError('ACK lost after commit')
            return result
        if path=='/api/iot/set-weight-anomaly':return self.db.set_cart_anomaly(payload)
        if path.endswith('/complete'):return self.db.complete_session(path.split('/')[-2])
        if path=='/api/v1/sessions' and method=='POST':return self.db.create_session()
        raise AssertionError((method,path))

    def step(self,clear=True,healthy=True,epochs=(0,0),seconds=.025):
        self.now+=seconds;self.tracker.append(self.raw,self.now)
        self.online.poll(self.tracker,self.now,clear,healthy,epochs)
        if self.online.take_reset():self.local.reset_context()
        time.sleep(.002)

    def until(self,test,predicate,**kw):
        for _ in range(500):
            if predicate():return
            self.step(**kw)
        test.fail(f'wait failed {self.online.state}: {self.online.status}; {self.log[-5:]}')

    def ready(self,test):self.until(test,lambda:self.online.state=='ready')

    def begin(self,test):
        self.ready(test)
        for _ in range(12):self.step()
        self.online.edge('enter',self.now)
        self.local.remember_ready(self.tracker,self.now)
        self.local.enter(self.now,self.tracker)
        test.assertIsNotNone(self.local.event.before_raw)
        test.assertTrue(self.online.begin(self.local.event,self.tracker,(0,0)))
        self.started=self.now

    def evidence(self,label,score=.93):
        packet=FramePacket(1,self.now,np.full((480,640,3),100,np.uint8))
        self.local.observe('cart',packet,[((100,100,100,100),NAMES.index(label),score)],self.now)

    def change(self,test,delta,label=None,clear=False,identified=True):
        self.raw+=round(delta*self.tracker.factor)
        # Capture the moving item, before its settled load closes the ADD window.
        if label:self.evidence(label)
        for _ in range(22):self.step(clear=clear)
        self.local.tick(self.tracker,self.now,clear)
        outcome=self.local.take_outcome()
        if not identified:
            # Identity exhaustion, with genuine plateau/mass from the actual tracker.
            plateau=self.tracker.current(self.now,since=self.started)
            outcome=LocalOutcome(self.local.number,self.started,self.now,self.tracker.valid_since,
                self.online.lease.before_raw,plateau.raw,plateau.stamp,self.now if clear else None,
                None,0.,'add' if delta>0 else 'remove',delta,False,'identity_unconfirmed')
            self.local.event=None
        test.assertIsNotNone(outcome)
        self.online.outcome(outcome,self.tracker,self.now)
        return outcome



class FinalTest(unittest.TestCase):
    def test_scan_reason_preserves_local_failure_and_wrong_label_sql_details(self):
        h = Harness(self); h.begin(self)
        h.change(self, 39.1, 'CAFEG7')
        self.assertEqual(h.online.state, 'scan')
        diagnostic = next(row for row in h.log if row.startswith('V3 FINAL DIAG |'))
        self.assertIn('reason=weight_out_of_tolerance', diagnostic)
        self.assertIn('AI=CAFEG7', diagnostic)
        self.assertIn('delta=+39.1 g', diagnostic)
        self.assertIn('SQL=CAFEG7:62.5 +/- 5.0 g', diagnostic)
        self.assertFalse(h.posts)

    def test_local_vietnamese_reason_is_not_replaced_by_generic_unconfirmed(self):
        h = Harness(self); h.begin(self)
        outcome = h.change(self, 39.1, identified=False, clear=True)
        reason = 'Hai góc/khung hình nhận diện khác sản phẩm'
        h.online.proof = replace(outcome, reason=reason)
        h.online._scan_hold(reason, h.now)
        self.assertTrue(any(row.startswith('V3 FINAL |') and reason in row for row in h.log))
        self.assertFalse(h.posts)

    def test_preflight_overlaps_reads_but_checks_session_after_both(self):
        h=Harness(self);h.ready(self)
        products_started=threading.Event();cart_started=threading.Event()
        products_finished=threading.Event();cart_finished=threading.Event()
        request=h.actor.client._raw_request

        def overlapping_request(base,method,path,payload=None):
            if path=='/api/v1/products':
                products_started.set()
                if not cart_started.wait(2.):
                    raise AssertionError('Catalog and cart reads must overlap')
                result=request(base,method,path,payload)
                products_finished.set()
                return result
            if path=='/api/v1/cart/'+h.session:
                cart_started.set()
                if not products_started.wait(2.):
                    raise AssertionError('Catalog and cart reads must overlap')
                result=request(base,method,path,payload)
                cart_finished.set()
                return result
            if path=='/api/v1/sessions/active':
                self.assertTrue(products_finished.is_set())
                self.assertTrue(cart_finished.is_set())
            return request(base,method,path,payload)

        h.actor.client._raw_request=overlapping_request
        reply=h.actor.submit('preflight',h.session).result(timeout=5.)
        self.assertIsNone(reply.error)
        self.assertTrue(products_finished.is_set());self.assertTrue(cart_finished.is_set())
        self.assertFalse(h.posts)

    def test_failed_preflight_read_never_posts_or_partially_changes_snapshot(self):
        h=Harness(self);h.begin(self)
        before=deepcopy(h.actor.client.catalog)
        request=h.actor.client._raw_request

        def failing_request(base,method,path,payload=None):
            if path=='/api/v1/products':
                raise TimeoutError('catalog read failed')
            return request(base,method,path,payload)

        h.actor.client._raw_request=failing_request
        h.change(self,39.1,'BIMBIMPOCA')
        h.until(self,lambda:any('catalog read failed' in row for row in h.log),clear=False)
        self.assertFalse(h.posts)
        self.assertEqual(h.actor.client.catalog,before)
        self.assertEqual(h.online.cart_counts(),Counter())

    def test_latency_logs_correlate_evidence_preflight_and_ack(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        event=h.online.lease.event_id
        h.until(self,lambda:h.online.state=='release',clear=False)
        logs=[row for row in h.log if row.startswith('V3 FINAL LATENCY')]
        self.assertEqual(len(logs),3)
        self.assertTrue(all('event='+event in row for row in logs))
        self.assertIn('evidence=',logs[0]);self.assertIn('preflight=',logs[1])
        self.assertIn('post=',logs[2]);self.assertIn('result=accepted',logs[2])
        self.assertIn('candidate_to_now=',logs[2])

    def test_cart_read_failure_drains_catalog_before_next_actor_operation(self):
        h=Harness(self);h.ready(self)
        catalog_started=threading.Event();cart_failed=threading.Event();release=threading.Event()
        request=h.actor.client._raw_request

        def blocked_request(base,method,path,payload=None):
            if path=='/api/v1/products':
                catalog_started.set()
                if not release.wait(2.):
                    raise AssertionError('Test did not release catalog read')
            elif path=='/api/v1/cart/'+h.session:
                if not catalog_started.wait(2.):
                    raise AssertionError('Catalog read did not start')
                cart_failed.set()
                raise TimeoutError('cart read failed')
            return request(base,method,path,payload)

        h.actor.client._raw_request=blocked_request
        future=h.actor.submit('preflight',h.session)
        try:
            self.assertTrue(cart_failed.wait(2.))
            self.assertFalse(future.done())
        finally:
            release.set()
        reply=future.result(timeout=5.)
        self.assertIn('cart read failed',reply.error)
        self.assertFalse(h.posts)

    def test_all_five_products_add_and_remove_with_one_image_before_clear(self):
        h=Harness(self)
        for label,mass in MASSES.items():
            with self.subTest(label=label):
                h.begin(self);h.change(self,mass,label)
                self.assertEqual(h.online.cart_counts(),Counter())  # No optimistic cart update.
                h.until(self,lambda:h.online.state=='release',clear=False)
                self.assertEqual(h.db.cart_snapshot(h.session)['total_quantity'],1)
                self.assertEqual(h.posts[-1]['verification_mode'],'fusion')
                self.assertTrue(h.posts[-1]['require_current_session'])
                self.assertEqual(h.posts[-1]['ai_class'],'SQL '+label)
                h.online.edge('clear',h.now);h.ready(self)
                h.begin(self);h.change(self,-mass,label)
                h.until(self,lambda:h.online.state=='release',clear=False)
                self.assertEqual(h.db.cart_snapshot(h.session)['total_quantity'],0)
                h.online.edge('clear',h.now);h.ready(self)
        self.assertEqual(h.online.accepted,{'add':5,'remove':5})
        self.assertEqual(len(h.posts),10)
        self.assertEqual(len({p['client_event_id'] for p in h.posts}),10)
        self.assertEqual(len(h.beeps),10)
        self.assertEqual(len(set(h.beeps)),10)

    def test_lost_ack_blocks_next_passage_and_retries_same_payload_once(self):
        h=Harness(self);h.begin(self);h.lose_ack=True
        h.change(self,39.1,'BIMBIMPOCA')
        h.until(self,lambda:h.online.state=='pending_ack',clear=False)
        self.assertFalse(h.online.can_enter)
        self.assertEqual(h.online.accepted['add'],0)
        self.assertEqual(h.db.cart_snapshot(h.session)['total_quantity'],1)
        self.assertEqual(h.beeps,[])
        self.assertFalse(h.online.cancel(h.tracker,h.now,True,True))
        h.until(self,lambda:h.online.state=='release',clear=False)
        self.assertEqual(h.posts[0],h.posts[1])
        self.assertEqual(h.db.cart_snapshot(h.session)['total_quantity'],1)
        self.assertEqual(h.online.accepted['add'],1)
        self.assertEqual(len(h.beeps),1)

    def test_sql_mass_mismatch_goes_to_gm65_without_any_post(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'sua Vina')
        self.assertEqual(h.online.state,'scan');self.assertFalse(h.posts)
        self.assertEqual(h.beeps,[])
        self.assertEqual(h.online.scan_coordinator.event.pending_scan[1],None)

    def test_mismatched_ack_cart_keeps_journal_until_valid_duplicate_ack(self):
        h=Harness(self);h.begin(self);h.corrupt_ack=True
        h.change(self,39.1,'BIMBIMPOCA')
        h.until(self,lambda:h.online.state=='pending_ack',clear=False)
        self.assertEqual(h.online.accepted['add'],0)
        h.corrupt_ack=False
        h.until(self,lambda:h.online.state=='release',clear=False)
        self.assertEqual(h.posts[0],h.posts[1])
        self.assertEqual(h.db.cart_snapshot(h.session)['total_quantity'],1)

    def test_restart_resolves_original_pending_event_before_ready(self):
        h=Harness(self);h.begin(self);h.lose_ack=True
        h.change(self,39.1,'BIMBIMPOCA')
        h.until(self,lambda:h.online.state=='pending_ack',clear=False)
        h.online.close()
        h.online=FinalOnline(h.config,NAMES,-400000.,actor=BackendActor(h.config,request=h.request),
            scanner=Scanner(),anomaly=Alarm(),log=h.log.append,clock=lambda:h.now)
        h.ready(self)
        self.assertEqual(h.posts[0],h.posts[1])
        self.assertEqual(h.online.cart_counts()[CODES['BIMBIMPOCA']],1)
        self.assertEqual(h.db.cart_snapshot(h.session)['total_quantity'],1)

    def test_ctrl_c_reset_binds_popup_to_new_acknowledged_session(self):
        h=Harness(self);h.ready(self)
        with h.online.ctrl_c_reset():
            raise KeyboardInterrupt
        new=h.db.latest_active_session()['id']
        self.assertNotEqual(new,h.session)
        self.assertEqual(h.db.cart_snapshot(new)['total_quantity'],0)
        alarms=[payload for method,path,payload in h.requests if path=='/api/iot/set-weight-anomaly']
        self.assertEqual(alarms[-1],{'detected':False,'session_id':new})

    def test_remove_not_in_cart_never_posts(self):
        h=Harness(self);h.begin(self);h.change(self,-39.1,'BIMBIMPOCA')
        self.assertEqual(h.online.state,'scan')
        h.scanner.codes.append((CODES['BIMBIMPOCA'],h.now));h.step()
        self.assertEqual(h.online.scan_coordinator.event.state,'pending_scan')
        self.assertFalse(h.posts)

    def test_gm65_add_requires_lift_return_clear_and_sql_then_ack(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,identified=False)
        h.scanner.codes.append((CODES['BIMBIMPOCA'],h.now));h.step(clear=False)
        for _ in range(25):h.step(clear=True)
        self.assertFalse(h.posts)
        h.raw=-400000
        for _ in range(8):h.step(clear=False)
        h.raw=-407820
        for _ in range(24):h.step(clear=False)
        self.assertFalse(h.posts)
        h.online.edge('clear',h.now)
        h.until(self,lambda:h.online.accepted['add']==1)
        self.assertEqual(h.posts[-1]['verification_mode'],'barcode_only')
        self.assertNotIn('ai_class',h.posts[-1])
        self.assertAlmostEqual(h.posts[-1]['delta_weight_g'],39.1)
        self.assertEqual(len(h.beeps),1)

    def test_early_gm65_remove_skips_ai_but_keeps_fresh_weight_and_clear(self):
        h=Harness(self,{'BIMBIMPOCA':1});h.begin(self)
        h.scanner.codes.append((CODES['BIMBIMPOCA'],h.now));h.step(clear=False)
        h.change(self,-39.1,identified=False)
        for _ in range(20):h.step(clear=False)
        self.assertFalse(h.posts)
        h.online.edge('clear',h.now);h.ready(self)
        self.assertEqual(h.online.accepted['remove'],1)
        self.assertEqual(h.posts[-1]['verification_mode'],'barcode_only')
        self.assertEqual(len(h.beeps),1)

    def test_adc_reset_before_post_invalidates_proof(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        h.tracker.mark_discontinuity(h.now)
        h.until(self,lambda:h.online.state=='manual',clear=False)
        self.assertFalse(h.posts)

    def test_camera_reconnect_during_preflight_never_posts(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        h.until(self,lambda:h.online.state=='manual',clear=False,epochs=(1,0))
        self.assertFalse(h.posts)

    def test_weight_moves_while_http_preflight_waits_never_posts(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        h.raw-=100*200
        h.until(self,lambda:h.online.state=='manual',clear=False)
        self.assertFalse(h.posts)

    def test_session_change_during_preflight_cannot_transfer_old_item(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        h.preflight_hook=lambda:h.db.create_session()
        old=h.session
        h.until(self,lambda:h.online.session!=old,clear=True)
        self.assertFalse(h.posts);self.assertEqual(h.online.state,'arming')
        self.assertFalse(h.online.can_enter)

    def test_new_enter_after_candidate_before_post_requires_review(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        h.online.edge('clear',h.now);h.online.edge('enter',h.now+.001)
        h.until(self,lambda:h.online.state=='manual',clear=False)
        self.assertFalse(h.posts)

    def test_c_requires_restore_physical_cart_and_never_tares(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,identified=False)
        self.assertFalse(h.online.cancel(h.tracker,h.now,True,True))
        h.raw=-400000
        for _ in range(20):h.step()
        self.assertTrue(h.online.cancel(h.tracker,h.now,True,True))
        h.ready(self);self.assertFalse(h.posts)
        self.assertEqual(h.online.offset,-400000.)

    def test_anomaly_clear_ack_is_required_before_next_passage(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,identified=False)
        h.raw=-400000
        for _ in range(22):h.step()
        h.alarm.acks=False;h.online.cancel(h.tracker,h.now,True,True)
        for _ in range(25):h.step()
        self.assertFalse(h.online.can_enter)
        h.alarm.acks=True;h.ready(self)

    def test_unknown_item_cancel_requires_removal_clear_and_stable_scale(self):
        h=Harness(self);h.begin(self);h.change(self,45.,identified=False)
        self.assertIn('bấm C',h.online.status)
        self.assertFalse(h.online.cancel(h.tracker,h.now,True,True))
        h.raw=-400000
        self.assertFalse(h.online.cancel(h.tracker,h.now,True,True))
        for _ in range(22):h.step(clear=False)
        self.assertFalse(h.online.cancel(h.tracker,h.now,False,True))
        self.assertFalse(h.online.cancel(h.tracker,h.now,True,False))
        h.scanner.codes.append((CODES['BIMBIMPOCA'],h.now))
        self.assertTrue(h.online.cancel(h.tracker,h.now,True,True))
        self.assertFalse(h.scanner.codes)
        h.ready(self)
        self.assertEqual(h.online.cart_counts(),Counter())
        self.assertFalse(h.posts)
        self.assertFalse(h.beeps)
        self.assertEqual(h.online.offset,-400000.)

    def test_sql_tolerance_cannot_override_known_physical_cancel_baseline(self):
        h=Harness(self,{'BIMBIMPOCA':3});h.begin(self)
        h.change(self,20.,identified=False)
        # 3 x 5 g + 10 g SQL tolerance would otherwise admit this extra item.
        self.assertTrue(h.online._physical_cart_matches(h.tracker,h.now))
        self.assertFalse(h.online.cancel(h.tracker,h.now,True,True))
        self.assertFalse(h.posts)

    def test_stale_scan_from_before_enter_cannot_bind_to_new_passage(self):
        h=Harness(self,{'BIMBIMPOCA':1});h.begin(self)
        h.scanner.codes.append((CODES['BIMBIMPOCA'],h.started-.1));h.step(clear=False)
        self.assertIsNone(h.online.early_scan)

    def test_submission_guard_single_use_and_stale_main_loop(self):
        now=[10.];g=SubmissionGuard(lambda:now[0]);g.refresh(True,10.)
        now[0]=10.3;self.assertFalse(g.claim())
        g.refresh(True,10.3);self.assertTrue(g.claim());self.assertFalse(g.claim())

    def test_cancel_after_accepted_ack_uses_new_cart_baseline(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        h.until(self,lambda:h.online.state=='release',clear=False)
        h.online._manual('physical interruption after accepted ACK')
        self.assertTrue(h.online.cancel(h.tracker,h.now,True,True))
        h.ready(self)
        self.assertEqual(h.online.cart_counts()[CODES['BIMBIMPOCA']],1)
        self.assertEqual(len(h.posts),1)

    def test_cart_changed_on_server_before_post_is_not_overwritten(self):
        h=Harness(self);h.begin(self);h.change(self,39.1,'BIMBIMPOCA')
        def change_cart():
            h.db.process_cart_decision(dict(client_event_id='external',session_id=h.session,
                action='add',barcode=CODES['CAFEG7'],verification_mode='barcode_only'))
        h.preflight_hook=change_cart
        h.until(self,lambda:h.online.state=='manual',clear=False)
        self.assertFalse(h.posts)
        self.assertEqual(h.db.cart_snapshot(h.session)['total_quantity'],1)

    def test_wrong_mapping_is_rejected_before_running_hardware(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'map.json';p.write_text(json.dumps({'barcode_to_model_class':{'12345678':'BIMBIMPOCA'}}))
            with self.assertRaisesRegex(ValueError,'missing barcode'):validate_mapping(p,NAMES)


class BackendContractTest(unittest.TestCase):
    def setup_db(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        db=Database('sqlite:///'+str(Path(folder.name)/'cart.db'),.8);db.initialize()
        db.upsert_product(dict(barcode=CODES['BIMBIMPOCA'],sku='poca',name='Poca',vision_class='Poca',
            expected_weight_g=39.1,weight_tolerance_g=5.,price_vnd=1000,active=True))
        return db

    def payload(self,session,event='event1'):
        return dict(client_event_id=event,session_id=session,action='add',barcode=CODES['BIMBIMPOCA'],
            verification_mode='fusion',ai_class='Poca',ai_confidence=.93,delta_weight_g=39.1,
            weight_source='hx711',require_current_session=True)

    def test_server_checks_active_session_in_same_transaction(self):
        db=self.setup_db();old=db.create_session()['id'];new=db.create_session()['id']
        result=db.process_cart_decision(self.payload(old))
        self.assertEqual(result['decision'],'rejected')
        self.assertIn('frontend_session_changed',result['reasons'])
        self.assertEqual(db.cart_snapshot(old)['total_quantity'],0)
        self.assertEqual(db.cart_snapshot(new)['total_quantity'],0)

    def test_duplicate_accepted_event_stays_idempotent_after_session_changes(self):
        db=self.setup_db();old=db.create_session()['id'];payload=self.payload(old)
        self.assertEqual(db.process_cart_decision(payload)['decision'],'accepted')
        db.create_session();reply=db.process_cart_decision(payload)
        self.assertTrue(reply['duplicate']);self.assertEqual(reply['decision'],'accepted')
        self.assertEqual(db.cart_snapshot(old)['total_quantity'],1)

    def test_alarm_cannot_change_a_new_session(self):
        db=self.setup_db();old=db.create_session()['id'];new=db.create_session()['id']
        with self.assertRaises(DomainError):db.set_cart_anomaly(dict(session_id=old,detected=True))
        self.assertFalse(db.cart_snapshot(new)['hasUnscannedProduct'])
        db.set_cart_anomaly(dict(session_id=new,client_event_id='hold1',detected=True))
        self.assertTrue(db.cart_snapshot(new)['hasUnscannedProduct'])
        db.set_cart_anomaly(dict(session_id=new,detected=False))
        self.assertFalse(db.cart_snapshot(new)['hasUnscannedProduct'])

    def test_strict_final_decision_requires_sql_weights(self):
        db=self.setup_db();sid=db.create_session()['id']
        db.upsert_product(dict(barcode=CODES['BIMBIMPOCA'],sku='poca',name='Poca',vision_class='Poca',
            expected_weight_g=None,weight_tolerance_g=None,price_vnd=1000,active=True))
        result=db.process_cart_decision(self.payload(sid))
        self.assertEqual(result['decision'],'rejected')
        self.assertIn('product_weight_missing',result['reasons'])

    def test_final_barcode_cannot_bypass_hx711_or_signed_delta(self):
        db=self.setup_db();sid=db.create_session()['id']
        for index,changes in enumerate(({'weight_source':None},{'delta_weight_g':None},
                                       {'verification_mode':'ai_only'}, {'delta_weight_g':-39.1})):
            payload=self.payload(sid,'bad-'+str(index))
            payload['verification_mode']='barcode_only';payload.update(changes)
            self.assertEqual(db.process_cart_decision(payload)['decision'],'rejected')
        self.assertEqual(db.cart_snapshot(sid)['total_quantity'],0)

    def test_nonfinite_evidence_is_rejected_and_audit_is_json_safe(self):
        db=self.setup_db();sid=db.create_session()['id']
        for index,value in enumerate((float('nan'),float('inf'),float('-inf'))):
            payload=self.payload(sid,'nonfinite-'+str(index))
            payload.update(ai_confidence=value,delta_weight_g=value)
            result=db.process_cart_decision(payload)
            self.assertEqual(result['decision'],'rejected')
            json.dumps(result,allow_nan=False)
        self.assertEqual(db.cart_snapshot(sid)['total_quantity'],0)


if __name__=='__main__':unittest.main()
