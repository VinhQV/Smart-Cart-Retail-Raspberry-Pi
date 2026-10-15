"""Online backend bridge with one durable, idempotent in-flight decision.

V2 stops new cart actions while delivery is uncertain. Offline shopping and
automatic reconciliation are deliberately outside this release.
"""

from collections import Counter
import json
import http.client
import io
from pathlib import Path
import sqlite3
import time
import threading
import urllib.error
import urllib.request
from urllib.parse import quote, unquote, urlsplit


def _request_json_urlopen(base, method, path, payload=None, timeout=5):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        base.rstrip("/") + path, data=body, method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


class JsonHTTPTransport:
    """Giu HTTP/TLS connection rieng cho moi thread; khong replay POST ngam."""

    def __init__(self, timeout=5):
        self.timeout = timeout
        self.local = threading.local()
        self.lock = threading.Lock()
        self.connections = set()
        self.proxies = urllib.request.getproxies()

    def _discard(self, cache, origin, connection):
        cache.pop(origin, None)
        connection.close()
        with self.lock:
            self.connections.discard(connection)

    def request(self, base, method, path, payload=None):
        url = base.rstrip("/") + path
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("Backend URL must be http(s)")
        # Giu kha nang dung proxy nhu urllib tren may co cau hinh proxy.
        if (self.proxies.get(parsed.scheme) and
                not urllib.request.proxy_bypass(parsed.hostname)):
            if self.timeout == 5:
                return _request_json_urlopen(base, method, path, payload)
            return _request_json_urlopen(base, method, path, payload, timeout=self.timeout)
        if parsed.username or parsed.password:
            raise ValueError("Use a backend URL without embedded credentials")
        method = method.upper()
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        origin = (parsed.scheme, parsed.hostname, parsed.port)
        if not hasattr(self.local, "cache"):
            self.local.cache = {}
        cache = self.local.cache
        for attempt in range(2 if method == "GET" else 1):
            connection = cache.get(origin)
            if connection is None:
                cls = (http.client.HTTPSConnection if parsed.scheme == "https"
                       else http.client.HTTPConnection)
                connection = cls(parsed.hostname, parsed.port, timeout=self.timeout)
                cache[origin] = connection
                with self.lock:
                    self.connections.add(connection)
            try:
                connection.request(method, target, body=body, headers={
                    "Content-Type": "application/json", "Accept": "application/json",
                    "ngrok-skip-browser-warning": "true"})
                response = connection.getresponse()
                data = response.read()  # Doc het body de connection co the tai dung.
                if response.will_close:
                    self._discard(cache, origin, connection)
                if not 200 <= response.status < 300:
                    raise urllib.error.HTTPError(url, response.status, response.reason,
                                                 response.headers, io.BytesIO(data))
                return json.loads(data)
            except urllib.error.HTTPError:
                self._discard(cache, origin, connection)
                raise
            except (OSError, http.client.HTTPException):
                self._discard(cache, origin, connection)
                if method != "GET" or attempt:
                    raise  # POST mat ACK: journal retry cung event_id, khong gui lai o day.
            except BaseException:
                self._discard(cache, origin, connection)
                raise

    def close(self):
        with self.lock:
            connections = tuple(self.connections)
            self.connections.clear()
        for connection in connections:
            connection.close()


def request_json(base, method, path, payload=None):
    # Ham don le giu API cu; BackendClient so huu transport lau dai rieng.
    transport = JsonHTTPTransport()
    try:
        return transport.request(base, method, path, payload)
    finally:
        transport.close()


class FrontendSessionChanged(RuntimeError):
    def __init__(self, active_session):
        self.active_session = str(active_session)
        super().__init__("Frontend session changed to " + self.active_session)


def validate_anomaly_response(response, detected):
    if (not isinstance(response, dict) or response.get("success") is False or
            response.get("ok") is False or
            response.get("status") in ("error", "failed", "failure")):
        raise RuntimeError("Server rejected anomaly state: " + str(response))
    data = response.get("data", response)
    if isinstance(data, dict):
        actual = data.get("hasUnscannedProduct", data.get("detected"))
        if actual is not None and actual is not detected:
            raise RuntimeError("Server anomaly state mismatch")


