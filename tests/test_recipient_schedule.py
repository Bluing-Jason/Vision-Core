"""Recipient overrides and identifying notes; no real notification delivery."""
import copy
import unittest
from unittest.mock import patch

from app import db,notifications as nt,notification_schedule as ns
from tests.test_face_privacy_api import FaceFixture
from tests.test_notification_schedule import at,slot


def hours(start='09:00',end='18:00',enabled=True):
    return {'enabled':enabled,'timezone':'Asia/Hong_Kong','slots':[slot(list(range(7)),start,end)]}


class RecipientScheduleTest(FaceFixture):
    def setUp(self):
        super().setUp();nt.init()
        p=patch.object(ns,'now',return_value=at('2026-11-09','08:00'));self.clock=p.start();self.addCleanup(p.stop)
        for name in ('send_telegram','send_email'):
            p=patch.object(nt,name);p.start();self.addCleanup(p.stop)

    def settings(self,ch,entries):
        d={**nt.defaults(ch),'enabled':True,'recipients':[r['address'] for r in entries],'recipient_entries':entries}
        if ch=='telegram':d['bot_token']='123:RECIPIENT_FIXTURE'
        else:d.update(host='smtp.invalid',sender='sender@example.invalid')
        r=nt.save_settings(1,ch,d,nt.public_settings(1,ch)['version'])
        self.conn.execute('UPDATE notification_settings SET enabled_at=?,updated_at=? WHERE tenant_id=1 AND channel=?',
                          (ns.now().isoformat(),ns.now().isoformat(),ch));self.conn.commit()
        return r

    def set_time(self,value,day='2026-11-09'):self.clock.return_value=at(day,value)
    def enqueue(self,eid=103):
        self.conn.execute('UPDATE events SET created_at=? WHERE id=?',(ns.now().isoformat(),eid))
        nt.enqueue_event(self.conn,eid);self.conn.commit();self.due()
    def due(self):self.conn.execute('UPDATE notification_jobs SET available_at=0');self.conn.commit()
    def jobs(self):return [dict(r) for r in self.conn.execute('SELECT * FROM notification_jobs ORDER BY id')]

    def test_independent_recipients_and_channels_receive_different_hours(self):
        self.settings('telegram',[{'address':'-111','schedule':hours()},{'address':'-222','schedule':hours('20:00','08:00')}])
        self.settings('email',[{'address':'day@example.invalid','schedule':hours()},{'address':'night@example.invalid','schedule':hours('20:00','08:00')}])
        self.set_time('10:00');self.enqueue()
        self.assertEqual({(j['channel'],j['recipient']) for j in self.jobs()},{('telegram','-111'),('email','day@example.invalid')})
        self.set_time('21:00');nt.enqueue_event(self.conn,103);self.conn.commit();self.assertEqual(len(self.jobs()),2)
        self.enqueue(101)
        self.assertEqual({j['recipient'] for j in self.jobs() if j['event_id']==101},{'-222','night@example.invalid'})

    def test_custom_hours_replace_customer_default_while_inherited_recipient_uses_it(self):
        nt.save_schedule(1,{'version':0,**hours()})
        self.settings('telegram',[{'address':'-111'},{'address':'-222','schedule':hours('20:00','08:00')}])
        self.set_time('21:00');self.enqueue()
        self.assertEqual([j['recipient'] for j in self.jobs()],['-222'])
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_called_once()

    def test_custom_schedule_language_and_camera_scope_are_all_required(self):
        for cid,vid in [(11,'01'),(12,'02')]:
            self.conn.execute('INSERT INTO cameras(id,tenant_id,ai_server_id,source_vid,display_name,created_at) VALUES(?,1,1,?,?,?)',(cid,vid,'CAM'+vid,db.now_iso()))
        self.conn.execute("UPDATE events SET camera_id=11,source_vid='01' WHERE id=103");self.conn.commit()
        keys={r['id']:r['key'] for r in nt.camera_options(1)}
        self.settings('telegram',[{'address':'-111','schedule':hours(),'camera_keys':[keys[12]]},
                                  {'address':'-222','schedule':hours(),'camera_keys':[keys[11]],'language':'en','note':'English CAM1 contact'}])
        self.set_time('10:00');self.enqueue()
        self.assertEqual([j['recipient'] for j in self.jobs()],['-222'])
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertIn('Event ID: 103',send.call_args.args[3]);self.assertEqual(self.jobs()[0]['recipient_note'],'English CAM1 contact')

    def test_independent_all_hours_can_override_closed_customer_schedule(self):
        nt.save_schedule(1,{'version':0,**hours()})
        self.settings('telegram',[{'address':'-111','schedule':hours(enabled=False)}])
        self.set_time('21:00');self.enqueue();self.assertEqual(len(self.jobs()),1)
        self.assertIsNone(self.jobs()[0]['schedule_deadline'])

    def test_custom_window_end_prevents_later_delivery_and_retry(self):
        self.settings('telegram',[{'address':'-111','schedule':hours()}]);self.set_time('17:59');self.enqueue()
        self.set_time('10:00','2026-11-10');nt.init()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['status'],'cancelled')

    def test_connection_tests_only_target_currently_eligible_recipients(self):
        self.settings('telegram',[{'address':'-111','schedule':hours()},{'address':'-222','schedule':hours('20:00','08:00')}])
        self.set_time('10:00');nt.enqueue_test(1,'telegram')
        self.assertEqual([j['recipient'] for j in self.jobs()],['-111'])
        self.conn.execute('DELETE FROM notification_jobs');self.conn.commit()
        self.settings('telegram',[{'address':'-111','schedule':hours()}]);self.set_time('21:00')
        with self.assertRaisesRegex(ValueError,'所有收件人'):nt.enqueue_test(1,'telegram')

    def test_old_client_preserves_notes_and_schedule_and_explicit_values_clear(self):
        self.settings('email',[{'address':'a@example.invalid','note':'張先生','schedule':hours()}])
        r=self.settings('email',[{'address':'A@example.invalid'}])['recipient_entries'][0]
        self.assertEqual(r['note'],'張先生');self.assertTrue(r['schedule']['enabled'])
        r=self.settings('email',[{'address':'a@example.invalid','note':'','schedule':None}])['recipient_entries'][0]
        self.assertNotIn('note',r);self.assertNotIn('schedule',r)

    def test_note_validation_and_malformed_schedule_do_not_modify_saved_settings(self):
        self.settings('telegram',[{'address':'-111','note':'Team A','schedule':hours()}])
        before=nt.public_settings(1,'telegram')
        for extra in [{'note':None},{'note':'x'*121},{'note':'two\nlines'},{'schedule':True},{'schedule':{}},{'schedule':{**hours(),'version':5}},{'schedule':{**hours(),'slots':[]}}]:
            with self.subTest(extra=extra),self.assertRaises(ValueError):self.settings('telegram',[{'address':'-111',**extra}])
            self.assertEqual(nt.public_settings(1,'telegram'),before)

    def test_note_is_captured_in_job_and_logs_but_never_sent(self):
        self.settings('telegram',[{'address':'-111','note':'Internal customer label','schedule':hours()}])
        self.set_time('10:00');self.enqueue()
        self.assertEqual(self.jobs()[0]['recipient_note'],'Internal customer label')
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertNotIn('Internal customer label',send.call_args.args[2]);self.assertNotIn('Internal customer label',send.call_args.args[3])
        self.settings('telegram',[{'address':'-111','note':'New label','schedule':hours()}])
        self.assertEqual(self.jobs()[0]['recipient_note'],'Internal customer label')
        r=self.req('GET','/api/v1/notifications/logs?tenant_id=1',user=4)
        self.assertEqual(r.json()['logs'][0]['recipient_note'],'Internal customer label')

    def test_customer_edit_does_not_reopen_suppressed_custom_event(self):
        self.settings('telegram',[{'address':'-111','schedule':hours()}]);self.set_time('21:00');self.enqueue()
        self.set_time('10:00','2026-11-10');nt.save_schedule(1,{'version':0,**hours(enabled=False)})
        nt.enqueue_event(self.conn,103);self.conn.commit();self.assertEqual(self.jobs(),[])

    def test_changed_custom_hours_block_old_failed_jobs_even_when_now_open(self):
        self.settings('telegram',[{'address':'-111','schedule':hours()}]);self.set_time('10:00');self.enqueue()
        self.conn.execute("UPDATE notification_jobs SET status='failed'");self.conn.commit()
        self.settings('telegram',[{'address':'-111','schedule':hours('09:00','19:00')}])
        with self.assertRaisesRegex(ValueError,'收件人通知時段'):nt.retry_job(1,self.jobs()[0]['id'])

    def test_note_only_change_still_allows_failed_job_retry_with_original_note(self):
        self.settings('telegram',[{'address':'-111','note':'A','schedule':hours()}]);self.set_time('10:00');self.enqueue()
        self.conn.execute("UPDATE notification_jobs SET status='failed'");self.conn.commit()
        self.settings('telegram',[{'address':'-111','note':'B','schedule':hours()}])
        nt.retry_job(1,self.jobs()[0]['id'])
        self.assertEqual((self.jobs()[0]['status'],self.jobs()[0]['recipient_note']),('retry','A'))

    def test_tenant_scope_and_secret_redaction_for_recipient_settings(self):
        body={**nt.defaults('telegram'),'version':0,'enabled':True,'bot_token':'123:RECIPIENT_FIXTURE','recipient_entries':[{'address':'-111','note':'Customer contact','schedule':hours()}]}
        self.assertEqual(self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=2',user=4,json=body).status_code,404)
        self.assertEqual(self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=1',user=2,json=body).status_code,403)
        r=self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=1',user=4,json=body)
        self.assertEqual(r.status_code,200,r.text);self.assertNotIn('RECIPIENT_FIXTURE',r.text)
        self.assertEqual(r.json()['recipient_entries'][0]['note'],'Customer contact')


if __name__=='__main__':unittest.main()
