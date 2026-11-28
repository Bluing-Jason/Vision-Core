"""Offline regression tests: no real Email or Telegram messages are sent.
Run from project root: python3 -m unittest discover -s tests -v
"""
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch, MagicMock

from app import db, notifications as nt, processor
from app.config import DEFAULTS
import copy


class NotificationsTest(unittest.TestCase):
    def setUp(self):
        wait_patch = patch.object(nt, 'PHOTO_WAIT_SECONDS', 0)
        wait_patch.start()
        self.addCleanup(wait_patch.stop)
        self.tmp = tempfile.TemporaryDirectory()
        db._local = threading.local()
        db.init(str(Path(self.tmp.name) / "test.db"))
        nt.init()
        self.conn = db.get()
        self.conn.execute("INSERT INTO tenants(id,code,name,created_at) VALUES(2,'second','第二客戶',?)", (db.now_iso(),))
        self.conn.execute("INSERT INTO ai_servers(id,tenant_id,name,device_key,created_at) VALUES(1,1,'VLM','test-key',?)", (db.now_iso(),))
        self.conn.commit()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["server"]["base_url"] = "https://visioncore.example"
        for k in self.cfg["storage"]:
            self.cfg["storage"][k] = str(Path(self.tmp.name) / k)
            if k != 'db_path':
                Path(self.cfg["storage"][k]).mkdir()
        self.cfg["ingest"]["raw_log_enabled"] = False

    def tearDown(self):
        self.conn.close()
        db._local = threading.local()
        self.tmp.cleanup()

    def settings(self, channel='telegram', **kw):
        d = nt.defaults(channel)
        d.update(enabled=True, recipients=['-100123'])
        if channel == 'telegram':
            d['bot_token'] = '123:SECRET_TOKEN'
        else:
            d.update(host='smtp.example.com', sender='sender@example.com',
                     recipients=['one@example.com', 'two@example.com'], password='PRIVATE')
        d.update(kw)
        return nt.save_settings(1, channel, d, nt.public_settings(1, channel)['version'])

    def event(self, uuid='evt-1', event='start', types=None, tenant_id=1):
        p = processor.Processor(self.cfg)
        p.process_event({'tenant_id': tenant_id, 'ai_server_id': 1,
                         'body': json.dumps({'event': event, 'uuid': uuid, 'sid': '1', 'vid': '1',
                                             'vname': '大堂', 'time': int(time.time()*1000),
                                             'types': ['吸煙'] if types is None else types,
                                             'data': {'desc': '有人吸煙'}})})
        return self.conn.execute('SELECT id FROM events WHERE source_uuid=? AND tenant_id=?',
                                 (uuid, tenant_id)).fetchone()[0]

    def jobs(self):
        return self.conn.execute('SELECT * FROM notification_jobs ORDER BY id').fetchall()

    def due(self):
        self.conn.execute('UPDATE notification_jobs SET available_at=0')
        self.conn.commit()

    def test_upgrade_idempotent_and_default_disabled(self):
        self.event()
        nt.init()
        self.assertEqual(len(self.jobs()), 0)
        self.assertFalse(nt.public_settings(1, 'email')['enabled'])
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM events').fetchone()[0], 1)

    def test_processor_dedup_and_per_recipient(self):
        self.settings('email')
        self.event()
        self.event(event='snap')
        self.event(event='video')
        self.event(event='end')
        self.assertEqual(len(self.jobs()), 2)
        self.assertTrue(all(x['available_at'] > time.time() for x in self.jobs()))

    def test_enqueued_in_event_transaction(self):
        self.settings()
        original_commit = nt.enqueue_event
        observed = []
        def hook(conn, eid):
            observed.append(conn.in_transaction)
            original_commit(conn, eid)
        with patch.object(nt, 'enqueue_event', side_effect=hook):
            self.event()
        self.assertEqual(observed, [True])

    def test_no_historical_replay(self):
        self.event()
        self.conn.execute("UPDATE events SET created_at='2020-01-01T00:00:00.000Z'")
        self.conn.commit()
        self.settings()
        self.event(event='snap')
        self.assertEqual(len(self.jobs()), 0)

    def test_event_filter_and_late_type(self):
        self.settings(event_types=['跌倒'])
        self.event(types=[])
        self.assertEqual(len(self.jobs()), 0)
        self.event(event='snap', types=['跌倒'])
        self.assertEqual(len(self.jobs()), 1)

    def test_tenant_isolation(self):
        self.settings()
        self.event(tenant_id=2)
        self.assertEqual(len(self.jobs()), 0)
        self.assertFalse(nt.public_settings(2, 'telegram')['bot_token_configured'])

    def test_sync_opt_in_and_age(self):
        self.settings()
        eid = self.event()
        self.conn.execute('DELETE FROM notification_jobs')
        self.conn.execute("UPDATE events SET origin_site_key='edge-1' WHERE id=?", (eid,))
        nt.enqueue_event(self.conn, eid)
        self.assertEqual(len(self.jobs()), 0)
        self.conn.commit()
        self.settings(include_synced=True)
        self.conn.execute("UPDATE events SET created_at=? WHERE id=?", (db.now_iso(), eid))
        nt.enqueue_event(self.conn, eid)
        self.conn.commit()
        self.assertEqual(len(self.jobs()), 1)

    def test_secrets_preserved_redacted_cleared_and_version_guard(self):
        pub = self.settings()
        self.assertNotIn('SECRET', json.dumps(pub))
        self.assertNotIn('bot_token', pub)
        self.settings(bot_token='')
        self.assertIn('SECRET_TOKEN', nt.settings_row(1,'telegram')['settings'])
        with self.assertRaises(RuntimeError):
            nt.save_settings(1, 'telegram', {}, 0)
        self.settings(enabled=False, clear_secret=True)
        self.assertFalse(nt.public_settings(1,'telegram')['bot_token_configured'])

    def test_invalid_settings(self):
        for kw in ({'enabled':'true'}, {'recipients':'abc'}, {'recipients':['bad target']},
                   {'bot_token':'https://evil.example'}, {'event_types':[{}]}):
            with self.subTest(kw=kw):
                with self.assertRaises(ValueError):
                    self.settings(**kw)
        with self.assertRaises(ValueError):
            self.settings('email',sender='a@example.com\r\nBcc: victim@example.com')
        with self.assertRaises(ValueError):
            self.settings('email',security='none')

    def test_save_cancels_old_pending(self):
        self.settings()
        self.event()
        self.settings(enabled=False)
        self.assertEqual(self.jobs()[0]['status'],'cancelled')
        self.due()
        with patch.object(nt, 'send_telegram') as sender:
            self.assertFalse(nt.dispatch_one(self.cfg))
            sender.assert_not_called()

    def test_retry_then_success_no_repeat_successful_recipient(self):
        self.settings('email')
        self.event()
        self.due()
        with patch.object(nt, 'send_email', side_effect=[None,nt.DeliveryError('暫時失敗'),None]) as sender:
            nt.dispatch_one(self.cfg)
            nt.dispatch_one(self.cfg)
            self.assertEqual([j['status'] for j in self.jobs()],['sent','retry'])
            self.due()
            nt.dispatch_one(self.cfg)
            self.assertEqual([j['status'] for j in self.jobs()],['sent','sent'])
            self.assertFalse(nt.dispatch_one(self.cfg))
            self.assertEqual(sender.call_count,3)

    def test_retry_limit(self):
        self.settings()
        self.event()
        with patch.object(nt,'send_telegram',side_effect=nt.DeliveryError('網絡中斷')) as sender:
            for _ in range(7):
                self.due()
                nt.dispatch_one(self.cfg)
            self.assertEqual(sender.call_count,5)
            self.assertEqual(self.jobs()[0]['status'],'failed')
            self.assertEqual(self.jobs()[0]['attempts'],5)

    def test_permanent_error_no_automatic_retry(self):
        self.settings()
        self.event()
        self.due()
        with patch.object(nt,'send_telegram',side_effect=nt.DeliveryError('認證失敗',False)):
            nt.dispatch_one(self.cfg)
        self.assertEqual(self.jobs()[0]['status'],'failed')
        with self.assertRaises(ValueError):
            nt.retry_job(2,self.jobs()[0]['id'])
        nt.retry_job(1,self.jobs()[0]['id'])
        self.assertEqual(self.jobs()[0]['status'],'retry')

    def test_restart_recovers_inflight(self):
        self.settings()
        self.event()
        self.conn.execute("UPDATE notification_jobs SET status='sending',attempts=1")
        self.conn.commit()
        nt.init()
        self.assertEqual(self.jobs()[0]['status'],'retry')
        with patch.object(nt,'send_telegram') as sender:
            nt.dispatch_one(self.cfg)
            sender.assert_called_once()

    def test_deleted_event_cancelled(self):
        self.settings()
        eid=self.event()
        self.conn.execute('DELETE FROM events WHERE id=?',(eid,))
        self.conn.commit()
        self.due()
        with patch.object(nt,'send_telegram') as sender:
            nt.dispatch_one(self.cfg)
            sender.assert_not_called()
        self.assertEqual(self.jobs()[0]['status'],'cancelled')

    def test_false_alarm_cancelled(self):
        self.settings()
        self.event()
        self.conn.execute("UPDATE events SET review_status='false_alarm'")
        self.conn.commit()
        self.due()
        with patch.object(nt,'send_telegram') as sender:
            nt.dispatch_one(self.cfg)
            sender.assert_not_called()

    def test_test_works_disabled_and_rate_limited(self):
        self.settings(enabled=False)
        nt.enqueue_test(1,'telegram')
        with self.assertRaises(ValueError):
            nt.enqueue_test(1,'telegram')
        with patch.object(nt,'send_telegram') as sender:
            nt.dispatch_one(self.cfg)
            sender.assert_called_once()
        self.assertEqual(self.jobs()[0]['status'],'sent')

    def test_message_and_authenticated_link(self):
        self.settings()
        eid=self.event()
        title,text=nt.message(dict(self.jobs()[0]),self.cfg)
        self.assertIn('有人吸煙',text)
        self.assertIn('Asia/Hong_Kong',text)
        self.assertIn(f'https://visioncore.example/?event={eid}#events',text)
        self.assertNotIn('SECRET',text)

    def test_email_tls_and_target(self):
        self.settings('email',username='user')
        d=json.loads(nt.settings_row(1,'email')['settings'])
        with patch.object(nt.smtplib,'SMTP') as smtp:
            nt.send_email(d,'one@example.com','警報','測試',123)
            session=smtp.return_value.__enter__.return_value
            session.starttls.assert_called_once()
            session.login.assert_called_once_with('user','PRIVATE')
            msg=session.send_message.call_args.args[0]
            self.assertEqual(msg['To'],'one@example.com')
            self.assertIn('測試',msg.get_content())

    def test_telegram_payload_and_rate_limit(self):
        self.settings()
        d=json.loads(nt.settings_row(1,'telegram')['settings'])
        with patch.object(nt.urllib.request,'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"ok":true}'
            nt.send_telegram(d,'-100123','title','測試',1)
            request=opener.return_value.open.call_args.args[0]
            payload=json.loads(request.data)
            self.assertEqual(payload['chat_id'],'-100123')
            self.assertEqual(payload['text'],'測試')
            opener.return_value.open.side_effect=urllib.error.HTTPError('SECRET_TOKEN',429,'rate limit',{},io.BytesIO(b'{"parameters":{"retry_after":120}}'))
            with self.assertRaises(nt.DeliveryError) as err:
                nt.send_telegram(d,'-100123','title','測試',1)
            self.assertEqual(err.exception.retry_after,120)
            self.assertNotIn('SECRET_TOKEN',str(err.exception))


if __name__ == '__main__':
    unittest.main()