class AnomalyReporter:
    """Dong bo popup GM65 o worker rieng; poll/update khong cho HTTP tren main.

    Day la dat trang thai (co the retry), khong phai POST them/xoa gio.
    Khong xoa canh bao luc khoi dong; reset phien xoa canh bao Pi da so huu.
    """

    PATH = "/api/iot/set-weight-anomaly"

    def __init__(self, base, executor, request=None, log=print, bind_session=False):
        self.base = base.rstrip("/")
        self.executor = executor
        self.transport = JsonHTTPTransport(timeout=2) if request is None else None
        self.request = request or self.transport.request
        self.log = log
        self.bind_session = bind_session
        self.guard = threading.Lock()
        self.desired = None
        self.revision = 0
        self.acknowledged = None
        self.future = None
        self.retry_at = 0.
        self.closed = False

    def lock(self, session, event_id, reason):
        with self.guard:
            key = (str(session), str(event_id))
            if self.desired and self.desired[:2] == key and self.desired[2]:
                return
            self.desired = (*key, True, str(reason))
            self.revision += 1
            self.retry_at = 0.

    def unlock(self):
        # Chi goi sau backend accepted + ToF CLEAR cua giao dich GM65 nay.
        with self.guard:
            if not self.desired or not self.desired[2]:
                return
            self.desired = (*self.desired[:2], False, self.desired[3])
            self.revision += 1
            self.retry_at = 0.

    def reset_session(self, active_session=None):
        # Reset phien do frontend: huy hold cu va xoa canh bao Pi da so huu.
        # Khong xoa canh bao server neu Pi chua bat/khong con job can dong bo.
        with self.guard:
            state = self.desired
            clear_owned = bool(active_session is not None and state is not None and
                               str(active_session) != state[0] and
                               (state[2] or self.acknowledged != self.revision))
            self.desired = ((str(active_session), state[1], False, "frontend_session_reset")
                            if clear_owned else None)
            self.revision += 1
            self.retry_at = 0.
            return clear_owned

    def _send(self, revision, state):
        session, event_id, detected, reason = state
        active = self.request(self.base, "GET", "/api/v1/sessions/active")["id"]
        with self.guard:
            if self.closed or revision != self.revision or str(active) != session:
                return False
        # Chi gui dung cac truong API anomaly backend/frontend da cung cap.
        payload = {"detected": detected}
        if self.bind_session:
            payload.update(session_id=session,client_event_id=event_id)
        if detected:
            if reason == "session_zero_required":
                payload.update(code="pi_cart_not_empty",
                               reason="Phiên mới chưa có giỏ trống được xác nhận bằng cân",
                               message="Vui lòng lấy hết hàng và bỏ tay khỏi giỏ. Cân phải ổn định ở 0 g ±10 g mới được mua.")
            else:
                payload.update(code="pi_unrecognized_item",
                               reason="Cân nặng thay đổi nhưng chưa xác định được sản phẩm",
                               message="Vui lòng quét GM65 và xác nhận vị trí sản phẩm")
        response = self.request(self.base, "POST", self.PATH, payload)
        validate_anomaly_response(response, detected)
        return True

    def poll(self, now=None):
        now = time.monotonic() if now is None else now
        if self.future is not None and self.future.done():
            revision, state, future = self.inflight
            self.future = None
            try:
                sent = future.result()
                with self.guard:
                    current = revision == self.revision and not self.closed
                    if current and sent:
                        self.acknowledged = revision
                    elif current:
                        self.retry_at = now + 2.
                if current and sent:
                    self.log(f"FRONTEND GM65 | detected={state[2]} acknowledged | "
                             f"session {state[0]} | event {state[1][:8]}")
                elif current:
                    self.log("FRONTEND GM65 | frontend session changed; skipped old alert")
            except Exception as exc:
                with self.guard:
                    current = revision == self.revision and not self.closed
                    if current:
                        self.retry_at = now + 2.
                if current:
                    self.log(f"FRONTEND GM65 PENDING | {exc}; retry in 2s; local lock unchanged")
        with self.guard:
            if (self.closed or self.future is not None or self.desired is None or
                    self.acknowledged == self.revision or now < self.retry_at):
                return
            revision, state = self.revision, self.desired
        self.future = self.executor.submit(self._send, revision, state)
        self.inflight = revision, state, self.future

    def close(self):
        with self.guard:
            self.closed = True
        # Close chi dung sender. Context Ctrl+C reset server sau khi sender dung.
        if self.future is not None:
            try:
                self.future.result(timeout=7)
            except Exception:
                pass
        if self.transport:
            self.transport.close()


