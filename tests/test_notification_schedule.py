"""Tenant-wide notification windows, boundaries and no catch-up guarantees."""
from datetime import datetime, timedelta, timezone
import copy
import unittest
from unittest.mock import patch

from app import db,notifications as nt,notification_schedule as ns
from tests.test_face_privacy_api import FaceFixture


def at(day,time):
    return datetime.fromisoformat(day+'T'+time+':00+08:00').astimezone(timezone.utc)


def slot(days=None,start='09:00',end='18:00',all_day=False):
    return {'days':days if days is not None else [0,1,2,3,4],'start':start,'end':end,'all_day':all_day}


class ScheduleWindowTest(unittest.TestCase):
    def policy(self,*slots):return {'enabled':True,'slots':list(slots),'timezone':'Asia/Hong_Kong'}

    def test_start_inclusive_end_exclusive_seconds_and_hong_kong_day(self):
        p=self.policy(slot())
        for t,allowed in [('08:59',False),('09:00',True),('17:59',True),('18:00',False)]:
            with self.subTest(t=t):self.assertEqual(ns.window(p,at('2026-11-09',t)) is not False,allowed)
        self.assertIs(ns.window(p,at('2026-11-14','10:00')),False)

    def test_overnight_uses_start_day_including_sunday_to_monday(self):
        p=self.policy(slot([6],'20:00','08:00'))
        self.assertIsNot(ns.window(p,at('2026-11-08','20:00')),False)
        self.assertIsNot(ns.window(p,at('2026-11-09','07:59')),False)
        self.assertIs(ns.window(p,at('2026-11-09','08:00')),False)
        self.assertIs(ns.window(p,at('2026-11-09','21:00')),False)

    def test_overlapping_and_adjacent_windows_merge_but_gaps_do_not(self):
        p=self.policy(slot([0],'09:00','12:00'),slot([0],'11:00','13:00'),slot([0],'13:00','18:00'))
        self.assertEqual(ns.window(p,at('2026-11-09','09:01')),at('2026-11-09','18:00').timestamp())
        p=self.policy(slot([0],'09:00','12:00'),slot([0],'13:00','18:00'))
        self.assertEqual(ns.window(p,at('2026-11-09','10:00')),at('2026-11-09','12:00').timestamp())
        self.assertIs(ns.window(p,at('2026-11-09','12:30')),False)

    def test_all_day_and_full_week_continuous_coverage(self):
        p=self.policy(slot([0],'00:00','00:00',True))
        self.assertEqual(ns.window(p,at('2026-11-09','23:59')),at('2026-11-10','00:00').timestamp())
        self.assertIs(ns.window(p,at('2026-11-10','00:00')),False)
        self.assertIsNone(ns.window(self.policy(slot(list(range(7)),'00:00','00:00',True)),at('2026-11-09','12:00')))
        self.assertIsNone(ns.window({'enabled':False},at('2026-11-09','12:00')))

    def test_validation_rejects_invalid_unbounded_and_ambiguous_values(self):
        good={'enabled':True,'version':0,'slots':[slot()]}
        invalid=[None,[],{**good,'version':True},{**good,'enabled':1},{**good,'timezone':'UTC'},
                 {**good,'slots':[]},{**good,'slots':[slot()]*22},
                 {**good,'slots':[slot([])]},{**good,'slots':[slot([True])]},
                 {**good,'slots':[slot([7])]},{**good,'slots':[slot(start='24:00')]},
                 {**good,'slots':[slot(start='9:00')]},{**good,'slots':[slot(start='18:00')]},
                 {**good,'untrusted':True}]
        for body in invalid:
            with self.subTest(body=body),self.assertRaises(ValueError):ns.validate(body)
        self.assertEqual(ns.validate({**good,'slots':[slot([1,1,0])]})['slots'][0]['days'],[0,1])


