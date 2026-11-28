"""HTTP permission / settings regression tests. Requires fastapi and httpx."""
import json
import threading
import unittest

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.notification_api import router
    HAVE_HTTP = True
except ImportError:
    HAVE_HTTP = False

from app import db, notifications as nt
import test_notifications as fixtures


@unittest.skipUnless(HAVE_HTTP, 'Install requirements.txt and httpx for API tests')
class NotificationAPITest(unittest.TestCase):
    def setUp(self):
        fixtures.NotificationsTest.setUp(self)
        for uid,role,tid in ((2,'customer_admin',1),(3,'customer_admin',2),(4,'operator',1),(5,'support',None)):
            self.conn.execute("INSERT INTO users(id,tenant_id,username,password_hash,role,created_at)"
                              " VALUES(?,?,?,?,?,?)",(uid,tid,'u'+str(uid),'unused',role,db.now_iso()))
        for uid in range(1,6):
            self.conn.execute("INSERT INTO sessions(id,user_id,created_at,expires_at) VALUES(?,?,?,'2099-01-01T00:00:00Z')",
                              ('session'+str(uid),uid,db.now_iso()))
        self.conn.commit()
        app=FastAPI()
        app.include_router(router)
        self.client=TestClient(app)

    def tearDown(self):
        self.client.close()
        fixtures.NotificationsTest.tearDown(self)

    def req(self,method,path,uid=1,**kwargs):
        self.client.cookies.clear()
        if uid:
            self.client.cookies.set('aiep_session','session'+str(uid))
        return self.client.request(method,'/api/v1/notifications'+path,**kwargs)

    def test_requires_login_and_admin_role(self):
        for uid,expected in ((None,401),(4,403),(5,403),(1,200),(2,200)):
            with self.subTest(uid=uid):
                self.assertEqual(self.req('GET','/settings?tenant_id=1',uid).status_code,expected)

    def test_other_tenant_blocked_on_all_paths(self):
        for method,path,kwargs in (
            ('GET','/settings?tenant_id=2',{}),
            ('GET','/logs?tenant_id=2',{}),
            ('PUT','/settings/telegram?tenant_id=2',{'json':{'version':0}}),
            ('POST','/test/telegram?tenant_id=2',{}),
            ('POST','/logs/1/retry?tenant_id=2',{})):
            with self.subTest(path=path):
                self.assertEqual(self.req(method,path,2,**kwargs).status_code,404)

    def test_save_secret_version_and_audit(self):
        d=nt.defaults('telegram')
        d.update(version=0,bot_token='123:PRIVATE',recipients=['-123'],enabled=True)
        r=self.req('PUT','/settings/telegram?tenant_id=1',2,json=d)
        self.assertEqual(r.status_code,200,r.text)
        self.assertNotIn('PRIVATE',r.text)
        self.assertEqual(r.json()['version'],1)
        self.assertEqual(self.req('PUT','/settings/telegram?tenant_id=1',2,json=d).status_code,409)
        audit=self.conn.execute('SELECT * FROM audit_logs').fetchall()
        self.assertEqual(len(audit),1)
        self.assertNotIn('PRIVATE',json.dumps([dict(x) for x in audit]))
        self.assertEqual(self.req('GET','/settings?tenant_id=2',1).json()['telegram']['bot_token_configured'],False)

    def test_logs_and_retry_scoped_to_tenant(self):
        d=nt.defaults('telegram')
        d.update(version=0,bot_token='123:PRIVATE',recipients=['-123'])
        self.req('PUT','/settings/telegram?tenant_id=1',2,json=d)
        r=self.req('POST','/test/telegram?tenant_id=1',2)
        self.assertEqual(r.status_code,200,r.text)
        rows=self.req('GET','/logs?tenant_id=1',2).json()['logs']
        self.assertEqual(len(rows),1)
        self.assertNotIn('PRIVATE',json.dumps(rows))
        self.assertEqual(self.req('GET','/logs?tenant_id=2',3).json()['total'],0)
        self.assertEqual(self.req('POST',f'/logs/{rows[0]["id"]}/retry?tenant_id=2',3).status_code,400)

    def test_invalid_json_size_and_unknown_channel(self):
        self.assertEqual(self.req('PUT','/settings/telegram?tenant_id=1',content='not json').status_code,400)
        self.assertEqual(self.req('PUT','/settings/telegram?tenant_id=1',json=[]).status_code,400)
        self.assertEqual(self.req('PUT','/settings/telegram?tenant_id=1',content='x'*262145).status_code,413)
        self.assertEqual(self.req('PUT','/settings/other?tenant_id=1',json={}).status_code,404)


if __name__=='__main__':
    unittest.main()
