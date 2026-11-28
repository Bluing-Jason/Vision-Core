import io
import json
import time
import unittest
import urllib.error
from pathlib import Path
from email.parser import BytesParser
from email.policy import default
from unittest.mock import patch

from app import notifications as nt, db
import test_notifications as fixtures


class TelegramPhotoTest(unittest.TestCase):
    setUp=fixtures.NotificationsTest.setUp
    tearDown=fixtures.NotificationsTest.tearDown
    settings=fixtures.NotificationsTest.settings
    event=fixtures.NotificationsTest.event
    jobs=fixtures.NotificationsTest.jobs
    due=fixtures.NotificationsTest.due

    def media(self, eid, kind='snapshot', tenant=1, data=b'\xff\xd8\xfftest-jpeg', key='photo.jpg'):
        Path(self.cfg['storage']['media_dir'],key).write_bytes(data)
        self.conn.execute("INSERT INTO event_media (tenant_id,event_id,ai_server_id,media_type,storage_key,"
                          "mime_type,upload_status,created_at) VALUES(?,?,1,?,?,?,'stored',?)",
                          (tenant,eid,kind,key,'image/jpeg' if kind=='snapshot' else 'video/mp4',db.now_iso()))
        self.conn.commit()

    def test_only_photo_uploaded_with_caption(self):
        self.settings()
        eid=self.event()
        self.media(eid)
        self.media(eid,'video',data=b'VIDEO_MUST_NOT_SEND',key='video.mp4')
        self.due()
        with patch.object(nt.urllib.request,'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"ok":true}'
            nt.dispatch_one(self.cfg)
            req=opener.return_value.open.call_args.args[0]
            self.assertTrue(req.full_url.endswith('/sendPhoto'))
            self.assertNotIn(b'VIDEO_MUST_NOT_SEND',req.data)
            mime=BytesParser(policy=default).parsebytes(('Content-Type: '+req.get_header('Content-type')+'\r\n\r\n').encode()+req.data)
            parts={p.get_param('name',header='content-disposition'):p for p in mime.iter_parts()}
            self.assertEqual(parts['photo'].get_payload(decode=True),b'\xff\xd8\xfftest-jpeg')
            self.assertIn('有人吸煙',parts['caption'].get_payload(decode=True).decode())
        self.assertEqual(self.jobs()[0]['status'],'sent')
        self.event(event='video')
        self.assertEqual(len(self.jobs()),1)

    def test_wait_for_late_photo_does_not_consume_attempt(self):
        self.settings()
        eid=self.event()
        self.due()
        with patch.object(nt,'PHOTO_WAIT_SECONDS',60),patch.object(nt,'send_telegram') as send:
            nt.dispatch_one(self.cfg)
            send.assert_not_called()
            self.assertEqual(self.jobs()[0]['attempts'],0)
            self.media(eid)
            self.due()
            nt.dispatch_one(self.cfg)
            self.assertIsNotNone(send.call_args.kwargs['photo'])
            self.assertEqual(self.jobs()[0]['attempts'],1)

    def test_no_photo_timeout_text_fallback_and_no_late_duplicate(self):
        self.settings()
        eid=self.event()
        self.conn.execute("UPDATE notification_jobs SET created_at='2020-01-01T00:00:00.000Z'")
        self.conn.commit()
        self.due()
        with patch.object(nt,'PHOTO_WAIT_SECONDS',60),patch.object(nt,'send_telegram') as send:
            nt.dispatch_one(self.cfg)
            self.assertIsNone(send.call_args.kwargs['photo'])
            self.assertIn('尚未收到事件圖片',send.call_args.args[3])
            self.media(eid)
            self.event(event='snap')
            self.due()
            self.assertFalse(nt.dispatch_one(self.cfg))
            send.assert_called_once()

    def test_other_tenant_picture_never_selected(self):
        self.settings()
        eid=self.event()
        self.media(eid,tenant=2)
        self.assertIsNone(nt.snapshot_info(dict(self.jobs()[0])))

    def test_oversize_and_missing_picture(self):
        self.settings()
        eid=self.event()
        self.media(eid,data=b'\xff\xd8\xff'+b'x'*100)
        info=nt.snapshot_info(dict(self.jobs()[0]))
        with patch.object(nt,'PHOTO_MAX_BYTES',20):
            photo,note=nt.load_photo(info,self.cfg)
            self.assertIsNone(photo)
            self.assertIn('大小',note)
        Path(self.cfg['storage']['media_dir'],'photo.jpg').unlink()
        self.assertIsNone(nt.load_photo(info,self.cfg)[0])
        self.assertIsNone(nt.load_photo({'storage_key':'../escape'},self.cfg)[0])

    def test_caption_limit_preserves_link(self):
        text='警報\n'+'🚨'*2000+'\n查看事件（需要登入）：https://example.com/?event=123#events'
        cap=nt.photo_caption(text)
        self.assertLessEqual(len(cap.encode('utf-16-le'))//2,1024)
        self.assertTrue(cap.endswith('https://example.com/?event=123#events'))

    def test_definitive_bad_image_falls_back_to_text(self):
        self.settings()
        d=json.loads(nt.settings_row(1,'telegram')['settings'])
        with patch.object(nt.urllib.request,'build_opener') as opener:
            response=opener.return_value.open.return_value
            response.__enter__.return_value.read.return_value=b'{"ok":true}'
            opener.return_value.open.side_effect=[urllib.error.HTTPError('hidden',400,'Bad',{},io.BytesIO(b'{"description":"Bad Request: PHOTO_INVALID_DIMENSIONS"}')),response]
            note=nt.send_telegram(d,'-123','title','description',1,photo=(b'\xff\xd8\xff','image/jpeg'))
            calls=opener.return_value.open.call_args_list
            self.assertTrue(calls[0].args[0].full_url.endswith('/sendPhoto'))
            self.assertTrue(calls[1].args[0].full_url.endswith('/sendMessage'))
            self.assertIn('文字',note)

    def test_ambiguous_timeout_does_not_send_extra_text(self):
        self.settings()
        d=json.loads(nt.settings_row(1,'telegram')['settings'])
        with patch.object(nt.urllib.request,'build_opener') as opener:
            opener.return_value.open.side_effect=TimeoutError()
            with self.assertRaises(nt.DeliveryError):
                nt.send_telegram(d,'-123','title','description',1,photo=(b'\xff\xd8\xff','image/jpeg'))
            opener.return_value.open.assert_called_once()


if __name__=='__main__':unittest.main()
