"""Local routing/permission regressions; synthetic media and no network calls."""
import copy
import hashlib
import importlib
import logging
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import config, db, face_privacy as face, media, video_playback, ingest


class FaceFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(config, 'get_config', return_value=copy.deepcopy(config.DEFAULTS)), \
                patch.object(logging, 'FileHandler', return_value=logging.NullHandler()):
            cls.main = importlib.import_module('app.main')

    def setUp(self):
        # Each fixture models a fresh server process. The ingestion module's
        # stop event otherwise remains set after an earlier TestClient lifespan.
        self.stop_ingest()
        ingest._stop.clear()
        face.stop(); video_playback.stop()
        self.old = db._local, db._db_path, self.main.cfg, face._cfg
        base=Path(__file__).resolve().parents[1]/'tools'/'face-privacy-qa'/'tmp'
        base.mkdir(parents=True,exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(prefix='api-',dir=base)
        self.root=Path(self.tmp.name)
        self.cfg=copy.deepcopy(config.DEFAULTS)
        self.cfg['security']['session_secret']='fixture-face-only-signed-url-key'
        for key in self.cfg['storage']:
            self.cfg['storage'][key]=str(self.root/key)
            if key!='db_path':Path(self.cfg['storage'][key]).mkdir(parents=True,exist_ok=True)
        self.main.cfg=self.cfg
        db._local=threading.local(); db.init(self.cfg['storage']['db_path'])
        self.conn=db.get(); self.connections=[self.conn]; self.lock=threading.Lock()
        get=db.get
        def tracked():
            conn=get()
            with self.lock:
                if conn not in self.connections:self.connections.append(conn)
            return conn
        self.track=patch.object(db,'get',side_effect=tracked);self.track.start()
        face.init(self.cfg); video_playback.init()
        stamp=db.now_iso()
        self.conn.execute("INSERT INTO tenants(id,code,name,created_at) VALUES(2,'privacy-other','Other tenant',?)",(stamp,))
        for tid in (1,2):
            self.conn.execute('INSERT INTO ai_servers(id,tenant_id,name,device_key,created_at) VALUES(?,?,?,?,?)',
                              (tid,tid,'Fixture device '+str(tid),'privacy-fixture-device-'+str(tid),stamp))
        for uid,tid,role,grant in [(2,1,'viewer',0),(3,2,'viewer',0),(4,1,'customer_admin',0),
                                   (5,None,'support',0),(6,1,'viewer',1),(7,1,'operator',0)]:
            self.conn.execute('INSERT INTO users(id,tenant_id,username,password_hash,role,face_privacy_access,created_at) VALUES(?,?,?,?,?,?,?)',
                              (uid,tid,'privacy-user-'+str(uid),'unused',role,grant,stamp))
        for uid in range(1,8):
            self.conn.execute("INSERT INTO sessions(id,user_id,created_at,expires_at) VALUES(?,?,?,'2099-01-01T00:00:00Z')",
                              ('privacy-session-'+str(uid),uid,stamp))
        self.conn.commit()
        self.seed(101,201,1,'video','video/mp4',b'RAW-VIDEO-SOURCE-UNCHANGED')
        self.seed(102,202,2,'video','video/mp4',b'OTHER-TENANT-RAW-VIDEO')
        self.seed(103,203,1,'snapshot','image/jpeg',b'\xff\xd8RAW-IMAGE-SOURCE\xff\xd9')
        self.client=TestClient(self.main.app)

    def tearDown(self):
        self.stop_ingest()
        self.client.close();face.stop();video_playback.stop();self.track.stop()
        for conn in self.connections:conn.close()
        db._local,db._db_path,self.main.cfg,face._cfg=self.old
        self.tmp.cleanup()

    @staticmethod
    def stop_ingest():
        ingest.stop()
        for worker in ingest._workers:worker.join(timeout=3)
        assert not any(worker.is_alive() for worker in ingest._workers)
        ingest._workers.clear()

    def req(self,method,path,user=2,**kwargs):
        self.client.cookies.clear()
        if user:self.client.cookies.set('aiep_session','privacy-session-'+str(user))
        return self.client.request(method,path,**kwargs)

    def seed(self,eid,mid,tid,kind,mime,blob):
        stamp='2026-10-26T04:00:00Z'
        self.conn.execute('INSERT INTO events(id,tenant_id,ai_server_id,source_uuid,source_vid,event_types,description,raw_payload,'
                          'snapshot_status,video_status,event_time_ms,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (eid,tid,tid,'privacy-event-'+str(eid),'01','["吸煙"]','Original description','{"image":"RAW_BASE64"}',
                           'ready' if kind=='snapshot' else 'none','ready' if kind=='video' else 'none',1792987200000,stamp,stamp))
        key='t%d/source-%d.%s'%(tid,mid,'mp4' if kind=='video' else 'jpg')
        path=Path(media.abs_path(self.cfg['storage']['media_dir'],key));path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(blob)
        self.conn.execute("INSERT INTO event_media(id,tenant_id,event_id,ai_server_id,media_type,storage_key,mime_type,file_size,checksum,upload_status,created_at) VALUES(?,?,?,?,?,?,?,?,?,'stored',?)",
                          (mid,tid,eid,tid,kind,key,mime,len(blob),hashlib.sha256(blob).hexdigest(),stamp))
        self.conn.commit()

    def policy(self,tid=1,images=True,videos=True,version=1):
        self.conn.execute('INSERT INTO face_privacy_settings(tenant_id,image_enabled,video_enabled,version,updated_at) VALUES(?,?,?,?,?)'
                          ' ON CONFLICT(tenant_id) DO UPDATE SET image_enabled=excluded.image_enabled,video_enabled=excluded.video_enabled,version=excluded.version',
                          (tid,int(images),int(videos),version,db.now_iso()));self.conn.commit()
        self.conn.execute('INSERT OR REPLACE INTO face_policy_history VALUES(?,?,?,?,?)',(tid,version,int(images),int(videos),db.now_iso()))
        for event in self.conn.execute('SELECT id FROM events WHERE tenant_id=?',(tid,)).fetchall():
            face.capture_event(self.conn,event['id'],tid)
        self.conn.commit()

    def cache(self,mid,blob=b'MASKED-DERIVATIVE-CONTENT'):
        row=self.conn.execute('SELECT * FROM event_media WHERE id=?',(mid,)).fetchone()
        digest=face.fingerprint(row,self.cfg);key=face._key(row,digest)
        path=Path(media.abs_path(self.cfg['storage']['media_dir'],key));path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(blob)
        self.conn.execute("INSERT OR REPLACE INTO event_face_privacy(media_id,tenant_id,source_key,policy_version,status,storage_key,file_size,updated_at) VALUES(?,?,?,?,'ready',?,?,?)",
                          (mid,row['tenant_id'],digest,face.settings(row['tenant_id'])['version'],key,len(blob),db.now_iso()));self.conn.commit()
        return path


