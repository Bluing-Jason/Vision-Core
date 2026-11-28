"""Face privacy at outgoing photo, report, deletion and retention boundaries."""
from pathlib import Path
import threading
import time
from unittest.mock import patch
from fastapi.testclient import TestClient

from app import db, face_privacy as face, notifications, reconciler, reports
from tests.test_face_privacy_api import FaceFixture


class FacePrivacyIntegrationsTest(FaceFixture):
    def setUp(self):
        super().setUp();reports.stop();self.old_reports=reports._cfg;reports.init(self.cfg)

    def tearDown(self):
        reports.stop();reports._cfg=self.old_reports;super().tearDown()

    def report(self,include_images=True):
        body={'tenant_id':1,'start_date':'2026-10-26','end_date':'2026-10-26',
              'time_basis':'recorded','include_images':include_images}
        response=self.req('POST','/api/v1/reports',json=body)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def ready_report(self,job_id,version=0):
        path=reports._job_path(1,job_id);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'PK-REPORT-SNAPSHOT')
        self.conn.execute("UPDATE report_jobs SET status='ready',phase='ready',privacy_version=?,file_size=? WHERE id=?",
                          (version,path.stat().st_size,job_id));self.conn.commit();return path

    def test_photo_loader_uses_masked_copy_and_never_mutates_original(self):
        self.policy();protected=self.cache(203,b'\xff\xd8\xffMASKED-JPEG\xff\xd9')
        source=self.conn.execute('SELECT * FROM event_media WHERE id=203').fetchone()
        original=Path(self.cfg['storage']['media_dir'])/source['storage_key'];before=original.read_bytes()
        info=notifications.snapshot_info({'tenant_id':1,'event_id':103})
        self.assertEqual(info['id'],203)
        with patch.object(face,'wait_path',side_effect=AssertionError('Must not block notification queue')):
            photo,note=notifications.load_photo(info,self.cfg)
        self.assertEqual(photo,(protected.read_bytes(),'image/jpeg'));self.assertIsNone(note)
        self.assertEqual(original.read_bytes(),before)

    def test_photo_processing_failure_waits_without_text_or_raw_fallback(self):
        self.policy()
        info=notifications.snapshot_info({'tenant_id':1,'event_id':103})
        with patch.object(face,'request',return_value={'status':'unavailable','reason':'face_runtime_missing'}):
            with self.assertRaises(notifications.PhotoPending):notifications.load_photo(info,self.cfg)

    def test_reports_embed_protected_snapshot_path_only(self):
        self.policy();protected=self.cache(203)
        events=[{'id':103,'has_snapshot':True}]
        with patch.object(face,'wait_path',return_value=str(protected)) as wait:
            snapshots=reports._snapshots(1,events)
        self.assertEqual(snapshots[103],{'path':str(protected),'mime':'image/jpeg'})
        self.assertEqual(wait.call_args.args[0]['id'],203)

    def test_reports_unavailable_mask_produces_unreadable_cell_marker_without_source(self):
        self.policy()
        with patch.object(face,'wait_path',side_effect=face.FacePrivacyError('face_runtime_missing')):
            snapshots=reports._snapshots(1,[{'id':103,'has_snapshot':True}])
        self.assertNotIn('path',snapshots[103])
        self.assertIn('人臉馬賽克',snapshots[103]['note'])

    def test_historical_xlsx_is_not_changed_or_blocked_by_future_mask_settings(self):
        job=self.report();original=self.ready_report(job['id'],version=0)
        self.policy(version=1)
        response=self.req('GET','/api/v1/reports/'+job['id']+'/download')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.content,original.read_bytes())
        self.assertTrue(original.is_file())

    def test_current_policy_report_and_image_free_report_remain_downloadable(self):
        self.policy(version=7)
        current=self.report();self.ready_report(current['id'],version=7)
        response=self.req('GET','/api/v1/reports/'+current['id']+'/download')
        self.assertEqual(response.status_code,200)
        no_images=self.report(include_images=False);self.ready_report(no_images['id'],version=0)
        self.assertEqual(self.req('GET','/api/v1/reports/'+no_images['id']+'/download').status_code,200)

    def test_settings_changed_during_report_write_preserves_snapshot_report(self):
        job=self.report()
        self.conn.execute("UPDATE report_jobs SET status='processing' WHERE id=?",(job['id'],));self.conn.commit()
        def changing_writer(path,context,events,snapshots,include_images=True,progress=None):
            Path(path).write_bytes(b'PK-OLD-POLICY-REPORT')
            self.policy(version=1)
        row=self.conn.execute('SELECT * FROM report_jobs WHERE id=?',(job['id'],)).fetchone()
        reports._stop.clear()
        with patch('app.report_workbook.write_report',side_effect=changing_writer):reports._build(row)
        result=self.conn.execute('SELECT * FROM report_jobs WHERE id=?',(job['id'],)).fetchone()
        self.assertEqual(result['status'],'ready')
        self.assertTrue(reports._job_path(1,job['id']).exists())

    def test_report_expired_during_write_cannot_be_revived_by_old_worker(self):
        job=self.report()
        self.conn.execute("UPDATE report_jobs SET status='processing' WHERE id=?",(job['id'],));self.conn.commit()
        def expiring_writer(path,*args,**kwargs):
            Path(path).write_bytes(b'PK-EXPIRED-JOB')
            self.conn.execute("UPDATE report_jobs SET status='expired' WHERE id=?",(job['id'],));self.conn.commit()
        row=self.conn.execute('SELECT * FROM report_jobs WHERE id=?',(job['id'],)).fetchone()
        reports._stop.clear()
        with patch('app.report_workbook.write_report',side_effect=expiring_writer):reports._build(row)
        self.assertNotEqual(self.conn.execute('SELECT status FROM report_jobs WHERE id=?',(job['id'],)).fetchone()[0],'ready')
        self.assertFalse(reports._job_path(1,job['id']).exists())

    def test_delete_event_cancels_masking_and_removes_only_owned_cache(self):
        self.policy();own=self.cache(203)
        self.policy(tid=2);other=self.cache(202)
        with patch.object(face,'cancel',wraps=face.cancel) as cancel:
            response=self.req('DELETE','/api/v1/events/103',user=4)
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(any(203 in call.args[0] for call in cancel.call_args_list))
        self.assertFalse(own.exists());self.assertTrue(other.is_file())
        self.assertIsNone(self.conn.execute('SELECT * FROM event_face_privacy WHERE media_id=203').fetchone())

    def test_retention_removes_mask_copy_and_cache_row_before_marking_purged(self):
        self.policy();own=self.cache(203)
        self.conn.execute("UPDATE event_media SET created_at='2000-01-01T00:00:00Z' WHERE id=203")
        self.conn.execute('UPDATE tenants SET media_retention_days=1 WHERE id=1');self.conn.commit()
        reconciler.purge_expired_media(self.cfg['storage']['media_dir'],self.cfg)
        self.assertFalse(own.exists())
        self.assertIsNone(self.conn.execute('SELECT * FROM event_face_privacy WHERE media_id=203').fetchone())
        self.assertEqual(self.conn.execute('SELECT upload_status FROM event_media WHERE id=203').fetchone()[0],'purged')

    def test_raw_ingest_log_is_hidden_by_policy_without_changing_database(self):
        self.policy()
        self.conn.execute("INSERT INTO ingest_raw_log(ai_server_id,channel,body_text,received_at) VALUES(1,'events','RAW_BASE64_IMAGE',?)",(db.now_iso(),));self.conn.commit()
        response=self.req('GET','/api/v1/ingest-log',user=4)
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn('RAW_BASE64_IMAGE',response.text)
        self.assertEqual(self.conn.execute('SELECT body_text FROM ingest_raw_log ORDER BY id DESC LIMIT 1').fetchone()[0],'RAW_BASE64_IMAGE')

    def test_actual_app_lifecycle_preserves_ingestion_and_notification_deduplication(self):
        # Exercise the real startup/shutdown hooks with dict configuration and
        # tracked SQLite handles; no old fixture stubs or real delivery services.
        with patch.object(notifications,'PHOTO_WAIT_SECONDS',0), \
                patch.object(notifications,'send_email') as email, \
                patch.object(notifications,'send_telegram') as telegram:
            with TestClient(self.main.app) as client:
                client.cookies.set('aiep_session','privacy-session-1')
                for channel,body in [('telegram',{'bot_token':'123:FIXTURE_ONLY','recipients':['-123']}),
                                     ('email',{'host':'smtp.invalid','sender':'a@example.invalid','recipients':['b@example.invalid']})]:
                    body.update(version=0,enabled=True)
                    response=client.put('/api/v1/notifications/settings/'+channel+'?tenant_id=1',json=body)
                    self.assertEqual(response.status_code,200,response.text)
                    self.assertEqual(client.post('/api/v1/notifications/test/'+channel+'?tenant_id=1').status_code,200)
                for event in ['start','snap','video','end']:
                    response=client.post('/api/v1/ingest/events/privacy-fixture-device-1',json={
                        'event':event,'uuid':'privacy-notification-dedup','sid':'1','vid':'1',
                        'types':['吸煙'],'time':int(time.time()*1000),'data':{'desc':'Synthetic local notification'}})
                    self.assertEqual(response.status_code,200,response.text)
                deadline=time.monotonic()+8
                while time.monotonic()<deadline:
                    jobs=client.get('/api/v1/notifications/logs?tenant_id=1').json()['logs']
                    if len(jobs)==4 and all(job['status']=='sent' for job in jobs):break
                    if len(jobs)==4:
                        # The normal 10-second coalescing delay is tested by the
                        # notification unit suite; advance only this fixture's due time.
                        with db.writing() as conn:
                            conn.execute("UPDATE notification_jobs SET available_at=0 WHERE status='pending' AND is_test=0")
                            conn.commit()
                    time.sleep(.05)
                self.assertEqual(len(jobs),4,jobs)
                self.assertTrue(all(job['status']=='sent' for job in jobs),jobs)
                self.assertEqual(email.call_count,2);self.assertEqual(telegram.call_count,2)
                response=client.get('/api/v1/events')
                self.assertEqual(response.status_code,200,response.text)
                events=[event for event in response.json()['events'] if event['source_uuid']=='privacy-notification-dedup']
                self.assertEqual(len(events),1)


if __name__=='__main__':
    import unittest
    unittest.main()
