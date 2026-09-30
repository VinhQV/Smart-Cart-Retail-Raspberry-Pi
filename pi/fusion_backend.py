"""Online backend bridge with one durable, idempotent in-flight decision.

V2 stops new cart actions while delivery is uncertain. Offline shopping and
automatic reconciliation are deliberately outside this release.
"""

from collections import Counter
import json
from pathlib import Path
import sqlite3
import time
import urllib.request
from urllib.parse import quote


def request_json(base, method, path, payload=None):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        base.rstrip("/") + path, data=body, method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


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
        self.request = request
        self.fixed_session = fixed_session
        self.store = PendingStore(state_file)
        self.mapping = json.loads(Path(mapping_file).read_text(encoding="utf-8"))[
            "barcode_to_model_class"]
        self.session = None
        self.cart = None
        self.catalog = None

    def connect(self):
        session = self.fixed_session or self.request(
            self.base, "GET", "/api/v1/sessions/active")["id"]
        pending = self.store.get()
        if pending and pending["session_id"] != session:
            raise RuntimeError("Pending decision belongs to another session; manual review required")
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
                                         "name": product["name"]}
        if not catalog:
            raise RuntimeError("No active catalog products match the model mapping")
        self.session, self.catalog = session, catalog
        if pending:
            self.deliver_pending()
        else:
            self.cart = self.request(self.base, "GET", "/api/v1/cart/" + quote(session, safe=""))
        return session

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
            "verification_mode": decision.verification_mode,
            "created_at_ms": int(time.time() * 1000),
        }
        if decision.verification_mode == "ai_only":
            payload["ai_class"] = product["backend_class"]
            payload["ai_confidence"] = decision.confidence
        if decision.delta_weight_g is not None:
            payload["delta_weight_g"] = decision.delta_weight_g
            payload["weight_source"] = "hx711"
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
        self.cart = response["cart"]
        self.store.clear()
        return response

    def poll_session(self):
        if self.fixed_session:
            return False
        active = self.request(self.base, "GET", "/api/v1/sessions/active")["id"]
        if active == self.session:
            return False
        if self.store.get():
            raise RuntimeError("Session changed while a decision is pending")
        self.connect()
        return True

    def close(self):
        self.store.close()
