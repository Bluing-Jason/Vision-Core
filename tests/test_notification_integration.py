"""Full ASGI lifecycle + ingestion worker + notification worker, mocked delivery."""
import copy
import importlib
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
    HAVE_HTTP = True
except ImportError:
    HAVE_HTTP = False

from app import config, db, notifications as nt


@unittest.skipUnless(HAVE_HTTP, 'Install requirements.txt and httpx for integration test')
class NotificationIntegrationTest(unittest.TestCase):
    def test_ingestion_to_both_channels(self):
        with tempfile.TemporaryDirectory() as folder:
            values=copy.deepcopy(config.DEFAULTS)
            for key in values['storage']:
                values['storage'][key]=str(Path(folder)/key)
                if key!='db_path':Path(values['storage'][key]).mkdir()
            values['logging']['file']=str(Path(folder)/'app.log')
            values['server']['base_url']='http://testserver'
            values['security']['session_secret']='integration-test-only'
            class TestConfig:
                def __getitem__(self,k):return values[k]
                def get(self,section,key,default=None):return values.get(section,{}).get(key,default)
            previous=config._cfg
            config._cfg=TestConfig()
            db._local=threading.local()
            main=importlib.import_module('app.main')
            main.cfg=config._cfg
            try:
                with patch.object(nt,'PHOTO_WAIT_SECONDS',0), patch.object(nt,'send_email') as email, patch.object(nt,'send_telegram') as telegram:
                    with TestClient(main.app) as client:
                        r=client.post('/api/v1/auth/login',json={'username':'admin','password':'admin123'})
                        self.assertEqual(r.status_code,200)
                        for ch,b in [('telegram',{'bot_token':'123:LOCAL_TEST','recipients':['-123']}),
                                     ('email',{'host':'smtp.example.com','sender':'a@example.com','recipients':['b@example.com']})]:
                            b.update(version=0,enabled=True)
                            r=client.put('/api/v1/notifications/settings/'+ch+'?tenant_id=1',json=b)
                            self.assertEqual(r.status_code,200,r.text)
                            self.assertEqual(client.post('/api/v1/notifications/test/'+ch+'?tenant_id=1').status_code,200)
                        r=client.post('/api/v1/devices',json={'tenant_id':1,'site_id':1,'name':'測試 VLM'})
                        self.assertEqual(r.status_code,200,r.text)
                        device=r.json()
                        for ev in ['start','snap','video','end']:
                            r=client.post('/api/v1/ingest/events/'+device['device_key'],json={
                                'event':ev,'uuid':'full-integration','sid':'1','vid':'1','vname':'大堂',
                                'types':['吸煙'],'time':int(time.time()*1000),'data':{'desc':'有人吸煙'}})
                            self.assertEqual(r.status_code,200,r.text)
                        logs=[]
                        for _ in range(80):
                            logs=client.get('/api/v1/notifications/logs?tenant_id=1').json()['logs']
                            if len(logs)==4 and all(j['status']=='sent' for j in logs):break
                            time.sleep(.25)
                        self.assertEqual(len(logs),4)
                        self.assertTrue(all(j['status']=='sent' for j in logs),logs)
                        self.assertEqual(email.call_count,2)
                        self.assertEqual(telegram.call_count,2)
                        events=client.get('/api/v1/events').json()['events']
                        self.assertEqual(len(events),1)
                        eid=events[0]['id']
                        self.assertEqual(client.get('/api/v1/events/'+str(eid)).json()['description'],'有人吸煙')
                        self.assertIn('?event='+str(eid)+'#events',telegram.call_args.args[3])
                        self.assertEqual(client.get('/?event='+str(eid)).status_code,200)
                        client.post('/api/v1/auth/logout')
                        self.assertEqual(client.get('/api/v1/events/'+str(eid)).status_code,401)
            finally:
                config._cfg=previous
                db._local=threading.local()


if __name__=='__main__':unittest.main()