class NotificationScheduleTest(FaceFixture):
    def setUp(self):
        super().setUp();nt.init()
        for name in ('send_telegram','send_email'):
            guard=patch.object(nt,name);guard.start();self.addCleanup(guard.stop)
        self.clock=patch.object(ns,'now',return_value=at('2026-11-09','08:00'));self.now=self.clock.start();self.addCleanup(self.clock.stop)
        for channel,recipient in [('telegram','-123'),('email','qa@example.invalid')]:
            d={**nt.defaults(channel),'enabled':True,'recipients':[recipient]}
            if channel=='telegram':d['bot_token']='123:SCHEDULE_FIXTURE_ONLY'
            else:d.update(host='smtp.invalid',sender='qa@example.invalid')
            nt.save_settings(1,channel,d,0)

    def set_time(self,day,time):self.now.return_value=at(day,time)
    def save(self,slots=None,enabled=True,tid=1):
        return nt.save_schedule(tid,{'version':ns.public(self.conn,tid)['version'],'enabled':enabled,'slots':slots if slots is not None else [slot()]})
    def enqueue(self,eid=103):
        stamp=ns.now().isoformat(timespec='milliseconds')
        # Channel enable timestamps use the real clock; align this fixture only.
        self.conn.execute("UPDATE notification_settings SET enabled_at='2026-01-01T00:00:00Z'")
        self.conn.execute('UPDATE events SET created_at=? WHERE id=?',(stamp,eid))
        nt.enqueue_event(self.conn,eid);self.conn.commit();self.due()
    def due(self):self.conn.execute('UPDATE notification_jobs SET available_at=0');self.conn.commit()
    def jobs(self):return [dict(r) for r in self.conn.execute('SELECT * FROM notification_jobs ORDER BY id')]

    def test_default_all_hours_preserves_existing_behavior_and_init_is_idempotent(self):
        self.assertFalse(ns.public(self.conn,1)['enabled']);nt.init();nt.init();self.enqueue()
        self.assertEqual(len(self.jobs()),2)
        self.assertTrue(all(j['schedule_version']==0 and j['schedule_deadline'] is None for j in self.jobs()))

    def test_closed_event_keeps_source_and_never_queues_either_channel(self):
        self.save();before=dict(self.conn.execute('SELECT * FROM events WHERE id=103').fetchone())
        self.enqueue();self.assertEqual(self.jobs(),[])
        after=dict(self.conn.execute('SELECT * FROM events WHERE id=103').fetchone())
        before.pop('created_at');after.pop('created_at');self.assertEqual(before,after)
        self.set_time('2026-11-09','10:00');nt.enqueue_event(self.conn,103);self.conn.commit()
        self.assertEqual(self.jobs(),[])

    def test_open_event_sends_both_channels_and_preserves_dedup(self):
        self.save();self.set_time('2026-11-09','10:00');self.enqueue()
        self.assertEqual(len(self.jobs()),2)
        with patch.object(nt,'send_telegram') as tg,patch.object(nt,'send_email') as mail:
            nt.dispatch_one(self.cfg);nt.dispatch_one(self.cfg)
            nt.enqueue_event(self.conn,103);self.conn.commit();self.due();self.assertFalse(nt.dispatch_one(self.cfg))
        tg.assert_called_once();mail.assert_called_once()

    def test_expired_jobs_do_not_send_when_next_window_reopens_even_after_restart(self):
        self.save();self.set_time('2026-11-09','17:59');self.enqueue()
        self.set_time('2026-11-10','10:00');nt.init()
        with patch.object(nt,'send_telegram') as tg,patch.object(nt,'send_email') as mail:nt.dispatch_one(self.cfg);nt.dispatch_one(self.cfg)
        tg.assert_not_called();mail.assert_not_called()
        self.assertTrue(all(j['status']=='cancelled' and j['attempts']==0 for j in self.jobs()))

    def test_boundary_is_checked_again_after_media_preparation(self):
        self.save();self.set_time('2026-11-09','17:59');self.enqueue()
        def photo(*args):self.set_time('2026-11-09','18:00');return None,None
        with patch.object(nt,'load_photo',side_effect=photo),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['attempts'],0)

    def test_translation_or_mask_wait_cannot_carry_into_another_window(self):
        self.save();self.set_time('2026-11-09','17:59');self.enqueue()
        with patch.object(nt,'message',side_effect=nt.TranslationPending('Waiting',5)):nt.dispatch_one(self.cfg)
        self.set_time('2026-11-10','10:00');self.due()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['status'],'cancelled')

    def test_customer_policies_do_not_affect_other_tenants(self):
        self.save();self.assertFalse(ns.public(self.conn,2)['enabled'])
        self.assertIsNone(ns.window(ns.public(self.conn,2),ns.now()))
        nt.save_settings(2,'telegram',{**nt.defaults('telegram'),'enabled':True,'bot_token':'123:OTHER_FIXTURE','recipients':['-222']},0)
        self.enqueue(102)
        self.assertEqual([(j['tenant_id'],j['recipient']) for j in self.jobs()],[(2,'-222')])

    def test_saving_cancels_queued_tests_and_events_but_leaves_sent_history(self):
        self.enqueue();self.conn.execute("UPDATE notification_jobs SET status='sent',sent_at='2026-11-01T00:00:00Z',attempts=1 WHERE channel='email'");self.conn.commit()
        nt.enqueue_test(1,'telegram');self.save()
        jobs=self.jobs();sent=next(j for j in jobs if j['channel']=='email');self.assertEqual(sent['status'],'sent');self.assertEqual(sent['sent_at'],'2026-11-01T00:00:00Z')
        self.assertEqual([j['status'] for j in jobs if j['channel']=='telegram'],['cancelled','cancelled'])

    def test_manual_retry_and_connection_test_respect_window_without_override(self):
        self.save()
        with self.assertRaisesRegex(ValueError,'通知時段'):nt.enqueue_test(1,'telegram')
        self.set_time('2026-11-09','10:00');self.enqueue()
        self.conn.execute("UPDATE notification_jobs SET status='failed'");self.conn.commit()
        self.set_time('2026-11-10','10:00')
        with self.assertRaisesRegex(ValueError,'已結束'):nt.retry_job(1,self.jobs()[0]['id'])

    def test_policy_change_never_backfills_previously_suppressed_event(self):
        self.save();self.enqueue()
        self.set_time('2026-11-09','10:00');self.save(enabled=False)
        nt.enqueue_event(self.conn,103);self.conn.commit();self.assertEqual(self.jobs(),[])

    def test_late_first_enqueue_uses_first_platform_record_time_not_device_event_time(self):
        self.save();self.set_time('2026-11-09','10:00')
        self.conn.execute("UPDATE notification_settings SET enabled_at='2026-01-01T00:00:00Z'")
        self.conn.execute("UPDATE events SET created_at='2026-11-09T00:30:00Z' WHERE id=103")
        nt.enqueue_event(self.conn,103);self.conn.commit();self.assertEqual(self.jobs(),[])

    def test_first_late_attachment_in_a_later_window_cannot_create_catchup(self):
        self.save();self.set_time('2026-11-10','10:00')
        self.conn.execute("UPDATE notification_settings SET enabled_at='2026-01-01T00:00:00Z'")
        self.conn.execute("UPDATE events SET created_at='2026-11-09T09:59:00Z' WHERE id=103")
        nt.enqueue_event(self.conn,103);self.conn.commit();self.assertEqual(self.jobs(),[])

    def test_failed_schedule_save_rolls_back_policy_and_queue_changes(self):
        self.enqueue();before=self.jobs();original=ns.save
        def fail(*args):original(*args);raise RuntimeError('Synthetic failure')
        with patch.object(ns,'save',side_effect=fail),self.assertRaises(RuntimeError):self.save()
        self.assertEqual(ns.public(self.conn,1)['version'],0);self.assertEqual(self.jobs(),before)

    def test_schedule_api_scope_validation_size_and_optimistic_conflict(self):
        body={'version':0,'enabled':True,'slots':[slot()]}
        for user,tid,status in [(None,1,401),(2,1,403),(4,2,404)]:
            r=self.req('PUT','/api/v1/notifications/schedule?tenant_id='+str(tid),user=user,json=body)
            self.assertEqual(r.status_code,status,r.text)
        r=self.req('PUT','/api/v1/notifications/schedule?tenant_id=1',user=4,json=body)
        self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['version'],1)
        self.assertEqual(self.req('PUT','/api/v1/notifications/schedule?tenant_id=1',user=4,json=body).status_code,409)
        self.assertEqual(self.req('PUT','/api/v1/notifications/schedule?tenant_id=1',user=4,content=b'x'*16385).status_code,413)
        r=self.req('GET','/api/v1/notifications/settings?tenant_id=1',user=4)
        self.assertEqual(r.json()['schedule']['version'],1)
        self.assertNotIn('SCHEDULE_FIXTURE',r.text)


if __name__=='__main__':unittest.main()
