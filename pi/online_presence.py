"""Fail-closed online journal with durable, idempotent decision recovery."""
from collections import Counter
import json
import urllib.request
from urllib.parse import quote
from ai_first_engine import Journal


def request_json(base, method, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    request = urllib.request.Request(base.rstrip('/')+path, data=data, method=method,
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


class OnlineJournal(Journal):
    def __init__(self, path, base, session, catalog, emit=print, request=request_json):
        super().__init__(path)
        self.base, self.session, self.catalog = base, session, catalog
        self.emit, self.request, self.failed = emit, request, False
        self.db.execute('CREATE TABLE IF NOT EXISTS online_pending (id INTEGER PRIMARY KEY, body TEXT NOT NULL)')
        self.db.commit()
        try:
            self.recover()
        except BaseException:
            self.db.close()
            raise

    def call(self, method, path, payload=None):
        return self.request(self.base, method, path, payload)

    def check_cart(self, state):
        remote = self.call('GET', '/api/v1/cart/'+quote(self.session, safe=''))
        expected = Counter(item['barcode'] for item in (state or {}).get('items', []))
        actual = Counter({str(item['barcode']): int(item['quantity']) for item in remote['items']})
        if actual != expected:
            raise RuntimeError('Gio Pi/backend khac nhau. Dung de doi soat; khong tu ghi de gio.')

    def load(self):
        state = super().load()
        if state and (state.get('backend_url') != self.base or state.get('session_id') != self.session):
            raise RuntimeError('State thuoc backend/session khac; dung state-file rieng.')
        self.check_cart(state)
        return state

    def save(self, state, events):
        if self.failed:
            return  # Never persist the ledger's unacknowledged in-memory mutation on close.
        state = dict(state, session_id=self.session, backend_url=self.base)
        if not events:
            return super().save(state, [])
        if len(events) != 1:
            raise ValueError('Moi giao dich chi 1 mon')
        event = dict(events[0], session_id=self.session)
        payload = dict(client_event_id=event['event_id'], session_id=self.session,
            action=event['action'], barcode=event['barcode'],
            verification_mode='ai_only' if event['action']=='add' else 'barcode_only',
            created_at_ms=event['created_at_ms'])
        if event['action']=='add':
            # The detector label may intentionally differ from the backend's
            # existing vision_class.  The barcode mapping selects the product;
            # send the backend taxonomy when validating the decision.
            product = self.catalog.get(str(event['barcode']), {})
            payload.update(
                ai_class=product.get('backend_class', event['label']),
                ai_confidence=event['confidence'],
            )
        pending = dict(state=state, event=event, payload=payload)
        try:
            self.check_cart(super().load())
            with self.db:
                self.db.execute('INSERT INTO online_pending VALUES (1,?)', (json.dumps(pending),))
            self.recover()
        except BaseException:
            self.failed = True
            raise

    def recover(self):
        row = self.db.execute('SELECT body FROM online_pending WHERE id=1').fetchone()
        if not row:
            return
        pending = json.loads(row[0])
        if (pending['state'].get('backend_url') != self.base
                or pending['payload']['session_id'] != self.session):
            raise RuntimeError('Con giao dich session/backend cu; khong chuyen sang phien moi.')
        result = self.call('POST', '/api/v1/cart/decisions', pending['payload'])
        if result.get('client_event_id') != pending['payload']['client_event_id']:
            raise RuntimeError('Backend tra sai ma giao dich; giu pending de doi soat')
        if result.get('decision') == 'rejected':
            # Rejections are definitive; preserve the last acknowledged cart.
            with self.db:
                self.db.execute('DELETE FROM online_pending WHERE id=1')
            raise RuntimeError('BACKEND TU CHOI | '+str(result.get('reasons')))
        if result.get('decision') != 'accepted':
            raise RuntimeError('Backend chua xac nhan; giu pending')
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO events VALUES (?,?)',
                (pending['event']['event_id'], json.dumps(pending['event'])))
            self.db.execute('INSERT OR REPLACE INTO state VALUES (1,?)', (json.dumps(pending['state']),))
            self.db.execute('DELETE FROM online_pending WHERE id=1')
        self.emit(f"BACKEND ACCEPTED | {pending['payload']['action']} | {pending['payload']['barcode']} | Gio {result['cart']['total_quantity']}")


def backend_catalog(base, mapped, request=request_json):
    products = request(base, 'GET', '/api/v1/products')
    active = {str(p['barcode']): p for p in products if p.get('active', True)}
    catalog = {}
    for barcode, mapping in mapped.items():
        product = active.get(str(barcode))
        if product is None:
            continue
        # Keep the model label for local detection/counting, but remember the
        # database taxonomy used by /cart/decisions. Barcode is the stable join.
        catalog[str(barcode)] = {
            'class': mapping['class'],
            'backend_class': product.get('vision_class'),
            'name': product['name'],
        }
    if not catalog:
        raise ValueError('Backend khong co san pham phu hop model/mapping')
    return catalog
