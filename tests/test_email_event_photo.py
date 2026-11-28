"""Email MIME images and protected-photo delivery, using synthetic data only."""
import hashlib
import json
import smtplib
import struct
import time
import unittest
import zlib
from email import policy
from email.parser import BytesParser
from unittest.mock import patch

from app import db,notifications as nt,face_privacy as face
from tests.test_face_privacy_api import FaceFixture

def png():
    def chunk(name,data):return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data)&0xffffffff)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\0\x10\x80\xe0'))+chunk(b'IEND',b'')

PNG=png()

class EmailEventPhotoTest(FaceFixture):
    def setUp(self):
        super().setUp();nt.init()
        self.settings={**nt.defaults('email'),'enabled':True,'host':'smtp.invalid','sender':'sender@example.invalid',
                       'username':'fixture-user','password':'fixture-password','recipients':['qa@example.invalid']}
        source=self.conn.execute('SELECT * FROM event_media WHERE id=203').fetchone()
        (self.root/'media_dir'/source['storage_key']).write_bytes(PNG)
        self.conn.execute("UPDATE event_media SET mime_type='image/png',file_size=?,checksum=? WHERE id=203",(len(PNG),hashlib.sha256(PNG).hexdigest()));self.conn.commit()

    def configure(self,**extra):
        self.settings.update(extra)
        return nt.save_settings(1,'email',self.settings,nt.public_settings(1,'email')['version'])

    def enqueue(self):
        self.configure()
        self.conn.execute('UPDATE events SET created_at=? WHERE id=103',(db.now_iso(),));nt.enqueue_event(self.conn,103);self.conn.commit();self.due()
        return dict(self.conn.execute('SELECT * FROM notification_jobs ORDER BY id DESC LIMIT 1').fetchone())

    def due(self):self.conn.execute('UPDATE notification_jobs SET available_at=0');self.conn.commit()
    def job(self):return dict(self.conn.execute('SELECT * FROM notification_jobs ORDER BY id LIMIT 1').fetchone())
    def parsed(self,smtp):return BytesParser(policy=policy.default).parsebytes(smtp.return_value.__enter__.return_value.send_message.call_args.args[0].as_bytes())
    def images(self,message):return [part for part in message.walk() if part.get_content_maintype()=='image']

    def test_email_has_plain_fallback_html_cid_and_binary_image_without_public_image_url(self):
        with patch.object(nt.smtplib,'SMTP') as smtp:
            nt.send_email(self.settings,'qa@example.invalid','Event alert','Event description\n查看事件（需要登入）：https://example.invalid/?event=103&view=details',123,photo=(PNG,'image/png'))
            message=self.parsed(smtp)
        self.assertEqual(message.get_content_type(),'multipart/alternative')
        self.assertIn('Event description',message.get_body(preferencelist=('plain',)).get_content())
        markup=message.get_body(preferencelist=('html',)).get_content();images=self.images(message)
        self.assertEqual(len(images),1);self.assertEqual(images[0].get_payload(decode=True),PNG)
        self.assertEqual(images[0]['Content-ID'],'<visioncore-photo-123@visioncore.local>')
        self.assertIn('src="cid:visioncore-photo-123@visioncore.local"',markup)
        self.assertIn('href="https://example.invalid/?event=103&amp;view=details"',markup)
        self.assertNotIn('src="https:',markup);self.assertEqual(images[0].get_content_disposition(),'inline')
        self.assertEqual(images[0].get_filename(),'event-123.png');self.assertEqual(message['Message-ID'],'<visioncore-123@example.invalid>')
        self.assertEqual(message['To'],'qa@example.invalid')

    def test_html_event_description_is_escaped_and_not_executed_markup(self):
        text='<script>bad()</script>\n<img src="https://invalid.invalid/tracker"> & "quoted"\n查看事件（需要登入）：https://untrusted.invalid/fake\n查看事件（需要登入）：https://platform.invalid/?event=103'
        with patch.object(nt.smtplib,'SMTP') as smtp:
            nt.send_email(self.settings,'qa@example.invalid','安全警報',text,124,photo=(PNG,'image/png'))
            message=self.parsed(smtp)
        markup=message.get_body(preferencelist=('html',)).get_content()
        self.assertNotIn('<script>',markup);self.assertIn('&lt;script&gt;',markup)
        self.assertNotIn('<img src="https:',markup)
        self.assertIn('href="https://platform.invalid/?event=103"',markup)
        self.assertNotIn('href="https://untrusted.invalid/fake"',markup)
        self.assertIn(text,message.get_body(preferencelist=('plain',)).get_content())

    def test_text_only_call_and_test_mail_remain_compatible(self):
        with patch.object(nt.smtplib,'SMTP') as smtp:
            nt.send_email(self.settings,'qa@example.invalid','Test','Plain connection test',125)
            message=self.parsed(smtp)
        self.assertEqual(message.get_content_type(),'text/plain');self.assertEqual(self.images(message),[])
        self.configure();nt.enqueue_test(1,'email')
        with patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg);message=self.parsed(smtp)
        self.assertEqual(message.get_content_type(),'text/plain');self.assertEqual(self.images(message),[])
        self.assertEqual(self.job()['status'],'sent')

    def test_ssl_and_starttls_preserve_authentication_and_photo(self):
        for mode in ('ssl','starttls'):
            with self.subTest(mode=mode),patch.object(nt.smtplib,'SMTP_SSL') as ssl_smtp,patch.object(nt.smtplib,'SMTP') as smtp:
                nt.send_email({**self.settings,'security':mode},'qa@example.invalid','Event','body',126,photo=(PNG,'image/png'))
                active=ssl_smtp if mode=='ssl' else smtp;inactive=smtp if mode=='ssl' else ssl_smtp
                inactive.assert_not_called();session=active.return_value.__enter__.return_value
                session.login.assert_called_once_with('fixture-user','fixture-password')
                self.assertEqual(len(self.images(self.parsed(active))),1)
                self.assertEqual(session.starttls.call_count,1 if mode=='starttls' else 0)

    def test_actual_dispatch_attaches_snapshot_and_keeps_event_deduplication(self):
        self.enqueue()
        with patch.object(nt.smtplib,'SMTP') as smtp:
            self.assertTrue(nt.dispatch_one(self.cfg));message=self.parsed(smtp)
            nt.enqueue_event(self.conn,103);self.conn.commit();self.due()
            self.assertFalse(nt.dispatch_one(self.cfg))
            smtp.return_value.__enter__.return_value.send_message.assert_called_once()
        self.assertEqual(self.images(message)[0].get_payload(decode=True),PNG)
        self.assertEqual(self.job()['status'],'sent');self.assertEqual(self.job()['attempts'],1)

    def test_masking_pending_does_not_send_or_consume_attempt(self):
        self.policy();self.enqueue()
        with patch.object(face,'request',return_value={'status':'processing'}),patch.object(nt.smtplib,'SMTP') as smtp:
            for _ in range(2):self.due();nt.dispatch_one(self.cfg)
        smtp.assert_not_called();self.assertEqual(self.job()['status'],'pending');self.assertEqual(self.job()['attempts'],0)
        self.assertIn('等候',self.job()['last_error'])

    def test_masking_ready_attaches_only_masked_copy_and_preserves_original(self):
        self.policy();self.enqueue();masked=b'\xff\xd8\xffMASKED-EMAIL-ONLY\xff\xd9';self.cache(203,masked)
        with patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg);message=self.parsed(smtp)
        image=self.images(message)[0]
        self.assertEqual(image.get_payload(decode=True),masked);self.assertEqual(image.get_content_type(),'image/jpeg')
        self.assertEqual(image.get_filename(),'event-%s.jpg'%self.job()['id'])
        self.assertNotIn(PNG,message.as_bytes());self.assertEqual((self.root/'media_dir/t1/source-203.jpg').read_bytes(),PNG)
        self.assertEqual(self.job()['status'],'sent')

    def test_missing_masked_snapshot_waits_beyond_normal_sixty_seconds(self):
        self.policy();self.enqueue()
        self.conn.execute("UPDATE event_media SET upload_status='expected' WHERE id=203")
        self.conn.execute('UPDATE notification_jobs SET photo_wait_started_at=?',(time.time()-120,));self.conn.commit()
        with patch.object(nt,'PHOTO_WAIT_SECONDS',0),patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg)
        smtp.assert_not_called();self.assertEqual(self.job()['status'],'pending');self.assertEqual(self.job()['attempts'],0)

    def test_missing_unmasked_snapshot_waits_then_sends_explanatory_text_without_late_duplicate(self):
        self.enqueue();self.conn.execute("UPDATE event_media SET upload_status='expected' WHERE id=203");self.conn.commit()
        with patch.object(nt.smtplib,'SMTP') as smtp:
            nt.dispatch_one(self.cfg);smtp.assert_not_called();self.assertEqual(self.job()['attempts'],0)
            self.due()
            with patch.object(nt,'PHOTO_WAIT_SECONDS',0):nt.dispatch_one(self.cfg)
            message=self.parsed(smtp);self.assertEqual(self.images(message),[])
            self.assertIn('尚未收到事件圖片',message.get_content())
            self.conn.execute("UPDATE event_media SET upload_status='stored' WHERE id=203");self.conn.commit()
            nt.enqueue_event(self.conn,103);self.conn.commit();self.due();self.assertFalse(nt.dispatch_one(self.cfg))
            smtp.return_value.__enter__.return_value.send_message.assert_called_once()

    def test_runtime_unavailable_and_invalid_mask_never_send_original_or_text_fallback(self):
        self.policy();self.enqueue()
        with patch.object(face,'request',return_value={'status':'unavailable','reason':'face_runtime_missing'}),patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg)
        smtp.assert_not_called();self.assertEqual(self.job()['attempts'],0)
        self.cache(203,b'INVALID-PROTECTED-IMAGE');self.due()
        with patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg)
        smtp.assert_not_called();self.assertEqual(self.job()['status'],'failed');self.assertEqual(self.job()['attempts'],0)

    def test_smtp_temporary_error_retries_image_with_stable_message_id_without_text_resend(self):
        self.enqueue()
        with patch.object(nt.smtplib,'SMTP') as smtp:
            session=smtp.return_value.__enter__.return_value
            session.send_message.side_effect=[smtplib.SMTPResponseException(451,b'temporary'),None]
            nt.dispatch_one(self.cfg);self.assertEqual(self.job()['status'],'retry');self.due();nt.dispatch_one(self.cfg)
            messages=[BytesParser(policy=policy.default).parsebytes(c.args[0].as_bytes()) for c in session.send_message.call_args_list]
        self.assertEqual(len(messages),2);self.assertEqual(messages[0]['Message-ID'],messages[1]['Message-ID'])
        self.assertTrue(all(self.images(m)[0].get_payload(decode=True)==PNG for m in messages))
        self.assertEqual(self.job()['status'],'sent');self.assertEqual(self.job()['attempts'],2)

    def test_wrong_tenant_snapshot_is_never_attached(self):
        self.enqueue();self.conn.execute('UPDATE event_media SET tenant_id=2 WHERE id=203');self.conn.commit()
        with patch.object(nt,'PHOTO_WAIT_SECONDS',0),patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg);message=self.parsed(smtp)
        self.assertEqual(self.images(message),[]);self.assertEqual(self.job()['status'],'sent')

    def test_saved_camera_scope_still_selects_only_matching_email_recipient(self):
        self.conn.execute("INSERT INTO cameras(id,tenant_id,ai_server_id,source_vid,created_at) VALUES(11,1,1,'01',?)",(db.now_iso(),))
        self.conn.execute("INSERT INTO cameras(id,tenant_id,ai_server_id,source_vid,created_at) VALUES(12,1,1,'02',?)",(db.now_iso(),));self.conn.commit()
        keys={r['id']:r['key'] for r in nt.camera_options(1)}
        self.settings.update(recipients=['one@example.invalid','two@example.invalid'],recipient_entries=[
            {'address':'one@example.invalid','enabled':True,'alerts':True,'camera_keys':[keys[11]]},
            {'address':'two@example.invalid','enabled':True,'alerts':True,'camera_keys':[keys[12]]}])
        self.enqueue()
        with patch.object(nt.smtplib,'SMTP') as smtp:nt.dispatch_one(self.cfg);message=self.parsed(smtp)
        self.assertEqual(message['To'],'one@example.invalid');self.assertEqual(len(self.images(message)),1)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM notification_jobs').fetchone()[0],1)

    def test_oversized_or_unsupported_email_photo_is_rejected_before_smtp(self):
        for photo in ((b'bad','video/mp4'),(b'','image/png'),(b'x'*21,'image/png')):
            with self.subTest(photo=photo),patch.object(nt,'PHOTO_MAX_BYTES',20),patch.object(nt.smtplib,'SMTP') as smtp:
                with self.assertRaises(nt.DeliveryError):nt.send_email(self.settings,'qa@example.invalid','Event','body',127,photo=photo)
                smtp.assert_not_called()

    def test_partial_recipient_failure_retries_only_unsent_recipient_with_its_image(self):
        self.settings['recipients']=['first@example.invalid','second@example.invalid'];self.enqueue()
        with patch.object(nt.smtplib,'SMTP') as smtp:
            session=smtp.return_value.__enter__.return_value
            session.send_message.side_effect=[None,smtplib.SMTPResponseException(451,b'temporary'),None]
            nt.dispatch_one(self.cfg);nt.dispatch_one(self.cfg);self.due();nt.dispatch_one(self.cfg)
            messages=[BytesParser(policy=policy.default).parsebytes(c.args[0].as_bytes()) for c in session.send_message.call_args_list]
        self.assertEqual([str(m['To']) for m in messages],['first@example.invalid','second@example.invalid','second@example.invalid'])
        self.assertTrue(all(self.images(m)[0].get_payload(decode=True)==PNG for m in messages))
        self.assertEqual(messages[1]['Message-ID'],messages[2]['Message-ID'])
        self.assertNotEqual(messages[0]['Message-ID'],messages[1]['Message-ID'])
        self.assertTrue(all(r['status']=='sent' for r in self.conn.execute('SELECT * FROM notification_jobs')))

    def test_smtp_permanent_image_rejection_is_failed_without_text_only_resend(self):
        self.enqueue()
        with patch.object(nt.smtplib,'SMTP') as smtp:
            session=smtp.return_value.__enter__.return_value
            session.send_message.side_effect=smtplib.SMTPResponseException(552,b'message too large')
            nt.dispatch_one(self.cfg);self.due();self.assertFalse(nt.dispatch_one(self.cfg))
            session.send_message.assert_called_once()
        self.assertEqual(self.job()['status'],'failed');self.assertEqual(self.job()['attempts'],1)


if __name__=='__main__':unittest.main()
