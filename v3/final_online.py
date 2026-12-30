"""V3 realtime evidence -> V2 catalog, GM65 and durable backend transactions.

All SQLite/backend mutations belong to one worker. The capture loop never
waits for HTTP. No product identity is inferred from grams or parsed logs.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import threading
import time
from urllib.parse import quote
import uuid

from fusion_backend import AnomalyReporter, BackendClient, FrontendSessionChanged
from fusion_core import CartEvent, CrossingEvidence, Decision, FusionCoordinator, Policy
from fusion_weight import ScanPlacementGuard, product_weight_check
from fusion_console import vietnamese_reason
from gm65_scanner import Scanner


def validate_mapping(path, names):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    mapping = data.get('barcode_to_model_class') if isinstance(data,dict) else None
    if (not isinstance(mapping,dict) or not mapping or any(
            not isinstance(code,str) or not code.isdigit() or not 8 <= len(code) <= 14
            or not isinstance(label,str) or not label or label == 'tay'
            for code,label in mapping.items())):
        raise ValueError('Invalid barcode_to_model_class mapping')
    missing = set(names)-{'tay'}-set(mapping.values())
    if missing:
        raise ValueError(f'Model labels missing barcode mapping: {sorted(missing)}')
    return mapping


class SubmissionGuard:
    """Live proof refreshed by main; the worker claims it immediately before POST."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.valid = False
        self.refreshed = float('-inf')
        self.claimed = False

    def refresh(self, valid, now):
        with self.lock:
            self.valid,self.refreshed = bool(valid),now

    def claim(self):
        with self.lock:
            if self.claimed or not self.valid or not 0 <= self.clock()-self.refreshed <= .20:
                return False
            self.claimed = True
            return True


@dataclass(frozen=True)
class ActorReply:
    snapshot: dict
    response: object = None
    error: str | None = None
    pending: bool = False
    changed_session: str | None = None


class BackendActor:
    """Single SQLite owner. Pending payloads keep the original event and session."""
    def __init__(self, config, request=None):
        self.config,self.request = config,request
        self.executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix='v3-backend')
        self.catalog_executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix='v3-catalog-read')
        self.client = None
        self.contract = {}
        self.checked_contract = False

    def submit(self, operation, *args):
        return self.executor.submit(self._execute,operation,*args)

    def _snapshot(self):
        client = self.client
        return deepcopy({'session':client.session if client else None,
                         'cart':client.cart if client else None,
                         'catalog':client.catalog if client else None,
                         'contract':self.contract})

    def _execute(self, operation, *args):
        response = None
        try:
            if operation == 'close':
                self.catalog_executor.shutdown(wait=True,cancel_futures=True)
                if self.client:
                    self.client.close()
                    self.client = None
                return ActorReply({})
            if self.client is None:
                kw = {'request':self.request} if self.request else {}
                self.client = BackendClient(self.config.backend_url,self.config.mapping,
                    self.config.state_file,self.config.session_id,**kw)
            client = self.client
            if operation == 'connect':
                client.connect()
                if not self.checked_contract:
                    # Legacy deployed V2 APIs may not expose this optional health contract.
                    try:
                        health = client.request(client.base,'GET','/health')
                        self.contract = health.get('cart_decision_contract',{})
                    except Exception:
                        self.contract = {}
                    self.checked_contract = True
            elif operation == 'poll':
                client.poll_session()
            elif operation == 'refresh':
                client.catalog = client.fetch_catalog()
            elif operation == 'preflight':
                expected_session = args[0]
                if client.session != expected_session:
                    raise FrontendSessionChanged(client.session)
                # Independent reads share no SQLite state. Keep the actor as
                # the sole owner of catalog/cart assignments and the journal.
                # The HTTP transport already owns a connection per thread.
                catalog_read = self.catalog_executor.submit(client.fetch_catalog)
                try:
                    cart = client.request(client.base,'GET',
                        '/api/v1/cart/'+quote(expected_session,safe=''))
                finally:
                    # Even a failed cart GET must drain the read before another
                    # actor operation can change the client or close transport.
                    wait((catalog_read,))
                catalog = catalog_read.result()
                client.catalog,client.cart = catalog,cart
                client.require_frontend_session(expected_session)  # Last GET before main rechecks proof.
            elif operation == 'post':
                decision,session,guard = args
                if client.session != session:
                    raise FrontendSessionChanged(client.session)
                if not guard.claim():
                    raise ValueError('physical_proof_changed_before_post')
                response = client.submit(decision)
            elif operation == 'retry':
                response = client.deliver_pending()
            elif operation == 'reset':
                response = client.reset_active_cart(bind_session=bool(self.contract.get('session_bound_anomaly')))
            else:
                raise ValueError('Unknown backend operation')
            return ActorReply(self._snapshot(),response,pending=client.store.get() is not None)
        except Exception as exc:
            try:
                pending = self.client is not None and self.client.store.get() is not None
            except Exception:
                # A damaged journal is an unresolved ACK, never permission to
                # discard it and admit another physical transaction.
                pending = self.client is not None
            return ActorReply(self._snapshot(),error=f'{type(exc).__name__}: {exc}',
                              pending=pending,changed_session=(str(exc.active_session)
                                  if isinstance(exc,FrontendSessionChanged) else None))

    def close(self):
        self.submit('close').result(timeout=30)
        self.executor.shutdown(wait=True,cancel_futures=True)


