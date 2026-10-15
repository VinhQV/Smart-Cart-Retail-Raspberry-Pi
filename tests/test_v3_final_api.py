"""FastAPI contract exercised against a temporary, real SQLite database."""
from runtime_paths import PI_DIR
from dataclasses import replace
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(PI_DIR.parent/'backend'))
from database import Database
try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None


@unittest.skipIf(TestClient is None,'Install backend requirements and httpx to check HTTP API')
class FinalApiTest(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.db=Database('sqlite:///'+str(Path(self.folder.name)/'cart.db'),.8)
        self.db.initialize()
        spec=importlib.util.spec_from_file_location('v3_final_api',PI_DIR.parent/'backend/main.py')
        self.module=importlib.util.module_from_spec(spec)
        sys.modules[spec.name]=self.module
        self.addCleanup(sys.modules.pop,spec.name,None)
        spec.loader.exec_module(self.module)
        self.module.database=self.db
        self.module.settings=replace(self.module.settings,thingsboard_enabled=False)
        # HTTP only: no external telemetry worker or production database is started.
        self.client=TestClient(self.module.app)
        self.addCleanup(self.client.close)
        self.code='8936040077271'
        product=dict(barcode=self.code,sku='poca',name='Poca',vision_class='BIMBIMPOCA',
            price_vnd=10000,expected_weight_g=39.1,weight_tolerance_g=5.,active=True)
        response=self.client.put('/api/v1/products/'+self.code,json=product)
        self.assertEqual(response.status_code,200)
        self.sid=self.client.post('/api/v1/sessions').json()['id']

    def payload(self,event='http1',action='add'):
        return dict(client_event_id=event,session_id=self.sid,action=action,barcode=self.code,
            verification_mode='fusion',ai_class='BIMBIMPOCA',ai_confidence=.93,
            delta_weight_g=39.1 if action=='add' else -39.1,weight_source='hx711',
            require_current_session=True)

    def test_health_cart_and_duplicate_transaction_contract(self):
        health=self.client.get('/health').json()
        self.assertTrue(health['cart_decision_contract']['current_session_guard'])
        for _ in range(2):
            response=self.client.post('/api/v1/cart/decisions',json=self.payload())
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()['decision'],'accepted')
            self.assertEqual(response.json()['cart']['session_id'],self.sid)
            self.assertEqual(response.json()['cart']['total_quantity'],1)
        remove=self.client.post('/api/v1/cart/decisions',json=self.payload('http2','remove'))
        self.assertEqual(remove.json()['decision'],'accepted')
        self.assertEqual(self.client.get('/api/v1/cart/'+self.sid).json()['total_quantity'],0)

    def test_frontend_session_switch_rejects_stale_item_and_popup(self):
        new=self.client.post('/api/v1/sessions').json()['id']
        result=self.client.post('/api/v1/cart/decisions',json=self.payload()).json()
        self.assertEqual(result['decision'],'rejected')
        self.assertIn('frontend_session_changed',result['reasons'])
        stale=self.client.post('/api/iot/set-weight-anomaly',json=dict(detected=True,session_id=self.sid))
        self.assertEqual(stale.status_code,409)
        for value in (True,False):
            response=self.client.post('/api/iot/set-weight-anomaly',json=dict(
                detected=value,session_id=new,client_event_id='hold1'))
            self.assertEqual(response.status_code,200)
            self.assertIs(response.json()['data']['hasUnscannedProduct'],value)
            self.assertIs(self.client.get('/api/v1/cart/'+new).json()['hasUnscannedProduct'],value)

    def test_final_barcode_without_weight_is_rejected_without_mutation(self):
        data=self.payload();data['verification_mode']='barcode_only';data.pop('delta_weight_g')
        response=self.client.post('/api/v1/cart/decisions',json=data)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['decision'],'rejected')
        self.assertEqual(response.json()['cart']['total_quantity'],0)


if __name__=='__main__':unittest.main()
