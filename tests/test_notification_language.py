"""Recipient languages, translation waits and localized MIME; no real delivery."""
import io
import json
import time
import unittest
from email import policy
from email.parser import BytesParser
from unittest.mock import patch

from app import db, notifications as nt, event_translation as mt, face_privacy as face
from tests.test_face_privacy_api import FaceFixture
from tests.test_email_event_photo import PNG


class NotificationLanguageTest(FaceFixture):
    def setUp(self):
        super().setUp();nt.init();mt.init()
        self.conn.execute("UPDATE events SET description='有人吸煙。' WHERE id=103")
        self.conn.commit()

    def configure(self,ch='telegram',entries=None):
        entries=entries or [{'address':'-101','language':'zh-Hant'},{'address':'-102','language':'en'}]
        d={**nt.defaults(ch),'enabled':True,'recipients':[r['address'] for r in entries],'recipient_entries':entries}
        if ch=='telegram':d['bot_token']='123:LANGUAGE_FIXTURE_ONLY'
        else:d.update(host='smtp.invalid',sender='sender@example.invalid')
        return nt.save_settings(1,ch,d,nt.public_settings(1,ch)['version'])

    def enqueue(self):
        self.conn.execute('UPDATE events SET created_at=? WHERE id=103',(db.now_iso(),))
        nt.enqueue_event(self.conn,103);self.conn.commit();self.due()

    def due(self):self.conn.execute('UPDATE notification_jobs SET available_at=0');self.conn.commit()
    def jobs(self):return [dict(r) for r in self.conn.execute('SELECT * FROM notification_jobs ORDER BY id')]
    def cached(self):
        row=self.conn.execute('SELECT * FROM events WHERE id=103').fetchone()
        self.conn.execute("INSERT OR REPLACE INTO event_english_cache(tenant_id,event_id,source_hash,status,english_json,updated_at) VALUES(1,103,?,'ready',?,?)",
                          (mt._source(row)[1],json.dumps({'event_types':['Smoking'],'description':'A person is smoking.'}),db.now_iso()))
        self.conn.commit()

    def test_language_validation_legacy_omission_preserves_language(self):
        self.configure(entries=[{'address':'-101','language':'en'}])
        result=self.configure(entries=[{'address':'-101'}])
        self.assertEqual(result['recipient_entries'][0]['language'],'en')
        self.assertEqual(self.configure(entries=[{'address':'-101','language':'zh-Hant'}])['recipient_entries'][0]['language'],'zh-Hant')
        for value in (None,False,[],{},'fr','EN'):
            with self.subTest(value=value),self.assertRaises(ValueError):self.configure(entries=[{'address':'-101','language':value}])

    def test_job_captures_language_and_dedup_keeps_both_recipients(self):
        self.configure();self.enqueue();nt.enqueue_event(self.conn,103);self.conn.commit();nt.init()
        self.assertEqual([(j['recipient'],j['language']) for j in self.jobs()],[('-101','zh-Hant'),('-102','en')])

    def test_connection_tests_use_each_recipient_language_without_translation(self):
        self.configure();nt.enqueue_test(1,'telegram')
        with patch.object(mt,'request',side_effect=AssertionError('Test has no event')),patch.object(nt,'send_telegram') as send:
            nt.dispatch_one(self.cfg);nt.dispatch_one(self.cfg)
        self.assertIn('測試通知',send.call_args_list[0].args[2])
        self.assertIn('test notification',send.call_args_list[1].args[2])

    def test_same_event_delivers_two_languages_with_cached_english(self):
        self.configure();self.cached();self.enqueue()
        source=self.conn.execute('SELECT description FROM events WHERE id=103').fetchone()[0]
        with patch.object(nt,'send_telegram') as send:
            nt.dispatch_one(self.cfg);nt.dispatch_one(self.cfg)
        zh,en=[c.args[3] for c in send.call_args_list]
        self.assertIn('事件編號',zh);self.assertIn('有人吸煙',zh)
        self.assertIn('Event ID: 103',en);self.assertIn('A person is smoking.',en);self.assertIn('Smoking',en)
        self.assertNotIn('有人吸煙',en);self.assertNotIn('描述',en)
        self.assertEqual(self.conn.execute('SELECT description FROM events WHERE id=103').fetchone()[0],source)
        self.assertTrue(all(j['status']=='sent' and j['attempts']==1 for j in self.jobs()))

    def test_missing_translation_defers_outside_transaction_without_blocking_chinese(self):
        self.configure(entries=[{'address':'-101','language':'en'},{'address':'-102'}]);self.enqueue()
        def waiting(*args,**kwargs):
            self.assertFalse(self.conn.in_transaction)
            return {'status':'pending'}
        with patch.object(mt,'request',side_effect=waiting),patch.object(nt,'send_telegram') as send:
            nt.dispatch_one(self.cfg);nt.dispatch_one(self.cfg)
        self.assertEqual(send.call_count,1);self.assertEqual(send.call_args.args[1],'-102')
        self.assertEqual((self.jobs()[0]['status'],self.jobs()[0]['attempts']),('pending',0))
        self.cached();self.due()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertIn('A person is smoking.',send.call_args.args[3])

    def test_unavailable_and_failed_service_do_not_send_chinese_fallback(self):
        for status in ('unavailable','failed'):
            self.configure(entries=[{'address':'-101','language':'en'}]);self.enqueue()
            with patch.object(mt,'request',return_value={'status':status,'retry_after_seconds':90}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
            send.assert_not_called();self.assertEqual(self.jobs()[-1]['attempts'],0)
            self.conn.execute('DELETE FROM notification_jobs');self.conn.commit()

    def test_translation_wait_timeout_and_manual_retry_budget(self):
        self.configure(entries=[{'address':'-101','language':'en'}]);self.enqueue()
        self.conn.execute('UPDATE notification_jobs SET translation_wait_started_at=?',(time.time()-nt.TRANSLATION_WAIT_SECONDS-1,));self.conn.commit()
        with patch.object(mt,'request',return_value={'status':'pending'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();job=self.jobs()[0];self.assertEqual(job['status'],'failed');self.assertEqual(job['attempts'],0)
        nt.retry_job(1,job['id']);retried=self.jobs()[0]
        self.assertGreater(retried['translation_wait_started_at'],time.time()-3);self.assertEqual(retried['created_at'],job['created_at']);self.assertEqual(retried['language'],'en')

    def test_saved_minimax_english_reused_without_new_cloud_analysis(self):
        self.configure(entries=[{'address':'-101','language':'en'}]);self.enqueue()
        with patch.object(nt.minimax,'brief',return_value={'status':'ready','en':'A person holds a cigarette.'}),patch.object(mt,'request',side_effect=AssertionError('Already ready')),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertIn('A person holds a cigarette.',send.call_args.args[3])

    def test_english_still_waits_for_required_masked_image(self):
        self.policy();self.cached();self.configure(entries=[{'address':'-101','language':'en'}]);self.enqueue()
        with patch.object(face,'request',return_value={'status':'processing'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['attempts'],0)
        masked=self.cache(203,b'\xff\xd8\xffMASKED-LANGUAGE\xff\xd9');self.due()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertEqual(send.call_args.kwargs['photo'][0],masked.read_bytes());self.assertFalse(send.call_args.kwargs['allow_text_fallback'])

    def test_english_email_has_localized_subject_body_link_and_cid_image(self):
        self.configure('email',[{'address':'en@example.invalid','language':'en'}]);self.cached();self.enqueue()
        with patch.object(nt,'load_photo',return_value=( (PNG,'image/png'),None)),patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg)
        msg=BytesParser(policy=policy.default).parsebytes(smtp.return_value.__enter__.return_value.send_message.call_args.args[0].as_bytes())
        self.assertIn('VisionCore alert: Smoking',msg['Subject'])
        self.assertIn('Description: A person is smoking.',msg.get_body(preferencelist=('plain',)).get_content())
        markup=msg.get_body(preferencelist=('html',)).get_content();self.assertIn('View event (sign-in required)',markup)
        self.assertNotIn('查看事件',markup);self.assertIn('src="cid:',markup)
        self.assertEqual([p.get_payload(decode=True) for p in msg.walk() if p.get_content_maintype()=='image'],[PNG])

    def test_long_english_caption_keeps_final_platform_link_and_fallback_note_is_english(self):
        text='x'*2500+'\n查看事件（需要登入）：https://fake.invalid\nView event (sign-in required): https://platform.invalid/?event=103#events'
        caption=nt.photo_caption(text)
        self.assertLessEqual(len(caption.encode('utf-16-le'))//2,1000)
        self.assertIn('https://platform.invalid/?event=103#events',caption)

    def test_language_settings_and_logs_keep_admin_and_tenant_guards(self):
        body={**nt.defaults('telegram'),'version':0,'bot_token':'123:LANGUAGE_FIXTURE_ONLY','recipient_entries':[{'address':'-101','language':'en'}]}
        for user,tid,code in [(2,1,403),(4,2,404)]:
            self.assertEqual(self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id='+str(tid),user=user,json=body).status_code,code)
        result=self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=1',user=4,json=body)
        self.assertEqual(result.status_code,200,result.text);self.assertEqual(result.json()['recipient_entries'][0]['language'],'en')
        self.assertNotIn('LANGUAGE_FIXTURE_ONLY',result.text)
        nt.enqueue_test(1,'telegram')
        logs=self.req('GET','/api/v1/notifications/logs?tenant_id=1',user=4).json()['logs']
        self.assertEqual(logs[0]['language'],'en')

    def test_legacy_schema_upgrade_preserves_sent_records_and_defaults_to_chinese(self):
        self.configure();nt.enqueue_test(1,'telegram')
        self.conn.execute("UPDATE notification_jobs SET status='sent',attempts=2,sent_at='2026-11-01T01:02:03Z'")
        self.conn.execute('ALTER TABLE notification_jobs DROP COLUMN language')
        self.conn.execute('ALTER TABLE notification_jobs DROP COLUMN translation_wait_started_at');self.conn.commit()
        nt.init();nt.init()
        for job in self.jobs():
            self.assertEqual((job['status'],job['attempts'],job['sent_at'],job['language']),('sent',2,'2026-11-01T01:02:03Z','zh-Hant'))

    def test_setting_language_change_cancels_pending_without_replaying_sent_history(self):
        self.configure(entries=[{'address':'-101'}]);self.enqueue()
        self.conn.execute("UPDATE notification_jobs SET status='sent',sent_at='2026-11-01T01:02:03Z'");self.conn.commit()
        self.configure(entries=[{'address':'-101','language':'en'}]);nt.enqueue_event(self.conn,103);self.conn.commit()
        self.assertEqual(len(self.jobs()),1);self.assertEqual(self.jobs()[0]['language'],'zh-Hant');self.assertEqual(self.jobs()[0]['status'],'sent')

    def test_scope_removed_before_dispatch_cannot_enqueue_translation(self):
        self.configure(entries=[{'address':'-101','language':'en'}]);self.enqueue()
        self.conn.execute("UPDATE events SET review_status='false_alarm' WHERE id=103");self.conn.commit()
        with patch.object(mt,'request',side_effect=AssertionError('No authorization')),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['status'],'cancelled')

    def test_incomplete_english_is_never_delivered(self):
        self.configure(entries=[{'address':'-101','language':'en'}]);self.enqueue()
        with patch.object(mt,'request',return_value={'status':'ready','event_types':['Smoking'],'description':'A person 吸煙'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['status'],'failed');self.assertEqual(self.jobs()[0]['attempts'],0)

    def test_missing_image_note_is_english_and_caption_uses_literal_text(self):
        self.configure(entries=[{'address':'-101','language':'en'}]);self.cached();self.enqueue()
        with patch.object(nt,'load_photo',return_value=(None,'事件圖片無法讀取，改發文字通知')),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertIn('Event image could not be read',send.call_args.args[3]);self.assertNotIn('改發',send.call_args.args[3])


if __name__=='__main__':unittest.main()