class PendingStore:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS pending "
                        "(id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
        self.db.commit()

    def get(self):
        row = self.db.execute("SELECT payload FROM pending WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None

    def put(self, payload):
        with self.db:
            self.db.execute("INSERT INTO pending(id,payload) VALUES(1,?)",
                            (json.dumps(payload, ensure_ascii=False),))

    def clear(self):
        with self.db:
            self.db.execute("DELETE FROM pending WHERE id=1")

    def close(self):
        self.db.close()


class BackendClient:
    def __init__(self, base, mapping_file, state_file, fixed_session="", request=request_json):
        self.base = base.rstrip("/")
        self.transport = JsonHTTPTransport() if request is request_json else None
        self._raw_request = self.transport.request if self.transport else request
        self.request = self._firmware_request
        self.fixed_session = fixed_session
        self.store = PendingStore(state_file)
        self.mapping = json.loads(Path(mapping_file).read_text(encoding="utf-8"))[
            "barcode_to_model_class"]
        self.session = None
        self.cart = None
        self.catalog = None

    def _firmware_request(self, base, method, path, payload=None):
        """Firmware chi doc can chuan; khong duoc ghi catalog san pham."""
        endpoint = unquote(urlsplit(path).path).rstrip("/")
        if (endpoint == "/api/v1/products" or endpoint.startswith("/api/v1/products/")):
            if method.upper() != "GET":
                raise RuntimeError("Firmware product catalog is read-only; blocked " + method)
        if (endpoint == "/api/v1/cart/decisions" and isinstance(payload, dict) and
                {"expected_weight_g", "weight_tolerance_g"}.intersection(payload)):
            raise RuntimeError("Cart decision must not contain product standard weights")
        return self._raw_request(base, method, path, payload)

    def connect(self, known_session=None):
        frontend_session = self.fixed_session or known_session or self.request(
            self.base, "GET", "/api/v1/sessions/active")["id"]
        pending = self.store.get()
        if pending and self.fixed_session and pending["session_id"] != self.fixed_session:
            raise RuntimeError("Pending decision belongs to another fixed session; manual review required")
        # Restart: xac nhan payload da gui dung phien cu, sau do moi theo frontend.
        session = pending["session_id"] if pending else frontend_session
        catalog = self.fetch_catalog()
        if pending:
            self.session, self.catalog = session, catalog
            self.deliver_pending()
        else:
            cart = self.request(self.base, "GET", "/api/v1/cart/" + quote(session, safe=""))
            # Chi thay ca 3 sau khi snapshot cua session moi doc thanh cong.
            self.session, self.catalog, self.cart = session, catalog, cart
        if session != frontend_session:
            return self.connect(frontend_session)
        return session

    def fetch_catalog(self):
        """GET catalog khong sua session/pending; co the chay o worker nen."""
        products = self.request(self.base, "GET", "/api/v1/products")
        active = {str(item["barcode"]): item for item in products if item.get("active", True)}
        catalog = {}
        for barcode, label in self.mapping.items():
            product = active.get(str(barcode))
            if product:
                # V1 catalog names may differ from model labels. Barcode joins
                # the two taxonomies; backend_class is sent for API validation.
                catalog[str(barcode)] = {"class": label,
                                         "backend_class": product["vision_class"],
                                         "name": product["name"],
                                         "expected_weight_g": product.get("expected_weight_g"),
                                         "weight_tolerance_g": product.get("weight_tolerance_g")}
                previous = (self.catalog or {}).get(str(barcode))
                if previous is not None and any(
                        previous.get(field) != catalog[str(barcode)][field]
                        for field in ("expected_weight_g", "weight_tolerance_g")):
                    print(f"SQL CATALOG CHANGE | barcode {barcode} | "
                          f"expected_weight_g {previous.get('expected_weight_g')} -> "
                          f"{product.get('expected_weight_g')} | "
                          f"weight_tolerance_g {previous.get('weight_tolerance_g')} -> "
                          f"{product.get('weight_tolerance_g')} | "
                          f"server_updated_at_ms {product.get('updated_at_ms')} | "
                          f"read_at_ms {int(time.time() * 1000)} | source=GET products",
                          flush=True)
        if not catalog:
            raise RuntimeError("No active catalog products match the model mapping")
        return catalog

    def require_frontend_session(self, expected_session):
        """GET active ngay truoc khi gui; khong tao phien hay doi session payload cu."""
        if self.session != expected_session:
            raise FrontendSessionChanged(self.session)
        if not self.fixed_session:
            active = self.request(self.base, "GET", "/api/v1/sessions/active")["id"]
            if str(active) != str(expected_session):
                raise FrontendSessionChanged(active)

    def cart_counts(self):
        if self.cart is None:
            raise RuntimeError("Backend cart is unavailable")
        return Counter({str(item["barcode"]): int(item["quantity"])
                        for item in self.cart["items"]})

    def submit(self, decision):
        if self.store.get():
            raise RuntimeError("A decision is pending backend acknowledgement")
        product = self.catalog.get(decision.barcode)
        if product is None:
            raise RuntimeError("Decision barcode is not in active catalog")
        payload = {
            "client_event_id": decision.event_id,
            "session_id": self.session,
            "action": decision.action,
            "barcode": decision.barcode,
            "verification_mode": ("fusion" if decision.verification_mode == "ai_only"
                                  and decision.delta_weight_g is not None
                                  else decision.verification_mode),
            "created_at_ms": int(time.time() * 1000),
        }
        if payload["verification_mode"] in ("ai_only", "fusion"):
            payload["ai_class"] = product["backend_class"]
            payload["ai_confidence"] = decision.confidence
        if decision.delta_weight_g is not None:
            payload["delta_weight_g"] = decision.delta_weight_g
            payload["weight_source"] = "hx711"
        if decision.require_current_session:
            payload['require_current_session'] = True
        self.store.put(payload)
        return self.deliver_pending()

    def deliver_pending(self):
        payload = self.store.get()
        if payload is None:
            return None
        if payload["session_id"] != self.session:
            raise RuntimeError("Pending decision session mismatch")
        response = self.request(self.base, "POST", "/api/v1/cart/decisions", payload)
        if response.get("client_event_id") != payload["client_event_id"]:
            raise RuntimeError("Backend event ID mismatch; pending decision retained")
        if response.get("decision") not in ("accepted", "rejected"):
            raise RuntimeError("Backend response is uncertain; pending decision retained")
        cart = response.get('cart')
        if payload.get('require_current_session'):
            if (not isinstance(cart,dict) or cart.get('session_id') != payload['session_id']
                    or not isinstance(cart.get('items'),list)):
                raise RuntimeError('Backend cart/session mismatch; pending decision retained')
            for item in cart['items']:
                if (not isinstance(item,dict) or not isinstance(item.get('barcode'),str)
                        or isinstance(item.get('quantity'),bool)
                        or not isinstance(item.get('quantity'),int) or item['quantity'] <= 0):
                    raise RuntimeError('Backend cart item invalid; pending decision retained')
            if cart.get('total_quantity') != sum(item['quantity'] for item in cart['items']):
                raise RuntimeError('Backend cart quantity mismatch; pending decision retained')
        self.cart = response["cart"]
        self.store.clear()
        return response

    def poll_session(self, active=None):
        if self.fixed_session:
            return False
        if active is None:
            active = self.request(self.base, "GET", "/api/v1/sessions/active")["id"]
        if active == self.session:
            return False
        if self.store.get():
            raise RuntimeError("Session changed while a decision is pending")
        self.connect(active)
        return True

    def reset_active_cart(self, bind_session=False):
        """Ctrl+C theo yeu cau nguoi dung: complete phien active, tao gio rong.

        Khong retry ngam POST tao session khi mat ACK. Chi huy journal cua phien
        da duoc server xac nhan completed; khong doi session cua decision cu.
        """
        active = str(self.request(self.base, "GET", "/api/v1/sessions/active")["id"])
        result = self.request(self.base, "POST", "/api/v1/sessions/" +
                              quote(active, safe="") + "/complete")
        if str(result.get("id")) != active or result.get("status") != "completed":
            raise RuntimeError("Session completion not acknowledged; pending retained")
        pending = self.store.get()
        if pending and str(pending["session_id"]) == active:
            self.store.clear()  # Phien da huy ro rang, khong replay ADD/REMOVE khi restart.
        result = self.request(self.base, "POST", "/api/v1/sessions")
        new_session = str(result.get("id") or "")
        if not new_session or new_session == active or result.get("status") != "active":
            raise RuntimeError("New active session not acknowledged")
        cart = self.request(self.base, "GET", "/api/v1/cart/" + quote(new_session, safe=""))
        if cart.get("session_id", new_session) != new_session or cart.get("items") != []:
            raise RuntimeError("New session cart is not confirmed empty; anomaly retained")
        self.session, self.cart = new_session, cart
        current = self.request(self.base, "GET", "/api/v1/sessions/active")["id"]
        if str(current) != new_session:
            raise FrontendSessionChanged(current)
        alarm_payload = {'detected':False}
        if bind_session:
            alarm_payload['session_id'] = new_session
        response = self.request(self.base, "POST", AnomalyReporter.PATH, alarm_payload)
        validate_anomaly_response(response, False)
        return new_session

    def close(self):
        self.store.close()
        if self.transport:
            self.transport.close()
