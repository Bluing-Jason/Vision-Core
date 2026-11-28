"""Offline protected-photo delivery: no text fallback, no real Telegram calls."""
import io
import json
import time
import unittest
import urllib.error
from unittest.mock import patch

from app import db,notifications as nt,face_privacy as face
from tests.test_face_privacy_api import FaceFixture


class NotificationMaskWaitTest(FaceFixture):
    def setUp(self):
        super().setUp();nt.init();self.policy()

    def notify(self,channel='telegram',eid=103):
        settings=nt.defaults(channel)
        settings.update(enabled=True,recipients=['-123'] if channel=='telegram' else ['qa@example.invalid'])
        if channel=='telegram':settings['bot_token']='123:FIXTURE_ONLY'
        else:settings.update(host='smtp.invalid',sender='qa@example.invalid')
        nt.save_settings(1,channel,settings,nt.public_settings(1,channel)['version'])
        self.conn.execute('UPDATE events SET created_at=? WHERE id=?',(db.now_iso(),eid))
        nt.enqueue_event(self.conn,eid);self.conn.commit();self.due()
        return self.conn.execute('SELECT * FROM notification_jobs WHERE channel=? ORDER BY id DESC LIMIT 1',(channel,)).fetchone()['id']

    def due(self):
        self.conn.execute('UPDATE notification_jobs SET available_at=0');self.conn.commit()

    def job(self,jid):
        return dict(self.conn.execute('SELECT * FROM notification_jobs WHERE id=?',(jid,)).fetchone())

    def test_pending_does_not_send_or_consume_attempt_and_runs_without_write_transaction(self):
        jid=self.notify()
        def preparing(*args,**kwargs):
            self.assertFalse(self.conn.in_transaction)
            self.assertTrue(kwargs['retry_failed'])
            return {'status':'processing'}
        with patch.object(face,'request',side_effect=preparing),patch.object(face,'wait_path',side_effect=AssertionError('blocking')),patch.object(nt,'send_telegram') as send:
            for _ in range(3):self.due();self.assertTrue(nt.dispatch_one(self.cfg))
        send.assert_not_called();job=self.job(jid)
        self.assertEqual(job['status'],'pending');self.assertEqual(job['attempts'],0)
        self.assertIsNone(job['sent_at']);self.assertIn('等候',job['last_error'])
        self.assertGreater(job['available_at'],time.time())

    def test_ready_sends_only_masked_bytes_once_after_waiting(self):
        jid=self.notify()
        original=(self.root/'media_dir/t1/source-203.jpg').read_bytes()
        with patch.object(face,'request',return_value={'status':'processing'}),patch.object(nt,'send_telegram') as send:
            nt.dispatch_one(self.cfg);send.assert_not_called()
        protected=self.cache(203,b'\xff\xd8\xffMASKED-PHOTO\xff\xd9');self.due()
        with patch.object(nt,'send_telegram') as send:
            self.assertTrue(nt.dispatch_one(self.cfg))
            self.assertEqual(send.call_args.kwargs['photo'],(protected.read_bytes(),'image/jpeg'))
            self.assertFalse(send.call_args.kwargs['allow_text_fallback'])
            nt.enqueue_event(self.conn,103);self.conn.commit();self.due()
            self.assertFalse(nt.dispatch_one(self.cfg));send.assert_called_once()
        self.assertEqual((self.root/'media_dir/t1/source-203.jpg').read_bytes(),original)
        self.assertEqual(self.job(jid)['status'],'sent');self.assertEqual(self.job(jid)['attempts'],1)

    def test_masked_event_without_snapshot_waits_beyond_legacy_60_second_fallback(self):
        jid=self.notify();self.conn.execute("UPDATE event_media SET upload_status='expected' WHERE id=203")
        self.conn.execute("UPDATE notification_jobs SET created_at='2026-10-27T00:00:00Z',photo_wait_started_at=? WHERE id=?",(time.time()-120,jid));self.conn.commit()
        with patch.object(nt,'PHOTO_WAIT_SECONDS',0),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.job(jid)['attempts'],0)
        self.assertEqual(self.job(jid)['status'],'pending')

    def test_runtime_unavailable_defers_then_recovers_without_resending_history(self):
        jid=self.notify()
        with patch.object(face,'request',return_value={'status':'unavailable','reason':'face_runtime_missing'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertGreater(self.job(jid)['available_at'],time.time()+20)
        self.cache(203,b'\xff\xd8\xffMASKED\xff\xd9');self.due();nt.init()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_called_once();self.assertEqual(self.job(jid)['status'],'sent')
        nt.init();self.due()
        with patch.object(nt,'send_telegram') as send:self.assertFalse(nt.dispatch_one(self.cfg))
        send.assert_not_called()

    def test_failed_face_work_obeys_cooldown_without_delivery_attempt(self):
        jid=self.notify()
        with patch.object(face,'request',return_value={'status':'failed','retry_after_seconds':120}) as request,patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertTrue(request.call_args.kwargs['retry_failed'])
        self.assertGreater(self.job(jid)['available_at'],time.time()+110)
        self.assertEqual(self.job(jid)['attempts'],0)

    def test_waiting_mask_does_not_block_another_channel(self):
        telegram=self.notify();email=self.notify('email',eid=101)
        self.conn.execute('UPDATE event_face_policy SET image_enabled=0 WHERE event_id=101');self.conn.commit()
        with patch.object(nt,'PHOTO_WAIT_SECONDS',0),patch.object(face,'request',return_value={'status':'processing'}),patch.object(nt,'send_telegram') as send,patch.object(nt,'send_email') as mail:
            nt.dispatch_one(self.cfg);nt.dispatch_one(self.cfg)
        send.assert_not_called();mail.assert_called_once()
        self.assertEqual(self.job(telegram)['status'],'pending');self.assertEqual(self.job(email)['status'],'sent')

    def test_invalid_masked_file_is_failed_without_text_or_original(self):
        jid=self.notify();self.cache(203,b'INVALID-MASKED-FILE')
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.job(jid)['status'],'failed')
        self.assertEqual(self.job(jid)['attempts'],0)

    def test_telegram_rejecting_masked_image_never_switches_to_send_message(self):
        jid=self.notify();self.cache(203,b'\xff\xd8\xffMASKED\xff\xd9')
        with patch.object(nt.urllib.request,'build_opener') as opener:
            opener.return_value.open.side_effect=urllib.error.HTTPError('hidden',400,'Bad',{},io.BytesIO(b'{"description":"PHOTO_INVALID_DIMENSIONS"}'))
            nt.dispatch_one(self.cfg)
            opener.return_value.open.assert_called_once()
            self.assertTrue(opener.return_value.open.call_args.args[0].full_url.endswith('/sendPhoto'))
        self.assertEqual(self.job(jid)['status'],'failed');self.assertEqual(self.job(jid)['attempts'],1)

    def test_network_retry_still_waits_for_protected_image_and_does_not_consume_extra_attempt(self):
        jid=self.notify();self.cache(203,b'\xff\xd8\xffMASKED\xff\xd9')
        with patch.object(nt,'send_telegram',side_effect=nt.DeliveryError('fixture timeout')):nt.dispatch_one(self.cfg)
        self.assertEqual(self.job(jid)['status'],'retry');self.assertEqual(self.job(jid)['attempts'],1)
        self.due()
        with patch.object(face,'request',return_value={'status':'pending'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.job(jid)['attempts'],1)
        self.due()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertEqual(self.job(jid)['status'],'sent');self.assertEqual(self.job(jid)['attempts'],2)
        self.assertFalse(send.call_args.kwargs['allow_text_fallback'])

    def test_24_hour_wait_expires_without_sending_and_manual_retry_gets_a_new_wait_budget(self):
        jid=self.notify();self.conn.execute('UPDATE notification_jobs SET photo_wait_started_at=? WHERE id=?',(time.time()-86410,jid));self.conn.commit()
        with patch.object(face,'request',return_value={'status':'processing'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.job(jid)['status'],'failed')
        created=self.job(jid)['created_at'];nt.retry_job(1,jid)
        with patch.object(face,'request',return_value={'status':'processing'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.job(jid)['status'],'retry')
        self.assertEqual(self.job(jid)['created_at'],created);self.assertEqual(self.job(jid)['attempts'],0)

    def test_settings_change_and_false_alarm_cancel_waiting_jobs(self):
        jid=self.notify()
        with patch.object(face,'request',return_value={'status':'processing'}):nt.dispatch_one(self.cfg)
        settings=json.loads(nt.settings_row(1,'telegram')['settings']);settings['enabled']=False
        nt.save_settings(1,'telegram',settings,nt.public_settings(1,'telegram')['version'])
        self.assertEqual(self.job(jid)['status'],'cancelled')
        jid=self.notify();self.conn.execute("UPDATE events SET review_status='false_alarm' WHERE id=103");self.conn.commit()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.job(jid)['status'],'cancelled')

    def test_schema_upgrade_keeps_existing_sent_record_and_is_idempotent(self):
        jid=self.notify();self.conn.execute("UPDATE notification_jobs SET status='sent',sent_at=? WHERE id=?",(db.now_iso(),jid));self.conn.commit()
        before=self.job(jid);self.conn.execute('ALTER TABLE notification_jobs DROP COLUMN photo_wait_started_at');self.conn.commit()
        nt.init();nt.init();after=self.job(jid)
        self.assertEqual(after['status'],'sent');self.assertEqual(after['sent_at'],before['sent_at'])
        with patch.object(nt,'send_telegram') as send:self.assertFalse(nt.dispatch_one(self.cfg))
        send.assert_not_called()

    def test_waiting_logs_and_manual_retry_remain_tenant_scoped(self):
        jid=self.notify()
        with patch.object(face,'request',return_value={'status':'processing'}):nt.dispatch_one(self.cfg)
        logs=self.req('GET','/api/v1/notifications/logs?tenant_id=1',user=4)
        self.assertEqual(logs.status_code,200)
        self.assertEqual(logs.json()['logs'][0]['attempts'],0)
        self.assertIn('等候',logs.json()['logs'][0]['last_error'])
        self.assertNotIn('FIXTURE_ONLY',logs.text)
        self.assertEqual(self.req('GET','/api/v1/notifications/logs?tenant_id=2',user=4).status_code,404)
        self.conn.execute("UPDATE notification_jobs SET status='failed' WHERE id=?",(jid,));self.conn.commit()
        self.assertEqual(self.req('POST',f'/api/v1/notifications/logs/{jid}/retry?tenant_id=2',user=4).status_code,404)
        self.assertEqual(self.req('POST',f'/api/v1/notifications/logs/{jid}/retry?tenant_id=1',user=2).status_code,403)
        self.assertEqual(self.req('POST',f'/api/v1/notifications/logs/{jid}/retry?tenant_id=1',user=4).status_code,200)
        self.assertEqual(self.job(jid)['status'],'retry')


if __name__=='__main__':unittest.main()
