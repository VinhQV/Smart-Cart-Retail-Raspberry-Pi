import copy
import tempfile
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from database import Database
from online_presence import OnlineJournal, backend_catalog


class OnlineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database('sqlite:///'+str(Path(self.temp.name)/'server.db'), .8)
        self.db.initialize()
        self.db.upsert_product(dict(barcode='12345678', sku='A', name='Product A',
            vision_class='A', price_vnd=5000, expected_weight_g=100,
            weight_tolerance_g=5, active=True))
        self.session = self.db.create_session()['id']
        self.path = str(Path(self.temp.name)/'pi.db')
        self.catalog = {'12345678': {'class':'A','name':'Product A'}}
        self.state = dict(version=6, session_id=self.session, items=[], catalog=self.catalog)

    def request(self, base, method, path, payload=None):
        if method == 'POST':
            return self.db.process_cart_decision(payload)
        if path == '/api/v1/products':
            return self.db.list_products()
        return self.db.cart_snapshot(self.session)

    def journal(self, request=None):
        journal = OnlineJournal(self.path, 'http://test', self.session, self.catalog,
            emit=lambda x: None, request=request or self.request)
        self.addCleanup(journal.close)
        return journal

    def event(self, action='add', event_id='event1', confidence=.95):
        return dict(event_id=event_id, action=action, barcode='12345678',
            label='A', confidence=confidence, created_at_ms=1000)

    def test_add_remove_and_persist(self):
        j = self.journal()
        j.save(self.state, [])
        state = copy.deepcopy(self.state)
        state['items'] = [{'barcode':'12345678'}]
        j.save(state, [self.event()])
        self.assertEqual(self.db.cart_snapshot(self.session)['total_quantity'], 1)
        self.assertEqual(len(j.load()['items']), 1)
        state['items'] = []
        j.save(state, [self.event('remove', 'event2')])
        self.assertEqual(self.db.cart_snapshot(self.session)['total_quantity'], 0)

    def test_lost_response_recovery_no_double_add(self):
        def timeout(base, method, path, payload=None):
            result = self.request(base, method, path, payload)
            if method == 'POST':
                raise TimeoutError('response lost AFTER server commit')
            return result
        j = self.journal(timeout)
        j.save(self.state, [])
        state = copy.deepcopy(self.state)
        state['items'] = [{'barcode':'12345678'}]
        with self.assertRaises(TimeoutError):
            j.save(state, [self.event()])
        j.save(state, [])  # runner finally must not save the unacknowledged cart
        self.assertEqual(len(super(OnlineJournal, j).load()['items']), 0)
        recovered = self.journal()
        self.assertEqual(len(recovered.load()['items']), 1)
        self.assertEqual(self.db.cart_snapshot(self.session)['total_quantity'], 1)

    def test_rejection_preserves_local_cart(self):
        j = self.journal()
        j.save(self.state, [])
        state = copy.deepcopy(self.state)
        state['items'] = [{'barcode':'12345678'}]
        with self.assertRaisesRegex(RuntimeError, 'TU CHOI'):
            j.save(state, [self.event(confidence=.5)])
        j.save(state, [])
        self.assertFalse(super(OnlineJournal, j).load()['items'])
        self.assertEqual(self.db.cart_snapshot(self.session)['total_quantity'], 0)

    def test_remote_mismatch_blocks(self):
        j = self.journal()
        j.save(self.state, [])
        self.db.process_cart_decision(dict(client_event_id='foreign', session_id=self.session,
            action='add', barcode='12345678', verification_mode='barcode_only'))
        with self.assertRaisesRegex(RuntimeError, 'khac nhau'):
            j.load()

    def test_fusion_still_requires_weight_ai_only_checks_class(self):
        payload = dict(session_id=self.session, action='add', barcode='12345678',
            ai_class='A', ai_confidence=.95, verification_mode='fusion')
        self.assertIn('weight_missing', self.db.process_cart_decision(payload)['reasons'])
        payload.update(verification_mode='ai_only', ai_class='B')
        self.assertIn('ai_class_mismatch', self.db.process_cart_decision(payload)['reasons'])
        payload['ai_class'] = 'A'
        self.assertEqual(self.db.process_cart_decision(payload)['decision'], 'accepted')

    def test_model_label_translates_to_backend_class(self):
        catalog = backend_catalog(
            'http://test', {'12345678': {'class':'MODEL_A'}}, self.request)
        self.assertEqual(catalog['12345678']['class'], 'MODEL_A')
        self.assertEqual(catalog['12345678']['backend_class'], 'A')

    def test_network_failure_before_send_recovers(self):
        def disconnected(base, method, path, payload=None):
            if method == 'POST':
                raise ConnectionError('offline')
            return self.request(base, method, path, payload)
        j = self.journal(disconnected)
        j.save(self.state, [])
        state = dict(self.state, items=[{'barcode':'12345678'}])
        with self.assertRaises(ConnectionError):
            j.save(state, [self.event()])
        self.assertEqual(self.db.cart_snapshot(self.session)['total_quantity'], 0)
        self.assertEqual(len(self.journal().load()['items']), 1)

    def test_wrong_session_cannot_replay_pending(self):
        def disconnected(base, method, path, payload=None):
            if method == 'POST':
                raise ConnectionError('offline')
            return self.request(base, method, path, payload)
        j = self.journal(disconnected)
        j.save(self.state, [])
        with self.assertRaises(ConnectionError):
            j.save(dict(self.state, items=[{'barcode':'12345678'}]), [self.event()])
        self.session = self.db.create_session()['id']
        with self.assertRaisesRegex(RuntimeError, 'phien moi'):
            self.journal()

    def test_catalog_preserves_duplicate_class_skus(self):
        self.db.upsert_product(dict(barcode='87654321', sku='B', name='Product B',
            vision_class='A', price_vnd=6000, expected_weight_g=None,
            weight_tolerance_g=None, active=True))
        mapped = dict(self.catalog)
        mapped['87654321'] = {'class':'A', 'name':'Product B'}
        catalog = backend_catalog('http://test', mapped, self.request)
        self.assertEqual(len(catalog), 2)


if __name__ == '__main__':
    unittest.main()
