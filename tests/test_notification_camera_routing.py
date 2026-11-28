"""Camera-specific recipient routing with real SQLite/API and mocked delivery."""
import json
import time
import unittest
from unittest.mock import patch

from app import db,notifications as nt,face_privacy as face,processor
from tests.test_face_privacy_api import FaceFixture


class NotificationCameraRoutingTest(FaceFixture):
    def setUp(self):
        super().setUp();nt.init()
        self.conn.execute("INSERT INTO ai_servers(id,tenant_id,name,device_key,created_at) VALUES(3,1,'Device B','fixture-camera-routing-key','2026-10-28T00:00:00Z')")
        for cid,tid,sid,vid in [(11,1,1,'01'),(12,1,1,'02'),(13,1,3,'01'),(21,2,2,'01')]:
            self.conn.execute('INSERT INTO cameras(id,tenant_id,ai_server_id,source_vid,source_name,created_at) VALUES(?,?,?,?,?,?)',
                              (cid,tid,sid,vid,'CAM1' if vid=='01' else 'CAM2','2026-10-28T00:00:00Z'))
        for eid,cid,vid in [(101,12,'02'),(103,11,'01'),(102,21,'01')]:
            self.conn.execute('UPDATE events SET camera_id=?,source_vid=? WHERE id=?',(cid,vid,eid))
        self.conn.commit();self.keys={r['id']:r['key'] for tid in (1,2) for r in nt.camera_options(tid)}

    def settings(self,ch,entries,**extra):
        body={**nt.defaults(ch),'enabled':True,'recipients':[r['address'] for r in entries],'recipient_entries':entries,**extra}
        if ch=='telegram':body['bot_token']='123:CAMERA_FIXTURE_ONLY'
        else:body.update(host='smtp.invalid',sender='qa@example.invalid')
        return nt.save_settings(1,ch,body,nt.public_settings(1,ch)['version'])

    def entry(self,address,*cids,**extra):
        result={'address':address,'enabled':True,'alerts':True,**extra}
        if cids:result['camera_keys']=[self.keys[cid] for cid in cids]
        return result

    def enqueue(self,eid):
        self.conn.execute('UPDATE events SET created_at=? WHERE id=?',(db.now_iso(),eid))
        nt.enqueue_event(self.conn,eid);self.conn.commit()

    def jobs(self):return [dict(r) for r in self.conn.execute('SELECT * FROM notification_jobs ORDER BY id')]
    def due(self):self.conn.execute('UPDATE notification_jobs SET available_at=0');self.conn.commit()

    def test_camera_options_are_admin_only_scoped_and_never_expose_device_credentials(self):
        for user,expected in [(None,401),(2,403),(5,403),(4,200),(1,200)]:
            response=self.req('GET','/api/v1/notifications/cameras?tenant_id=1',user=user)
            self.assertEqual(response.status_code,expected,response.text)
        response=self.req('GET','/api/v1/notifications/cameras?tenant_id=1',user=4)
        self.assertEqual({r['id'] for r in response.json()['cameras']},{11,12,13})
        self.assertNotIn('device_key',response.text);self.assertNotIn('CAMERA_FIXTURE',response.text)
        self.assertEqual(self.req('GET','/api/v1/notifications/cameras?tenant_id=2',user=4).status_code,404)

    def test_camera_one_and_two_go_to_independent_telegram_and_email_recipients(self):
        self.settings('telegram',[self.entry('-101',11),self.entry('-102',12)])
        self.settings('email',[self.entry('a@example.invalid',12),self.entry('b@example.invalid',11)])
        self.enqueue(103);self.enqueue(101);self.enqueue(102)
        self.assertEqual({(r['event_id'],r['channel'],r['recipient']) for r in self.jobs()},
                         {(103,'telegram','-101'),(101,'telegram','-102'),(103,'email','b@example.invalid'),(101,'email','a@example.invalid')})

    def test_one_recipient_can_receive_multiple_cameras_and_all_cameras_remains_default(self):
        self.settings('telegram',[self.entry('-101',11,12),self.entry('-999')])
        self.enqueue(103);self.enqueue(101)
        self.assertEqual([(r['event_id'],r['recipient']) for r in self.jobs()],[(103,'-101'),(103,'-999'),(101,'-101'),(101,'-999')])

    def test_identical_cam_names_and_vid_on_other_device_do_not_match(self):
        self.settings('telegram',[self.entry('-101',13)])
        self.enqueue(103);self.assertEqual(self.jobs(),[])
        self.conn.execute('UPDATE events SET ai_server_id=3,camera_id=13 WHERE id=103');self.conn.commit()
        self.enqueue(103);self.assertEqual([r['recipient'] for r in self.jobs()],['-101'])

    def test_labels_can_be_renamed_without_changing_selected_route(self):
        self.settings('telegram',[self.entry('-101',11)])
        self.conn.execute("UPDATE cameras SET display_name='Renamed channel' WHERE id=11")
        self.conn.execute("UPDATE ai_servers SET name='Renamed device' WHERE id=1");self.conn.commit()
        self.assertEqual(next(c['key'] for c in nt.camera_options(1) if c['id']==11),self.keys[11])
        self.enqueue(103);self.assertEqual(len(self.jobs()),1)

    def test_vid_is_exact_and_unknown_camera_does_not_match_selected_scope(self):
        self.settings('telegram',[self.entry('-101',11),self.entry('-999')])
        self.conn.execute("UPDATE events SET camera_id=NULL,source_vid='1' WHERE id=103");self.conn.commit()
        self.enqueue(103);self.assertEqual([r['recipient'] for r in self.jobs()],['-999'])

    def test_source_identity_still_routes_when_event_camera_id_is_missing(self):
        self.settings('telegram',[self.entry('-101',11)])
        self.conn.execute('UPDATE events SET camera_id=NULL WHERE id=103');self.conn.commit()
        self.enqueue(103);self.assertEqual([r['recipient'] for r in self.jobs()],['-101'])

    def test_legacy_client_omitting_scope_keeps_saved_restriction_and_explicit_null_clears_it(self):
        self.settings('telegram',[self.entry('-101',11)])
        result=self.settings('telegram',[self.entry('-101')])
        self.assertEqual(result['recipient_entries'][0]['camera_keys'],[self.keys[11]])
        self.enqueue(101);self.assertEqual(self.jobs(),[])
        result=self.settings('telegram',[self.entry('-101',camera_keys=None)])
        self.assertNotIn('camera_keys',result['recipient_entries'][0]);self.enqueue(101)
        self.assertEqual(len(self.jobs()),1)

    def test_empty_invalid_foreign_and_oversized_scopes_are_rejected_without_mutating_settings(self):
        self.settings('telegram',[self.entry('-101',11)])
        old=nt.public_settings(1,'telegram')
        for scope in ([],True,'all',[1],[None],[self.keys[21]],['999:'+('a'*24)],[self.keys[11]]*201):
            with self.subTest(scope=scope):
                with self.assertRaises(ValueError):self.settings('telegram',[self.entry('-101',camera_keys=scope)])
                self.assertEqual(nt.public_settings(1,'telegram'),old)

    def test_duplicate_selection_is_deduplicated_and_recipient_disabled_switches_still_apply(self):
        result=self.settings('telegram',[self.entry('-101',11,11),self.entry('-102',11,enabled=False),self.entry('-103',11,alerts=False)])
        self.assertEqual(result['recipient_entries'][0]['camera_keys'],[self.keys[11]])
        self.enqueue(103);self.assertEqual([r['recipient'] for r in self.jobs()],['-101'])

    def test_event_type_filter_and_camera_scope_are_both_required(self):
        self.settings('telegram',[self.entry('-101',11)],event_types=['跌倒'])
        self.enqueue(103);self.assertEqual(self.jobs(),[])
        self.conn.execute("UPDATE events SET event_types='[\"跌倒\"]' WHERE id=101");self.conn.commit()
        self.enqueue(101);self.assertEqual(self.jobs(),[])
        self.conn.execute("UPDATE events SET event_types='[\"跌倒\"]' WHERE id=103");self.conn.commit()
        self.enqueue(103);self.assertEqual(len(self.jobs()),1)

    def test_explicit_connection_tests_target_all_active_recipients_without_camera_scope(self):
        self.settings('telegram',[self.entry('-101',11),self.entry('-102',12),self.entry('-103',13,enabled=False)])
        nt.enqueue_test(1,'telegram')
        self.assertEqual([r['recipient'] for r in self.jobs()],['-101','-102'])
        self.assertTrue(all(r['is_test'] for r in self.jobs()))

    def test_scope_is_rechecked_before_delivery_after_late_event_source_update(self):
        self.settings('telegram',[self.entry('-101',11)])
        self.enqueue(103);self.due()
        self.conn.execute("UPDATE events SET camera_id=12,source_vid='02' WHERE id=103");self.conn.commit()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['status'],'cancelled')
        self.assertEqual(self.jobs()[0]['attempts'],0)

    def test_manual_retry_cannot_send_event_that_no_longer_matches_current_scope(self):
        self.settings('telegram',[self.entry('-101',11)])
        self.enqueue(103);jid=self.jobs()[0]['id']
        self.conn.execute("UPDATE notification_jobs SET status='failed' WHERE id=?",(jid,))
        self.conn.execute("UPDATE events SET source_vid='02',camera_id=12 WHERE id=103");self.conn.commit()
        with self.assertRaises(ValueError):nt.retry_job(1,jid)
        response=self.req('POST',f'/api/v1/notifications/logs/{jid}/retry?tenant_id=1',user=4)
        self.assertEqual(response.status_code,400)

    def test_deleted_camera_integer_id_reuse_cannot_redirect_old_recipient(self):
        self.settings('telegram',[self.entry('-101',11)])
        self.conn.execute('DELETE FROM cameras WHERE id=11')
        self.conn.execute("INSERT INTO cameras(id,tenant_id,ai_server_id,source_vid,created_at) VALUES(11,1,1,'99','2026-10-29T00:00:00Z')")
        self.conn.execute("UPDATE events SET source_vid='99' WHERE id=103");self.conn.commit()
        self.assertNotEqual(next(c['key'] for c in nt.camera_options(1) if c['id']==11),self.keys[11])
        self.enqueue(103);self.assertEqual(self.jobs(),[])
        with self.assertRaises(ValueError):self.settings('telegram',[self.entry('-101')])

    def test_saving_routes_cancels_old_pending_jobs_without_replaying_sent_history(self):
        self.settings('telegram',[self.entry('-101')]);self.enqueue(103)
        self.conn.execute("UPDATE notification_jobs SET status='sent',sent_at=?",(db.now_iso(),));self.conn.commit()
        original=self.jobs()[0].copy();self.settings('telegram',[self.entry('-101',12)])
        self.assertEqual(self.jobs()[0],original)
        nt.enqueue_event(self.conn,103);self.conn.commit();self.assertEqual(len(self.jobs()),1)

    def test_scoped_delivery_still_waits_for_masking_then_sends_only_protected_image(self):
        self.policy();self.settings('telegram',[self.entry('-101',11),self.entry('-102',12)])
        self.enqueue(103);self.due()
        with patch.object(face,'request',return_value={'status':'processing'}),patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        send.assert_not_called();self.assertEqual(self.jobs()[0]['attempts'],0)
        protected=self.cache(203,b'\xff\xd8\xffROUTED-MASKED-PHOTO\xff\xd9');self.due()
        with patch.object(nt,'send_telegram') as send:nt.dispatch_one(self.cfg)
        self.assertEqual(send.call_args.args[1],'-101')
        self.assertEqual(send.call_args.kwargs['photo'],(protected.read_bytes(),'image/jpeg'))
        self.assertFalse(send.call_args.kwargs['allow_text_fallback']);self.assertEqual(len(self.jobs()),1)

    def test_settings_api_rejects_cross_tenant_scope_and_preserves_key(self):
        self.settings('telegram',[self.entry('-101',11)])
        body={**nt.public_settings(1,'telegram'),'recipient_entries':[self.entry('-101',21)]}
        response=self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=1',user=4,json=body)
        self.assertEqual(response.status_code,400)
        body['recipient_entries']=[self.entry('-101',12)]
        response=self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=1',user=4,json=body)
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn('CAMERA_FIXTURE',response.text)
        self.assertIn('CAMERA_FIXTURE',nt.settings_row(1,'telegram')['settings'])

    def test_settings_body_supports_twenty_recipients_with_two_hundred_cameras_and_has_a_hard_limit(self):
        self.conn.executemany('INSERT INTO cameras(id,tenant_id,ai_server_id,source_vid,created_at) VALUES(?,1,1,?,?)',
                              [(100+i,'bulk-'+str(i),'2026-10-29T00:00:00Z') for i in range(200)])
        self.conn.commit();keys=[c['key'] for c in nt.camera_options(1) if c['id']>=100]
        entries=[self.entry('-100'+str(i),camera_keys=keys) for i in range(20)]
        body={**nt.defaults('telegram'),'version':0,'enabled':True,'bot_token':'123:BULK_FIXTURE',
              'recipients':[r['address'] for r in entries],'recipient_entries':entries}
        self.assertGreater(len(json.dumps(body)),32768)
        response=self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=1',user=4,json=body)
        self.assertEqual(response.status_code,200,response.text)
        response=self.req('PUT','/api/v1/notifications/settings/telegram?tenant_id=1',user=4,content=b'x'*262145)
        self.assertEqual(response.status_code,413)

    def test_real_processor_routes_start_snap_end_once_for_the_actual_camera(self):
        self.settings('telegram',[self.entry('-101',11),self.entry('-102',12)])
        self.settings('email',[self.entry('a@example.invalid',11),self.entry('b@example.invalid',12)])
        proc=processor.Processor(self.cfg)
        for state in ('start','snap','end'):
            proc.process_event({'tenant_id':1,'ai_server_id':1,'received_at':db.now_iso(),
                                'body':json.dumps({'event':state,'uuid':'camera-routing-real-processor','sid':'1','vid':'01',
                                                   'time':int(time.time()*1000),'types':['吸煙'],'data':{'desc':'Routing fixture'}})})
        jobs=self.jobs();self.assertEqual(len(jobs),2)
        self.assertEqual({(j['channel'],j['recipient']) for j in jobs},{('telegram','-101'),('email','a@example.invalid')})
        self.assertEqual(len({j['event_id'] for j in jobs}),1)


if __name__=='__main__':unittest.main()