@dataclass
class Interaction:
    number: int
    started: float
    before_raw: float | None
    epoch: float
    session: str
    cart_before: Counter
    camera_epochs: tuple
    event_id: str
    enter_serial: int


class FinalOnline:
    def __init__(self, config, names, offset, *, actor=None, scanner=None, anomaly=None,
                 log=print, clock=time.monotonic, buzzer=None):
        validate_mapping(config.mapping,names)
        self.config,self.names,self.offset = config,list(names),offset
        self.log,self.clock = log,clock
        self.buzzer = buzzer
        self.actor = actor or BackendActor(config)
        self.scanner = scanner or Scanner(config)
        self.scanner.start()
        self.alarm_executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix='v3-anomaly')
        self.anomaly = anomaly or AnomalyReporter(config.backend_url,self.alarm_executor,log=log)
        self.snapshot = {}
        self.state,self.status = 'connecting','Đang kết nối phiên mua sắm'
        self.lease = self.proof = self.decision = self.guard = None
        self.scan_coordinator = None
        self.placement = ScanPlacementGuard()
        self.early_scan = None
        self.enter_serial = 0
        self.expected_raw = None
        self.expected_epoch = None
        self.retry_at = self.next_session = self.next_catalog = 0.
        self.reset_recognition = False
        self.generation = 0
        self.job = None
        self.job_started = None
        self.candidate_at = None
        self.accepted = {'add':0,'remove':0}
        self.interrupted = False
        self.closed = False
        self._job('connect')

    @property
    def session(self):
        return self.snapshot.get('session')

    @property
    def catalog(self):
        return self.snapshot.get('catalog') or {}

    def cart_counts(self):
        return Counter({str(row['barcode']):int(row['quantity'])
                        for row in (self.snapshot.get('cart') or {}).get('items',[])})

    @property
    def can_enter(self):
        return self.state in ('ready','observing')

    @property
    def recognition_allowed(self):
        return self.state == 'observing'

    def take_reset(self):
        value,self.reset_recognition = self.reset_recognition,False
        return value

    def _job(self, operation, *args):
        if self.job is not None:
            return False
        self.job_started = self.clock()
        self.job = (operation,self.generation,self.actor.submit(operation,*args))
        return True

    def _candidate_ready(self, now):
        self.candidate_at = now
        self.log(f'V3 FINAL LATENCY | event={self.lease.event_id} | '
                 f'evidence={now-self.lease.started:.3f}s | '
                 f'mode={self.decision.verification_mode}')

    def _alarm(self, reason):
        if self.session:
            event_id = self.lease.event_id if self.lease else 'zero:'+str(self.session)
            self.anomaly.lock(self.session,event_id,reason)

    def _alarm_clear(self):
        self.anomaly.unlock()
        # No desired alarm means no owned popup to clear.
        with self.anomaly.guard:
            return self.anomaly.desired is None or (
                not self.anomaly.desired[2] and self.anomaly.acknowledged == self.anomaly.revision)

    def _reset_session(self, snapshot, now):
        old = self.session
        self.snapshot = snapshot
        self.generation += 1
        self.lease = self.proof = self.decision = self.guard = None
        self.scan_coordinator = None
        self.placement.reset()
        self.early_scan = None
        self.expected_raw = self.expected_epoch = None
        self.state,self.status = 'arming','Phiên mua sắm: chờ đối chiếu giỏ và cân ổn định'
        self.reset_recognition = True
        self.scanner.begin_transaction()
        if old and old != self.session:
            self.anomaly.reset_session(self.session)
            self.log(f'V3 FINAL SESSION | {old} -> {self.session}; hủy bằng chứng chưa gửi')
        self.anomaly.bind_session = bool(snapshot.get('contract',{}).get('session_bound_anomaly'))
        if not snapshot.get('contract',{}).get('current_session_guard'):
            self.log('V3 FINAL BACKEND | API V2: kiểm phiên tại Pi; cập nhật backend kèm gói để kiểm phiên nguyên tử tại server')
        self.next_session,self.next_catalog = now+1,now+self.config.catalog_refresh_seconds

    def _catalog_error(self):
        products = set(self.names)-{'tay'}
        for label in sorted(products):
            matches = [p for p in self.catalog.values() if p['class'] == label]
            if not matches:
                return 'Thiếu sản phẩm đang hoạt động trong SQL: '+label
            if any(product_weight_check(p,'add',p.get('expected_weight_g')) for p in matches):
                return 'Cần cấu hình cân chuẩn SQL cho: '+label
        return None

    def _physical_cart_matches(self, tracker, now):
        plateau = tracker.current(now)
        if plateau is None:
            return False
        counts = self.cart_counts()
        expected,tolerance = 0.,10.
        for code,count in counts.items():
            product = self.catalog.get(code)
            if product is None or product_weight_check(product,'add',product.get('expected_weight_g')):
                return False
            expected += count*float(product['expected_weight_g'])
            tolerance += count*float(product['weight_tolerance_g'])
        weight = (plateau.raw-self.offset)/tracker.factor
        return abs(weight-expected) <= tolerance

    def edge(self, edge, stamp):
        if edge == 'enter':
            self.enter_serial += 1
            if self.guard is not None:
                self.guard.refresh(False,self.clock())
            if self.state in ('sending','pending_ack'):
                self.interrupted = True
        elif self.scan_coordinator and self.scan_coordinator.event:
            self.scan_coordinator.event.clear_at = stamp

    def begin(self, event, tracker, camera_epochs):
        if not self.can_enter or event is None:
            return False
        if self.lease is not None:
            if event.number != self.lease.number:
                self._manual('Có lượt mới trước khi giải quyết lượt cũ')
                return False
            self.lease.enter_serial = self.enter_serial  # Validated ToF RESUME of this local passage.
            return True
        self.generation += 1
        self.lease = Interaction(event.number,event.started,event.before_raw,tracker.valid_since,
            str(self.session),self.cart_counts(),tuple(camera_epochs),str(uuid.uuid4()),self.enter_serial)
        self.state,self.status = 'observing','Đang nhận diện sản phẩm và đo cân'
        self.candidate_at = None
        self.early_scan = None
        self.scanner.begin_transaction()
        return True

    def _manual(self, reason):
        self.state,self.status = 'manual','CHƯA XÁC NHẬN | '+reason+' | khôi phục giỏ rồi bấm C'
        if self.guard:
            self.guard.refresh(False,self.clock())
        self.decision = None
        self._alarm(reason)
        self.log('V3 FINAL | '+self.status)

    def outcome(self, outcome, tracker, now):
        if outcome is None or self.lease is None or outcome.number != self.lease.number:
            return
        self.proof = outcome
        if (outcome.before_raw is None or outcome.epoch != self.lease.epoch
                or outcome.epoch > outcome.started):
            self._manual('Thiếu mốc cân hoặc ADC bị gián đoạn; mã vạch không thay thế được phép đo')
            return
        if outcome.direction == 'unchanged':
            self.state,self.status = 'release','KHÔNG THAY ĐỔI | chờ ToF nhả'
            return
        if outcome.direction not in ('add','remove') or outcome.after_raw is None:
            self.state,self.status = 'waiting_weight','Chờ cân mới ổn định để xác định thao tác'
            self._alarm('weight_unavailable')
            return
        if self.early_scan and outcome.direction == 'remove':
            self._scan_hold('barcode_before_ai',now)
            code,stamp = self.early_scan
            if 0 <= now-stamp <= 15.:
                self._scan(code,now)
            return
        if not outcome.identified:
            self._scan_hold(outcome.reason,now)
            return
        matches = [code for code,p in self.catalog.items() if p['class'] == outcome.label]
        if len(matches) != 1:
            self._scan_hold('ambiguous_or_missing_barcode_mapping',now)
            return
        code = matches[0]
        reason = self._decision_reason(code,outcome.direction,outcome.delta_g)
        if reason:
            self._scan_hold(reason,now)
            return
        self.decision = Decision(self.lease.event_id,outcome.direction,code,outcome.label,
            outcome.confidence,'fusion','v3+tof+dual_camera+stable_hx711',outcome.delta_g,
            require_current_session=not bool(self.config.session_id))
        self._candidate_ready(now)
        self.state,self.status = 'preflight_wait',f'{outcome.label} | {outcome.direction.upper()} {outcome.delta_g:+.1f} g | kiểm máy chủ'

    def _decision_reason(self, code, action, delta):
        product = self.catalog.get(code)
        if product is None:
            return 'scan_product_unavailable'
        if action == 'remove' and self.cart_counts()[code] <= 0:
            return 'remove_not_in_cart'
        return product_weight_check(product,action,delta,required=True)

    def _scan_hold(self, reason, now):
        policy = Policy(require_weight=True,require_scan_placement=True,require_product_weight=True)
        coordinator = FusionCoordinator(self.catalog,policy)
        proof,lease = self.proof,self.lease
        event = CartEvent(lease.event_id,lease.started,Counter(),lease.cart_before,CrossingEvidence(policy))
        event.state,event.pending_scan = 'pending_scan',(proof.direction,None,reason)
        event.clear_at = proof.clear_at
        event.weight_direction,event.delta_weight_g = proof.direction,proof.delta_g
        event.weight_before_raw,event.weight_after_raw = proof.before_raw,proof.after_raw
        event.scan_request_at = now
        coordinator.event = event
        self.scan_coordinator = coordinator
        self.placement.reset()
        self.decision = self.guard = None
        self.state = 'scan'
        self.last_scan_reason = reason
        self.status = ('CHỜ GM65 | lấy món ra quét rồi đặt lại' if proof.direction == 'add' else
                       'CHỜ GM65 | quét món lấy ra và giữ ngoài giỏ')
        self.status += ' | Không có mã: khôi phục giỏ, bỏ tay khỏi ToF rồi bấm C'
        self._alarm(reason)
        explanation = vietnamese_reason(reason)
        if explanation == 'Chưa đủ điều kiện xác nhận; giỏ chưa cập nhật.':
            # LocalResult already supplies a precise Vietnamese reason. The
            # legacy V2 code lookup used to replace it with a generic message.
            explanation = reason if not reason.isascii() else explanation+f' ({reason})'
        self.log(f'V3 FINAL | {self.status} | {explanation}')
        matches = [(code, p) for code, p in self.catalog.items() if p['class'] == proof.label]
        sql = ', '.join(f"{p['class']}:{p.get('expected_weight_g')} +/- {p.get('weight_tolerance_g')} g"
                        for _, p in matches) or 'không có nhãn duy nhất để đối chiếu'
        stock = ', '.join(str(lease.cart_before[code]) for code, _ in matches) or '?'
        self.log(f'V3 FINAL DIAG | #{lease.number} | reason={reason} | '
                 f'AI={proof.label or "chưa rõ"} conf={proof.confidence:.3f} | '
                 f'delta={proof.delta_g:+.1f} g | SQL={sql} | cart_before={stock}')
        if proof.direction == 'add':
            self.scanner.begin_transaction()  # Old ADD scans cannot satisfy lift/scan/return.

    def _scan(self, code, now):
        coordinator = self.scan_coordinator
        coordinator.catalog = self.catalog
        coordinator.scan(code,now)
        event = coordinator.event
        if event.state == 'await_scan_placement':
            self.status = 'GM65 đã nhận mã | chờ cân ổn định, vị trí và ToF CLEAR'
        else:
            self.status = 'CHỜ GM65 | '+vietnamese_reason(coordinator.notice or 'scan_unknown_barcode')
            self.status += ' | Không có mã hợp lệ: khôi phục giỏ rồi bấm C'
        self.log('V3 FINAL | '+self.status)

    def _proof_ok(self, tracker, now, clear, healthy, camera_epochs):
        proof,lease = self.proof,self.lease
        if (proof is None or lease is None or not healthy or tracker.valid_since != lease.epoch
                or tuple(camera_epochs) != lease.camera_epochs
                or self.enter_serial != lease.enter_serial or not tracker.healthy(now)):
            return False
        plateau = tracker.current(now,since=lease.started)
        if (plateau is None or proof.after_raw is None or proof.after_stamp is None
                or plateau.stamp < proof.after_stamp
                or abs((plateau.raw-proof.after_raw)/tracker.factor) > tracker.stable_spread_g):
            return False
        if self.decision and self.decision.verification_mode == 'barcode_only' and not clear:
            return False
        return True

    def _consume_reply(self, operation, generation, reply, tracker, now, clear, healthy, camera_epochs):
        if reply.changed_session:
            self.guard = None
            self.decision = None
            self.state,self.status = 'connecting','Phiên frontend đã đổi; đang đồng bộ phiên mới'
            self.retry_at = now
            self.reset_recognition = True
            return
        if reply.error:
            self.status = 'CHỜ MÁY CHỦ | '+reply.error
            self.log('V3 FINAL | '+self.status)
            self.retry_at = now+2.
            if reply.pending:
                self.state = 'pending_ack'
            elif operation == 'post':
                if 'physical_proof_changed' in reply.error:
                    self._manual('Cân hoặc thao tác thay đổi trước khi gửi; chưa cập nhật giỏ')
                else:
                    self._manual('Không thể ghi hoặc gửi quyết định; cần kiểm tra kết nối và nhật ký')
            elif operation == 'connect':
                self.state = 'connecting'
            elif operation == 'preflight' and generation == self.generation:
                self.state = 'preflight_wait'
            return
        if operation == 'retry' and self.lease is None:
            # Recovery of a journal from a previous process. Resolve it first,
            # then follow the active frontend session before arming hardware.
            self.snapshot = reply.snapshot
            self.state,self.status = 'connecting','Nhật ký cũ đã có ACK; đang đồng bộ phiên frontend'
            self.retry_at = now
            return
        new_session = reply.snapshot.get('session')
        if new_session and new_session != self.session:
            self._reset_session(reply.snapshot,now)
            return
        if reply.snapshot:
            self.snapshot = reply.snapshot
        if operation in ('connect','poll','refresh'):
            if operation == 'connect' and self.state == 'connecting':
                self.state = 'arming'
            if operation == 'poll' and self.state == 'sync_ready':
                self.state = 'arming'
            return
        if generation != self.generation:
            return  # A cancelled preflight can never later send a decision.
        if operation == 'preflight':
            if self.cart_counts() != self.lease.cart_before:
                self._manual('Giỏ máy chủ đã đổi trong lượt; cần đối chiếu giỏ vật lý')
                return
            reason = self._decision_reason(self.decision.barcode,self.decision.action,self.decision.delta_weight_g)
            if reason:
                self._scan_hold(reason,now)
                return
            if not self._proof_ok(tracker,now,clear,healthy,camera_epochs):
                self._manual('Bằng chứng cân hoặc camera không còn hợp lệ sau khi kiểm phiên')
                return
            self.guard = SubmissionGuard(self.clock)
            self.guard.refresh(True,now)
            self.state,self.status = 'sending','Đang gửi quyết định | chờ backend xác nhận'
            self._job('post',self.decision,self.lease.session,self.guard)
        elif operation in ('post','retry'):
            response = reply.response
            if not isinstance(response,dict) or response.get('decision') not in ('accepted','rejected'):
                self._manual('Không có kết quả giao dịch xác định; cần kiểm tra máy chủ')
                return
            if response['decision'] == 'accepted':
                if self.decision:
                    self.accepted[self.decision.action] += 1
                    self.log(f"V3 FINAL ACK | {'ĐÃ THÊM' if self.decision.action == 'add' else 'ĐÃ XÓA'}: "
                             f"{self.decision.label} | {self.decision.delta_weight_g:+.1f} g | "
                             f"session {self.lease.session} | event {self.decision.event_id}")
                    if self.buzzer is not None:
                        try:
                            self.buzzer.notify(self.lease.session, self.decision.event_id)
                        except Exception as exc:
                            self.log(f'V3 CÒI | không phát được tiếng: {exc}')
                self.expected_raw = self.proof.after_raw if self.proof else None
                self.expected_epoch = tracker.valid_since
                if self.interrupted:
                    self._manual('Giao dịch đã xác nhận nhưng có thao tác hoặc lỗi cảm biến trong lúc chờ ACK')
                else:
                    action = 'ĐÃ THÊM' if self.decision.action == 'add' else 'ĐÃ XÓA'
                    self.state,self.status = 'release',f'{action}: {self.decision.label} | {self.decision.delta_weight_g:+.1f} g | chờ ToF nhả'
            else:
                reasons = response.get('reasons',[])
                self.log(f'V3 FINAL REJECTED | {reasons}; giỏ không cộng/trừ cục bộ')
                if 'frontend_session_changed' in reasons:
                    self.state,self.status = 'connecting','Phiên đã đổi; đang đồng bộ'
                    self.retry_at = now
                    self.reset_recognition = True
                else:
                    # Rejected IDs are cached too. A corrected review needs a NEW
                    # ID only after a definitive rejection, never after lost ACK.
                    self.lease.event_id = str(uuid.uuid4())
                    self._scan_hold('backend_rejected',now)

    def poll(self, tracker, now, clear, healthy, camera_epochs):
        if self.closed:
            return
        if self.guard:
            valid = self._proof_ok(tracker,now,clear,healthy,camera_epochs)
            self.guard.refresh(valid,now)
            if self.guard.claimed and not valid:
                self.interrupted = True
        self.anomaly.poll(now)
        if self.job and self.job[2].done():
            operation,generation,future = self.job
            reply = future.result()
            self.job = None
            if operation in ('preflight','post','retry') and self.lease and generation == self.generation:
                result = ('error' if reply.error else
                          (reply.response or {}).get('decision','ready'))
                candidate = (f' | candidate_to_now={now-self.candidate_at:.3f}s'
                             if self.candidate_at is not None else '')
                self.log(f'V3 FINAL LATENCY | event={self.lease.event_id} | '
                         f'{operation}={now-self.job_started:.3f}s | '
                         f'enter_to_now={now-self.lease.started:.3f}s{candidate} | result={result}')
            self._consume_reply(operation,generation,reply,tracker,now,clear,healthy,camera_epochs)
        code = self.scanner.read(now)
        if code and self.lease:
            stamp = self.scanner.last_read_stamp
            if stamp is not None and self.lease.started <= stamp <= now:
                if self.state == 'scan':
                    self._scan(code,now)
                elif self.state == 'observing':
                    self.early_scan = (str(code),stamp)
        if self.state == 'arming':
            reason = self._catalog_error()
            if reason:
                self.status = reason
            elif healthy and clear and self._physical_cart_matches(tracker,now):
                plateau = tracker.current(now)
                self.expected_raw,self.expected_epoch = plateau.raw,tracker.valid_since
                if self._alarm_clear():
                    self.state,self.status = 'ready','SẴN SÀNG | bỏ hoặc lấy từng món'
                    self.reset_recognition = True
                    self.log(f'V3 FINAL READY | session {self.session} | {sum(self.cart_counts().values())} món đã xác nhận')
            else:
                self.status = 'CHỜ GIỎ KHỚP | cân mới ổn định và ToF CLEAR; giỏ mới phải về 0 g ±10 g'
                self._alarm('session_zero_required' if not self.cart_counts() else 'cart_weight_mismatch')
        elif self.state == 'ready':
            plateau = tracker.current(now)
            if not healthy or tracker.valid_since != self.expected_epoch:
                self.state,self.status = 'arming','Chờ cảm biến và mốc cân mới sau gián đoạn'
                self.reset_recognition = True
            elif (clear and plateau is not None and self.expected_raw is not None
                  and abs((plateau.raw-self.expected_raw)/tracker.factor) >= tracker.min_change_g):
                self._manual('Cân đổi ngoài một lượt ToF hợp lệ; cần đối chiếu giỏ')
        elif self.state == 'waiting_weight':
            if tracker.valid_since != self.lease.epoch:
                self._manual('ADC bị gián đoạn; cần khôi phục giỏ')
            else:
                plateau = tracker.current(now,since=self.lease.started)
                if plateau:
                    delta = (plateau.raw-self.lease.before_raw)/tracker.factor
                    if abs(delta) >= tracker.min_change_g:
                        self.proof = replace(self.proof,after_raw=plateau.raw,after_stamp=plateau.stamp,
                            direction='add' if delta > 0 else 'remove',delta_g=delta)
                        self._scan_hold('identity_unconfirmed',now)
                    elif clear:
                        self.state,self.status = 'release','KHÔNG THAY ĐỔI | đang mở khóa'
        elif self.state == 'scan':
            if not healthy or tracker.valid_since != self.lease.epoch or tuple(camera_epochs) != self.lease.camera_epochs:
                self._manual('Cảm biến gián đoạn trong lúc chờ mã; cần khôi phục giỏ')
            else:
                coordinator = self.scan_coordinator
                delta = self.placement.check(coordinator.event,tracker,now,clear)
                if delta is not None:
                    decision = coordinator.scan_placement_confirmed(coordinator.event.event_id,delta)
                    if decision:
                        plateau = tracker.current(now)
                        self.proof = replace(self.proof,after_raw=plateau.raw,after_stamp=plateau.stamp,delta_g=delta)
                        self.lease.enter_serial = self.enter_serial
                        self.decision = replace(decision,require_current_session=not bool(self.config.session_id))
                        self._candidate_ready(now)
                        self.state,self.status = 'preflight_wait','GM65 và cân hợp lệ | kiểm phiên trước khi gửi'
                    else:
                        self.status = 'CHỜ GM65 | '+vietnamese_reason(coordinator.notice or '')
                elif coordinator.event.state == 'await_scan_placement':
                    self.status = 'CHỜ ĐẶT HÀNG | '+vietnamese_reason(self.placement.status)
        elif self.state == 'release':
            plateau = tracker.current(now)
            target = (self.expected_raw if self.decision else self.lease.before_raw if self.lease else self.expected_raw)
            if healthy and clear and plateau and target is not None and abs((plateau.raw-target)/tracker.factor) <= 10.:
                if self._alarm_clear():
                    self.expected_raw,self.expected_epoch = plateau.raw,tracker.valid_since
                    self.generation += 1
                    self.lease = self.proof = self.decision = self.guard = None
                    self.scan_coordinator = None
                    self.early_scan = None
                    self.interrupted = False
                    self.reset_recognition = True
                    self.scanner.begin_transaction()
                    # Recheck active session before admitting the next item.
                    self.state,self.status = 'sync_ready','Giỏ đã xác nhận | đang kiểm phiên'
                    self.next_session = now
            elif healthy and clear and plateau:
                self._manual('Giỏ vật lý đổi trong lúc chờ kết quả; cần đối chiếu lại')
        if self.job is None:
            if self.state == 'connecting' and now >= self.retry_at:
                self._job('connect')
            elif self.state == 'pending_ack' and now >= self.retry_at:
                self._job('retry')
            elif self.state == 'preflight_wait' and now >= self.retry_at:
                self.state = 'preflight'
                self._job('preflight',self.lease.session)
            elif self.state not in ('sending','preflight','pending_ack') and self.session:
                if not self.config.session_id and now >= self.next_session:
                    self.next_session = now+1
                    self._job('poll')
                elif self.state in ('ready','arming','scan','manual','sync_ready') and now >= self.next_catalog:
                    self.next_catalog = now+self.config.catalog_refresh_seconds
                    self._job('refresh')
                elif self.state == 'sync_ready' and self.config.session_id and now >= self.retry_at:
                    self._job('poll')

    def cancel(self, tracker, now, clear, healthy):
        if self.state in ('sending','pending_ack'):
            self.log('V3 FINAL C | POST chưa có ACK; giữ mã sự kiện và nhật ký, không hủy')
            return False
        target = self.expected_raw  # ACK may already have advanced the authoritative physical baseline.
        plateau = tracker.current(now)
        matched = (plateau is not None and target is not None
                   and abs((plateau.raw-target)/tracker.factor) <= 10.)
        # A broad SQL cart tolerance must not hide an unregistered extra item
        # when the last acknowledged physical baseline is available.
        restored = matched if target is not None else self._physical_cart_matches(tracker,now)
        if not healthy or not clear or plateau is None or not restored:
            if not healthy:
                reason = 'Cảm biến chưa sẵn sàng; chưa hủy lượt'
            elif not clear:
                reason = 'Bỏ tay và vật khỏi vùng ToF, chờ CLEAR rồi bấm C'
            elif plateau is None:
                reason = 'Chờ cân ổn định rồi bấm C'
            else:
                reason = 'Lấy món chưa xác nhận ra, khôi phục đúng giỏ đã ghi nhận rồi bấm C'
            self.status = 'CHƯA HỦY | '+reason
            self.log('V3 FINAL C | '+reason)
            return False
        self.generation += 1
        if self.guard:
            self.guard.refresh(False,now)
        self.lease = self.proof = self.decision = self.guard = None
        self.scan_coordinator = None
        self.early_scan = None
        self.placement.reset()
        self.scanner.begin_transaction()
        self.expected_raw,self.expected_epoch = plateau.raw,tracker.valid_since
        self.interrupted = False
        self.reset_recognition = True
        self._alarm('manual_cancel')
        self.state,self.status = 'release','Đã hủy lượt lỗi; giỏ không đổi | chờ mở khóa'
        self.log('V3 FINAL C | Đã hủy lượt lỗi sau khi khôi phục giỏ | không thêm/xóa sản phẩm')
        return True

    @contextmanager
    def ctrl_c_reset(self):
        try:
            yield
        except KeyboardInterrupt:
            self.log('CTRL+C | dừng V3; kết thúc phiên và tạo giỏ trống, không tare cân')
            self.anomaly.close()
            reply = self.actor.submit('reset').result(timeout=30)
            if reply.error:
                self.log('CTRL+C RESET FAILED | '+reply.error+'; chưa xác nhận giỏ mới')
                raise SystemExit(1) from None
            self.log(f'CTRL+C RESET OK | session {reply.response} | cart empty | GM65 unlocked')

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.guard and not self.guard.claimed:
            self.guard.refresh(False,self.clock())
        self.scanner.close()
        self.anomaly.close()
        self.alarm_executor.shutdown(wait=True,cancel_futures=True)
        self.actor.close()
