"""Synthetic-only tests of immutable history and scoped MiniMax settings/jobs."""
import hashlib
import json
import time
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import db,face_privacy as face,minimax,reports
from tests.test_face_privacy_api import FaceFixture

RESULT={'zh':'一人站在旁邊。','en':'A person is standing nearby.'}


class Response:
    def __init__(self,status=200,content=None):
        self.status=status
        self.content=content if content is not None else json.dumps({'choices':[{'message':{'content':json.dumps(RESULT,ensure_ascii=False)}}]}).encode()
    def read(self,limit):return self.content[:limit]


class Connection:
    def __init__(self,response=None):self.response=response or Response();self.calls=[];self.closed=False
    def request(self,*args):self.calls.append(args)
    def getresponse(self):return self.response
    def close(self):self.closed=True


class MiniMaxHistoryTest(FaceFixture):
    def setUp(self):
        super().setUp();minimax.init(self.cfg);minimax._stop.clear();face._stop.clear();reports.init(self.cfg)
    def tearDown(self):
        minimax.stop();super().tearDown()
    def policy(self,tid=1,images=True,videos=True,version=1):
        # Configuration change only: production never recaptures old events.
        self.conn.execute('INSERT INTO face_privacy_settings(tenant_id,image_enabled,video_enabled,version,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET image_enabled=excluded.image_enabled,video_enabled=excluded.video_enabled,version=excluded.version',
                          (tid,int(images),int(videos),version,db.now_iso()))
        self.conn.execute('INSERT OR REPLACE INTO face_policy_history VALUES(?,?,?,?,?)',(tid,version,int(images),int(videos),db.now_iso()));self.conn.commit()
    def save_mm(self,user=4,**extra):
        previous=minimax.get_settings(1)
        body={'tenant_id':1,'enabled':True,'api_key':'fixture-minimax-secret-not-real','base_url':minimax.REGIONS[0],'model':'MiniMax-M3','expected_version':previous['version'],**extra}
        return self.req('POST','/api/v1/minimax',user=user,json=body)
    def admit(self,eid=103):
        minimax.enqueue_new_event(self.conn,eid,1);self.conn.commit()
        return self.conn.execute('SELECT * FROM event_minimax WHERE event_id=?',(eid,)).fetchone()
    def captured(self,eid=103,images=True,videos=True,version=1):
        self.conn.execute('INSERT OR IGNORE INTO event_face_policy VALUES(?,?,?,?,?,?)',(eid,1,int(images),int(videos),version,db.now_iso()));self.conn.commit()

    def test_settings_require_module_permission_and_remain_scoped(self):
        self.assertEqual(self.req('GET','/api/v1/minimax/options',user=None).status_code,401)
        self.assertEqual(self.req('GET','/api/v1/minimax',user=2).status_code,403)
        self.assertEqual(self.save_mm(user=2).status_code,403)
        self.conn.execute('UPDATE users SET minimax_access=1 WHERE id=6');self.conn.commit()
        self.assertEqual(self.save_mm(user=6).status_code,200)
        self.assertEqual(self.req('GET','/api/v1/minimax?tenant_id=2',user=6).status_code,404)
        self.assertEqual(self.save_mm(user=6,tenant_id=2).status_code,404)
        self.assertEqual(self.req('GET','/api/v1/minimax?tenant_id=2',user=5).status_code,200)
        self.assertEqual(self.save_mm(user=5).status_code,403)

    def test_key_is_never_returned_and_blank_preserves_it(self):
        response=self.save_mm();self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn('fixture-minimax-secret-not-real',response.text);self.assertTrue(response.json()['api_key_set'])
        self.assertEqual(self.save_mm(api_key='').status_code,200)
        self.assertEqual(minimax.get_settings(1)['api_key'],'fixture-minimax-secret-not-real')
        self.assertEqual(self.save_mm(enabled=False,api_key='',clear_key=True).status_code,200)
        self.assertEqual(minimax.get_settings(1)['api_key'],'')

    def test_invalid_urls_models_keys_and_stale_versions_rejected(self):
        for extra in [{'base_url':'http://127.0.0.1/private'},{'base_url':'https://evil.invalid/v1'},{'model':'MiniMax-M2.7'},{'api_key':'secret\nheader'},{'enabled':'yes'},{'expected_version':True}]:
            self.assertEqual(self.save_mm(**extra).status_code,400)
        self.assertEqual(self.save_mm().status_code,200)
        self.assertEqual(self.save_mm(expected_version=0).status_code,409)
        audit=' '.join(str(dict(r)) for r in self.conn.execute("SELECT * FROM audit_logs WHERE action='minimax.settings'"))
        self.assertNotIn('fixture-minimax-secret-not-real',audit)

    def test_enabling_or_reading_never_enqueues_history(self):
        self.save_mm()
        for path in ['/api/v1/minimax','/api/v1/events/103','/api/v1/events']:
            self.assertEqual(self.req('GET',path,user=4).status_code,200)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_minimax').fetchone()[0],0)
        minimax.init(self.cfg)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_minimax').fetchone()[0],0)

    def test_event_received_before_activation_not_admitted_after_spool_delay(self):
        self.save_mm();minimax.enqueue_new_event(self.conn,103,1,'2020-01-01T00:00:00Z');self.conn.commit()
        self.assertIsNone(minimax.brief(self.conn,103,1))

    def test_ready_analysis_preserves_source_and_is_never_resubmitted(self):
        self.save_mm();job=self.admit();before=dict(self.conn.execute('SELECT * FROM events WHERE id=103').fetchone())
        with patch.object(minimax,'_call',return_value=RESULT) as call:minimax._process(job,self.cfg);minimax._process(job,self.cfg)
        self.assertEqual(call.call_count,1)
        self.assertEqual(dict(self.conn.execute('SELECT * FROM events WHERE id=103').fetchone()),before)
        value=minimax.brief(self.conn,103,1);self.assertEqual(value['zh'],RESULT['zh']);self.assertEqual(value['en'],RESULT['en'])
        self.assertIsNone(self.conn.execute('SELECT api_key FROM event_minimax WHERE event_id=103').fetchone()['api_key'])
        self.assertIsNone(minimax.brief(self.conn,103,2))
        self.save_mm(enabled=False,model='MiniMax-M3.1-Flash')
        self.assertEqual(minimax.brief(self.conn,103,1),value)

    def test_accepted_job_uses_its_original_configuration(self):
        self.save_mm();job=self.admit();self.save_mm(enabled=False,model='MiniMax-M3.1-Flash',api_key='new-fixture-key')
        with patch.object(minimax,'_call',return_value=RESULT) as call:minimax._process(job,self.cfg)
        self.assertEqual(call.call_args.args[0]['model'],'MiniMax-M3')
        self.assertEqual(call.call_args.args[0]['api_key'],'fixture-minimax-secret-not-real')

    def test_image_missing_waits_without_network_or_description_changes(self):
        self.save_mm();job=self.admit(101)
        with patch.object(minimax,'_call') as call:minimax._process(job,self.cfg)
        call.assert_not_called();self.assertEqual(minimax.brief(self.conn,101,1)['status'],'waiting_image')

    def test_masked_event_never_sends_raw_image_if_runtime_missing(self):
        self.save_mm();self.captured();job=self.admit()
        with patch.object(face,'wait_path',side_effect=face.FacePrivacyError('face_runtime_missing')),patch.object(minimax,'_call') as call:minimax._process(job,self.cfg)
        call.assert_not_called();value=minimax.brief(self.conn,103,1)
        self.assertEqual(value['status'],'failed');self.assertIn('未向 MiniMax',value['error'])

    def test_masked_event_sends_only_protected_bytes(self):
        self.save_mm();self.captured();protected=self.cache(203,b'\xff\xd8\xffMASKED-ONLY');job=self.admit()
        with patch.object(face,'wait_path',return_value=str(protected)),patch.object(minimax,'_call',return_value=RESULT) as call:minimax._process(job,self.cfg)
        self.assertEqual(call.call_args.args[1],protected.read_bytes())

    def test_connection_test_uses_synthetic_png_and_throttles(self):
        self.save_mm()
        with patch.object(minimax,'_call',return_value=RESULT) as call:
            response=self.req('POST','/api/v1/minimax/test?tenant_id=1',user=4)
            self.assertEqual(response.status_code,200,response.text)
            self.assertTrue(call.call_args.args[1].startswith(b'\x89PNG'))
            self.assertNotIn(b'RAW-IMAGE',call.call_args.args[1])
            self.assertEqual(self.req('POST','/api/v1/minimax/test?tenant_id=1',user=4).status_code,429)

    def test_provider_contract_regions_model_thinking_and_bilingual_json(self):
        for model in minimax.MODELS:
            config={'base_url':minimax.REGIONS[0],'model':model,'api_key':'fixture-secret'};connection=Connection()
            with patch.object(minimax.http.client,'HTTPSConnection',return_value=connection) as factory:
                result=minimax._call(config,b'fake-image','image/jpeg',['吸煙'])
            self.assertEqual(result,RESULT);self.assertEqual(factory.call_args.args[0],'api.minimax.io')
            request=connection.calls[0];self.assertEqual(request[:2],('POST','/v1/chat/completions'))
            payload=json.loads(request[2]);self.assertTrue(payload['messages'][0]['content'][1]['image_url']['url'].startswith('data:image/jpeg;base64,'))
            if model=='MiniMax-M3':self.assertEqual(payload['thinking'],{'type':'disabled'})
            else:self.assertNotIn('thinking',payload);self.assertEqual(payload['reasoning_effort'],'low')
            self.assertTrue(connection.closed)

    def test_provider_errors_never_expose_response_or_credentials(self):
        config={'base_url':minimax.REGIONS[0],'model':'MiniMax-M3','api_key':'SECRET'}
        for response in [Response(401,b'SECRET'),Response(429,b'SECRET'),Response(302,b'SECRET'),Response(content=b'[]'),Response(content=b'bad SECRET')]:
            with patch.object(minimax.http.client,'HTTPSConnection',return_value=Connection(response)):
                with self.assertRaises(minimax.AnalysisError) as error:minimax._call(config,b'image','image/jpeg')
            self.assertNotIn('SECRET',str(error.exception))

    def test_interrupted_requests_not_automatically_billed_again(self):
        self.save_mm();self.admit();self.conn.execute("UPDATE event_minimax SET status='processing'");self.conn.commit()
        minimax.init(self.cfg)
        self.assertEqual(minimax.brief(self.conn,103,1)['status'],'failed')
        self.assertIsNone(self.conn.execute('SELECT api_key FROM event_minimax').fetchone()['api_key'])

    def test_old_record_stays_original_after_switches_even_without_runtime(self):
        before=self.req('GET','/media/203').content
        self.policy(version=1)
        self.assertFalse(face.enabled(self.conn.execute('SELECT * FROM event_media WHERE id=203').fetchone()))
        self.assertEqual(self.req('GET','/media/203?download=1').content,before)
        self.assertEqual(self.req('GET','/api/v1/media/203/privacy').json()['status'],'disabled')
        self.assertFalse(self.req('GET','/api/v1/events/103').json()['privacy']['image_enabled'])

    def test_new_record_captures_enabled_policy_and_later_disable_does_not_relax_it(self):
        self.policy();self.captured();row=self.conn.execute('SELECT * FROM event_media WHERE id=203').fetchone()
        self.assertTrue(face.enabled(row))
        self.policy(images=False,videos=False,version=2)
        self.assertTrue(face.enabled(row));self.assertEqual(face.media_policy(row)['version'],1)
        face.capture_event(self.conn,103,1);self.conn.commit();self.assertTrue(face.enabled(row))

    def test_settings_api_switch_does_not_cancel_jobs_or_change_player_policy(self):
        self.captured()
        with patch.object(face,'cancel_tenant') as cancel:
            response=self.req('POST','/api/v1/face-privacy',user=4,json={'tenant_id':1,'image_enabled':False,'video_enabled':True,'expected_version':0})
        self.assertEqual(response.status_code,200);cancel.assert_not_called()
        self.assertTrue(face.event_policy(103,1)['image_enabled'])

    def test_backfill_recovers_reception_time_policy_from_audit_not_current_switch(self):
        self.conn.execute("DELETE FROM meta WHERE key='face-captured-policy-v1'")
        self.conn.execute('DELETE FROM event_face_policy');self.conn.execute('DELETE FROM face_policy_history')
        for when,enabled in [('2026-10-26T03:00:00Z',True),('2026-10-26T05:00:00Z',False)]:
            self.conn.execute('INSERT INTO audit_logs(tenant_id,action,detail,created_at) VALUES(1,?,?,?)',('privacy.settings',json.dumps({'image_enabled':enabled,'video_enabled':enabled}),when))
        self.conn.commit();face.init(self.cfg)
        self.assertTrue(face.event_policy(103,1)['image_enabled']) # first received04:00
        self.assertFalse(face.settings(1)['image_enabled'])
        self.assertFalse(face.event_policy(102,2)['image_enabled'])

    def test_early_media_and_late_event_use_a_fixed_event_policy(self):
        self.captured();row=dict(self.conn.execute('SELECT * FROM event_media WHERE id=203').fetchone());row['event_id']=None
        face.capture_media(self.conn,row);self.conn.commit();self.assertFalse(face.media_policy(row)['image_enabled'])
        row['event_id']=103;self.assertTrue(face.media_policy(row)['image_enabled'])

    def test_real_ingestion_admits_one_new_job_and_keeps_history_after_settings_change(self):
        import struct,zlib
        def chunk(k,data):return struct.pack('>I',len(data))+k+data+struct.pack('>I',zlib.crc32(k+data)&0xffffffff)
        png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\0\x10\x80\xe0'))+chunk(b'IEND',b'')
        with patch.object(minimax,'_call',return_value=RESULT) as provider:
            with TestClient(self.main.app) as client:
                client.cookies.set('aiep_session','privacy-session-4')
                self.assertEqual(client.post('/api/v1/minimax',json={'tenant_id':1,'enabled':True,'api_key':'fixture-key','base_url':minimax.REGIONS[0],'model':'MiniMax-M3','expected_version':0}).status_code,200)
                for state in ['start','snap','end']:
                    response=client.post('/api/v1/ingest/events/privacy-fixture-device-1',json={'event':state,'uuid':'minimax-new-only','sid':'1','vid':'1','types':['吸煙'],'snap':'/qa/minimax.png','time':int(time.time()*1000),'data':{'desc':'Original machine description'}})
                    self.assertEqual(response.status_code,200,response.text)
                response=client.post('/api/v1/ingest/files/privacy-fixture-device-1',content=png,headers={'Content-Type':'image/png','path':'/qa/minimax.png'})
                self.assertEqual(response.status_code,200,response.text)
                deadline=time.monotonic()+10;row=None
                while time.monotonic()<deadline:
                    row=self.conn.execute("SELECT * FROM event_minimax WHERE status='ready'").fetchone()
                    if row:break
                    time.sleep(.05)
                self.assertIsNotNone(row)
                result=client.get('/api/v1/events/'+str(row['event_id'])).json()
                self.assertEqual(result['description'],'Original machine description');self.assertEqual(result['minimax']['zh'],RESULT['zh'])
                url=result['media'][0]['url'];self.assertEqual(client.get(url).content,png)
                self.assertEqual(client.post('/api/v1/face-privacy',json={'tenant_id':1,'image_enabled':True,'video_enabled':True,'expected_version':0}).status_code,200)
                self.assertEqual(client.get(url).content,png)
                self.assertFalse(client.get('/api/v1/events/'+str(row['event_id'])).json()['privacy']['image_enabled'])
                self.assertIsNone(client.get('/api/v1/events/103').json()['minimax'])
                self.assertEqual(provider.call_count,1)

    def test_source_change_during_provider_call_does_not_save_a_wrong_analysis(self):
        self.save_mm();job=self.admit();row=self.conn.execute('SELECT * FROM event_media WHERE id=203').fetchone();path=face._source(row,self.cfg)
        def changing(*args):path.write_bytes(b'X'*path.stat().st_size);return RESULT
        with patch.object(minimax,'_call',side_effect=changing):minimax._process(job,self.cfg)
        result=minimax.brief(self.conn,103,1);self.assertEqual(result['status'],'failed');self.assertIsNone(result['zh'])

    def test_new_delegated_grant_cannot_be_assigned_across_tenants(self):
        self.assertEqual(self.req('PATCH','/api/v1/users/2',user=4,json={'minimax_access':True}).status_code,200)
        self.assertTrue(self.req('GET','/api/v1/me',user=2).json()['can_manage_minimax'])
        self.assertEqual(self.req('PATCH','/api/v1/users/3',user=4,json={'minimax_access':True}).status_code,404)
        self.assertEqual(self.req('PATCH','/api/v1/users/2',user=4,json={'minimax_access':'true'}).status_code,400)

    def test_clearing_key_cancels_pending_work_without_changing_ready_history(self):
        self.save_mm();job=self.admit();self.assertEqual(self.save_mm(enabled=False,clear_key=True,api_key='').status_code,200)
        with patch.object(minimax,'_call') as provider:minimax._process(job,self.cfg)
        provider.assert_not_called();result=minimax.brief(self.conn,103,1);self.assertEqual(result['status'],'failed');self.assertIn('清除',result['error'])

    def test_stale_connection_test_never_uses_a_different_saved_configuration(self):
        self.save_mm()
        with patch.object(minimax,'_call') as provider:
            self.assertEqual(self.req('POST','/api/v1/minimax/test?tenant_id=1&expected_version=0',user=4).status_code,409)
        provider.assert_not_called()

    def test_clear_key_during_inflight_request_never_saves_or_announces_result(self):
        self.save_mm();job=self.admit()
        def cancelled(*args):
            self.assertEqual(self.save_mm(enabled=False,clear_key=True,api_key='').status_code,200)
            return RESULT
        with patch.object(minimax,'_call',side_effect=cancelled),patch.object(minimax.bus,'publish') as publish:
            minimax._process(job,self.cfg)
        result=minimax.brief(self.conn,103,1)
        self.assertEqual(result['status'],'failed');self.assertIsNone(result['zh']);publish.assert_not_called()


if __name__=='__main__':unittest.main()