class FacePrivacyAPITest(FaceFixture):
    def test_default_off_keeps_source_and_new_cache_policy_is_no_store(self):
        response=self.req('GET','/media/203')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'RAW-IMAGE-SOURCE',response.content)
        self.assertIn('no-store',response.headers['cache-control'])
        self.assertFalse(face.settings(1)['image_enabled'])

    def test_settings_require_login_and_explicit_module_permission(self):
        for path in ['/api/v1/face-privacy','/api/v1/face-privacy/options']:
            self.assertEqual(self.req('GET',path,user=None).status_code,401)
            self.assertEqual(self.req('GET',path,user=2).status_code,403)
            self.assertEqual(self.req('GET',path,user=6).status_code,200)
        body={'tenant_id':1,'image_enabled':True,'video_enabled':False,'expected_version':0}
        self.assertEqual(self.req('POST','/api/v1/face-privacy',user=2,json=body).status_code,403)
        self.assertEqual(self.req('POST','/api/v1/face-privacy',user=6,json=body).status_code,200)

    def test_delegated_account_cannot_control_another_tenant(self):
        self.assertEqual(self.req('GET','/api/v1/face-privacy?tenant_id=2',user=6).status_code,404)
        body={'tenant_id':2,'image_enabled':True,'video_enabled':True,'expected_version':0}
        self.assertEqual(self.req('POST','/api/v1/face-privacy',user=6,json=body).status_code,404)
        self.assertFalse(face.settings(2)['image_enabled'])

    def test_support_read_does_not_implicitly_grant_settings_write(self):
        self.assertEqual(self.req('GET','/api/v1/face-privacy?tenant_id=2',user=5).status_code,200)
        body={'tenant_id':2,'image_enabled':True,'video_enabled':True,'expected_version':0}
        self.assertEqual(self.req('POST','/api/v1/face-privacy',user=5,json=body).status_code,403)
        self.assertFalse(self.req('GET','/api/v1/me',user=5).json()['can_manage_face_privacy'])

    def test_settings_use_optimistic_version_and_real_booleans(self):
        body={'tenant_id':1,'image_enabled':True,'video_enabled':False,'expected_version':0}
        response=self.req('POST','/api/v1/face-privacy',user=4,json=body)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['version'],1)
        self.assertEqual(self.req('POST','/api/v1/face-privacy',user=4,json=body).status_code,409)
        body['expected_version']=1;body['video_enabled']='false'
        self.assertEqual(self.req('POST','/api/v1/face-privacy',user=4,json=body).status_code,400)

    def test_admin_grant_validation_and_customer_ownership(self):
        path='/api/v1/users/2'
        self.assertEqual(self.req('PATCH',path,user=4,json={'face_privacy_access':True}).status_code,200)
        self.assertTrue(self.req('GET','/api/v1/me',user=2).json()['face_privacy_access'])
        self.assertTrue(self.req('GET','/api/v1/me',user=2).json()['can_manage_face_privacy'])
        self.assertEqual(self.req('PATCH',path,user=4,json={'face_privacy_access':'false'}).status_code,400)
        self.assertEqual(self.req('PATCH','/api/v1/users/3',user=4,json={'face_privacy_access':True}).status_code,404)
        self.assertEqual(self.req('PATCH','/api/v1/users/5',user=1,json={'face_privacy_access':True}).status_code,400)
        users=self.req('GET','/api/v1/users',user=4).json()['users']
        self.assertTrue(next(user for user in users if user['id']==2)['face_privacy_access'])

    def test_missing_runtime_never_returns_original_image_or_video(self):
        self.policy()
        with patch.object(face,'_options',side_effect=face.FacePrivacyError('face_runtime_missing')):
            for path in ['/media/203','/media/203?download=1','/media/201?download=1','/media/201/play']:
                response=self.req('GET',path)
                self.assertEqual(response.status_code,503,(path,response.text))
                self.assertNotIn(b'RAW-',response.content)
                self.assertIn('no-store',response.headers['cache-control'])

    def test_pending_masks_return_425_without_falling_back(self):
        self.policy()
        with patch.object(face,'_options',return_value={}):
            for path in ['/media/203','/media/201/play']:
                response=self.req('GET',path)
                self.assertEqual(response.status_code,425,response.text)
                self.assertEqual(response.json()['status'],'pending')
                self.assertNotIn(b'RAW-',response.content)

    def test_ready_image_and_video_downloads_serve_only_protected_bytes(self):
        self.policy();image=self.cache(203);video=self.cache(201)
        for path,expected in [('/media/203',image.read_bytes()),('/media/203?download=1',image.read_bytes()),
                              ('/media/201?download=1',video.read_bytes()),('/media/201/play',video.read_bytes())]:
            response=self.req('GET',path)
            self.assertEqual(response.status_code,200,(path,response.text))
            self.assertEqual(response.content,expected)
        response=self.req('GET','/media/201/play',headers={'Range':'bytes=2-7'})
        self.assertEqual(response.status_code,206)
        self.assertEqual(response.content,video.read_bytes()[2:8])
        self.assertEqual(self.req('HEAD','/media/203').content,b'')

    def test_signed_media_and_privacy_state_keep_tenant_guards(self):
        self.policy();self.cache(203)
        exp,sig=media.sign_media(self.cfg['security']['session_secret'],203,1,900)
        query='?t=1&e=%d&s=%s'%(exp,sig)
        self.assertEqual(self.req('GET','/media/203'+query,user=None).status_code,200)
        self.assertEqual(self.req('GET','/api/v1/media/203/privacy'+query,user=None).status_code,200)
        for path in ['/media/203','/api/v1/media/203/privacy','/api/v1/media/201/playback','/media/201/play','/video/201']:
            self.assertEqual(self.req('GET',path,user=3).status_code,404,path)

    def test_old_unmasked_h264_cache_is_not_used_after_enabling(self):
        self.policy()
        with patch.object(face,'_options',side_effect=face.FacePrivacyError('face_runtime_missing')), \
                patch.object(video_playback,'ready_path',return_value='raw-compatible-copy') as legacy:
            response=self.req('GET','/media/201/play')
            self.assertEqual(response.status_code,503)
            legacy.assert_not_called()

    def test_event_and_wall_urls_are_revisioned_and_raw_technical_json_is_hidden(self):
        self.policy(version=7)
        before=self.conn.execute('SELECT raw_payload FROM events WHERE id=103').fetchone()[0]
        self.conn.execute('INSERT INTO event_objects(tenant_id,event_id,object_index,metadata,created_at) VALUES(1,103,1,?,?)',
                          ('{"raw_image":"sensitive"}',db.now_iso()));self.conn.commit()
        data=self.req('GET','/api/v1/events/103',user=4).json()
        self.assertNotIn('raw_payload',data)
        self.assertIsNone(data['objects'][0]['metadata'])
        self.assertEqual(data['snapshot_privacy_version'],7)
        self.assertIn('pv=7',data['snapshot_url'])
        self.assertIn('pv=7',data['media'][0]['url'])
        self.assertEqual(before,self.conn.execute('SELECT raw_payload FROM events WHERE id=103').fetchone()[0])
        rows=self.main._wall_events(10,1)
        self.assertTrue(any('pv=7' in (event['media_url'] or '') for event in rows))

    def test_settings_changes_preserve_previously_ready_historical_derivative(self):
        self.policy(version=1);self.cache(203)
        self.policy(version=2)
        with patch.object(face,'_options',side_effect=face.FacePrivacyError('face_runtime_missing')):
            self.assertEqual(self.req('GET','/media/203?pv=1').status_code,200)
        self.policy(images=False,videos=False,version=3)
        response=self.req('GET','/media/203?pv=1')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'MASKED',response.content)


if __name__=='__main__':unittest.main()
