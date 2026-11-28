"""Offline durable privacy job, source preservation and promotion regressions."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from app import db,face_privacy as face
from app.config import DEFAULTS

SAFE=b'\xff\xd8\xff\xe0'+b'derivative-only-fixture'*20


class FakeProcess:
    pid=1234567
    returncode=None
    def __init__(self,callback=None,reason=None):self.callback=callback;self.reason=reason
    def communicate(self,input=None,timeout=None):
        payload=json.loads(input)
        if self.callback:self.callback(payload)
        if self.reason:
            self.returncode=1
            return json.dumps({'ok':False,'reason':self.reason}).encode(),b''
        Path(payload['output']).write_bytes(SAFE)
        self.returncode=0
        return b'{"ok":true,"faces":1,"frames":1}',b''
    def poll(self):return self.returncode
    def wait(self,timeout=None):return self.returncode


class FacePrivacyManagerTest(unittest.TestCase):
    def setUp(self):
        face.stop();face._stop.clear();face._cancel_active.clear()
        self.old=db._local,db._db_path,face._cfg
        self.tmp=tempfile.TemporaryDirectory();self.base=Path(self.tmp.name)
        db._local=threading.local();db.init(str(self.base/'db.sqlite'));self.conn=db.get()
        self.cfg=copy.deepcopy(DEFAULTS);self.cfg['storage']['media_dir']=str(self.base/'media')
        face.init(self.cfg)
        self.conn.execute("INSERT INTO tenants(id,code,name,created_at) VALUES(2,'privacy-other','Other',?)",(db.now_iso(),))
        self.conn.commit()
        self.path=self.seed(1)
        self.options={'python':sys.executable,'model':str(self.base/'model'),'ffmpeg':None,'ffprobe':None,'timeout':10}

    def tearDown(self):
        face.stop();self.conn.close();db._local,db._db_path,face._cfg=self.old;self.tmp.cleanup()

    def seed(self,mid,tid=1):
        key='t%d/original-%d.jpg'%(tid,mid);path=self.base/'media'/key
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'\xff\xd8\xff'+('original%d'%mid).encode()*30)
        self.conn.execute("INSERT INTO event_media(id,tenant_id,ai_server_id,media_type,storage_key,mime_type,file_size,checksum,upload_status,created_at) VALUES(?,?,1,'snapshot',?,'image/jpeg',?,?,'stored',?)",
                          (mid,tid,key,path.stat().st_size,hashlib.sha256(path.read_bytes()).hexdigest(),db.now_iso()))
        self.conn.commit();return path

    def row(self,mid=1):return self.conn.execute('SELECT * FROM event_media WHERE id=?',(mid,)).fetchone()
    def job(self,mid=1):return self.conn.execute('SELECT * FROM event_face_privacy WHERE media_id=?',(mid,)).fetchone()
    def enable(self,tid=1,version=1,videos=True):
        self.conn.execute("INSERT INTO face_privacy_settings(tenant_id,image_enabled,video_enabled,version,updated_at) VALUES(?,1,?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET image_enabled=1,video_enabled=excluded.video_enabled,version=excluded.version",(tid,int(videos),version,db.now_iso()))
        for row in self.conn.execute('SELECT * FROM event_media WHERE tenant_id=?',(tid,)).fetchall():face.capture_media(self.conn,row)
        self.conn.commit()
    def enqueue(self,mid=1):
        # Fixture media 2 represents a later arrival under the already-enabled policy.
        if mid!=1:
            face.capture_media(self.conn,self.row(mid));self.conn.commit()
        with patch.object(face,'_options',return_value=self.options):return face.request(self.conn,self.row(mid),self.cfg)
    def build(self,process=None):
        with patch.object(face,'_options',return_value=self.options),patch.object(face.subprocess,'Popen',return_value=process or FakeProcess()) as popen:
            face._process(self.job(),self.cfg)
        return popen

    def test_default_off_has_no_enqueue_or_runtime_dependency(self):
        self.assertFalse(face.enabled(self.row()))
        with patch.object(face,'_options',side_effect=AssertionError('must not start runtime')):
            self.assertEqual(face.request(self.conn,self.row(),self.cfg)['status'],'disabled')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_face_privacy').fetchone()[0],0)

    def test_enqueue_is_durable_bounded_and_deduplicated(self):
        self.enable();self.assertEqual(self.enqueue()['status'],'pending');self.assertEqual(self.enqueue()['status'],'pending')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_face_privacy').fetchone()[0],1)
        self.seed(2)
        with patch.object(face,'MAX_QUEUE',1):self.assertEqual(self.enqueue(2)['reason'],'face_queue_full')

    def test_real_job_protocol_atomic_cache_and_original_preservation(self):
        before=self.path.read_bytes();source=dict(self.row());self.enable();self.enqueue();call=self.build()
        self.assertEqual(self.job()['status'],'ready')
        protected=face.ready_path(self.conn,self.row(),self.cfg)
        self.assertEqual(Path(protected).read_bytes(),SAFE);self.assertEqual(self.path.read_bytes(),before);self.assertEqual(dict(self.row()),source)
        self.assertIn('-I',call.call_args.args[0]);self.assertNotIn('shell',call.call_args.kwargs)
        self.assertEqual(self.job()['faces'],1)
        self.assertFalse(list(Path(protected).parent.glob('*.part*')))

    def test_ready_cache_stays_safe_if_runtime_temporarily_missing(self):
        self.enable();self.enqueue();self.build()
        with patch.object(face,'_options',side_effect=face.FacePrivacyError('face_runtime_missing')):
            self.assertEqual(face.request(self.conn,self.row(),self.cfg)['status'],'ready')

    def test_missing_runtime_never_returns_a_source_path(self):
        self.enable()
        with patch.object(face,'_options',side_effect=face.FacePrivacyError('face_runtime_missing')):
            state=face.request(self.conn,self.row(),self.cfg)
            self.assertEqual(state['status'],'unavailable');self.assertEqual(state['reason'],'face_runtime_missing')
        self.assertIsNone(face.ready_path(self.conn,self.row(),self.cfg))
        self.assertNotIn(str(self.path),str(state))

    def test_same_size_source_replacement_invalidates_cached_copy(self):
        self.enable();self.enqueue();self.build();old=face.ready_path(self.conn,self.row(),self.cfg)
        self.path.write_bytes(b'X'*self.path.stat().st_size)
        os.utime(self.path,ns=(self.path.stat().st_atime_ns,self.path.stat().st_mtime_ns+1000000))
        self.assertIsNone(face.ready_path(self.conn,self.row(),self.cfg));self.assertEqual(self.enqueue()['status'],'pending')
        self.assertFalse(Path(old).exists())

    def test_future_policy_revision_preserves_historical_ready_copy(self):
        self.enable();self.enqueue();self.build();self.enable(version=2)
        self.assertIsNotNone(face.ready_path(self.conn,self.row(),self.cfg));self.assertEqual(self.enqueue()['version'],1)

    def test_settings_change_during_processing_does_not_change_captured_pixels(self):
        self.enable();self.enqueue();oldkey=face._key(self.row(),self.job()['source_key'])
        self.build(FakeProcess(callback=lambda _:self.enable(version=2)))
        self.assertEqual(self.job()['status'],'ready');self.assertTrue((self.base/'media'/oldkey).exists())

    def test_deletion_during_processing_cannot_recreate_output_or_job(self):
        self.enable();self.enqueue();target=face._path(self.cfg,face._key(self.row(),self.job()['source_key']))
        def remove(_):self.conn.execute('DELETE FROM event_media WHERE id=1');self.conn.commit()
        self.build(FakeProcess(callback=remove))
        self.assertIsNone(self.job());self.assertFalse(target.exists());self.assertFalse(face._partial(target).exists())

    def test_model_failure_is_cooldown_not_raw_fallback(self):
        self.enable();self.enqueue();self.build(FakeProcess(reason='face_detection_failed'))
        self.assertEqual(self.job()['status'],'failed')
        self.assertIsNone(face.ready_path(self.conn,self.row(),self.cfg))
        with patch.object(face,'_options',return_value=self.options):
            state=face.request(self.conn,self.row(),self.cfg,retry_failed=True)
            self.assertEqual(state['status'],'failed');self.assertGreater(state['retry_after_seconds'],0)

    def test_foreign_tenant_source_and_cache_redirect_are_rejected(self):
        self.enable();foreign=dict(self.row());foreign['tenant_id']=2;self.enable(2)
        with self.assertRaises(face.FacePrivacyError):face._source(foreign,self.cfg)
        self.assertIsNone(face.ready_path(self.conn,foreign,self.cfg))
        self.enqueue();self.build()
        self.conn.execute("UPDATE event_face_privacy SET storage_key='t2/face-privacy/1-"+'a'*64+".jpg' WHERE media_id=1");self.conn.commit()
        self.assertIsNone(face.ready_path(self.conn,self.row(),self.cfg))
        self.assertTrue(all('/t1/' in p.replace('\\','/') for p in face.cleanup_paths(self.conn,[1],self.cfg)))

    def test_restart_cleans_exact_partial_and_recovers_processing(self):
        self.enable();self.enqueue();target=face._path(self.cfg,face._key(self.row(),self.job()['source_key']));target.parent.mkdir(parents=True)
        part=face._partial(target);part.write_bytes(b'incomplete');other=part.with_name('unrelated.part.jpg');other.write_bytes(b'keep')
        self.conn.execute("UPDATE event_face_privacy SET status='processing'");self.conn.commit();face.init(self.cfg)
        self.assertEqual(self.job()['status'],'pending');self.assertFalse(part.exists());self.assertTrue(other.exists())

    def test_source_checksum_mismatch_prevents_worker_start(self):
        self.enable();self.path.write_bytes(b'Z'*self.path.stat().st_size);self.enqueue()
        with patch.object(face,'_options',return_value=self.options),patch.object(face.subprocess,'Popen') as popen:face._process(self.job(),self.cfg)
        popen.assert_not_called();self.assertEqual(self.job()['last_error'],'source_changed')

    def test_heatmaps_follow_image_policy_and_video_switch_is_independent(self):
        self.enable(videos=False);row=dict(self.row());row['media_type']='heatmap_density';self.assertTrue(face.enabled(row))
        self.conn.execute('UPDATE face_privacy_settings SET video_enabled=0');self.conn.commit()
        row['media_type']='video';row['mime_type']='video/mp4';self.assertFalse(face.enabled(row))

    def test_historic_snapshot_without_mime_still_requires_masking(self):
        self.enable();row=dict(self.row());row['mime_type']=None
        self.assertTrue(face.enabled(row))


if __name__=='__main__':unittest.main()
