"""Durable, tenant-scoped Email / Telegram outbox. One process, one worker.

Enqueue within the event transaction; never perform network I/O on ingestion.
Secrets remain server-side. Jobs are per recipient so partial success is safe.
"""
import json
import hashlib
import html
import os
import secrets
import logging
import re
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from . import db, media as media_mod, face_privacy, event_translation, minimax
from .notification_language import link_info, note_text
from . import notification_schedule as schedule

log = logging.getLogger("aiep.notifications")
_stop = threading.Event()
_thread = None
_dispatch_lock = threading.RLock()
CHANNELS = ("email", "telegram")
MAX_ATTEMPTS = 5
PHOTO_WAIT_SECONDS = 60
PRIVACY_WAIT_SECONDS = 24 * 60 * 60
TRANSLATION_WAIT_SECONDS = 24 * 60 * 60
PHOTO_MAX_BYTES = 10_000_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS notification_settings (
 tenant_id INTEGER NOT NULL, channel TEXT NOT NULL,
 settings TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0,
 enabled_at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
 updated_at TEXT NOT NULL, PRIMARY KEY (tenant_id, channel)
);
CREATE TABLE IF NOT EXISTS notification_jobs (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 tenant_id INTEGER NOT NULL, channel TEXT NOT NULL, event_id INTEGER,
 event_key TEXT NOT NULL, recipient TEXT NOT NULL, config_version INTEGER NOT NULL,
 is_test INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
 attempts INTEGER NOT NULL DEFAULT 0, available_at REAL NOT NULL,
 last_error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, sent_at TEXT,
 photo_wait_started_at REAL, language TEXT NOT NULL DEFAULT 'zh-Hant', translation_wait_started_at REAL,
 schedule_version INTEGER NOT NULL DEFAULT 0, schedule_deadline REAL,
 schedule_override INTEGER NOT NULL DEFAULT 0, recipient_note TEXT NOT NULL DEFAULT '',
 schedule_signature TEXT NOT NULL DEFAULT '',
 UNIQUE (tenant_id, channel, event_key, recipient)
);
CREATE INDEX IF NOT EXISTS notification_jobs_due ON notification_jobs(status, available_at);
CREATE INDEX IF NOT EXISTS notification_jobs_tenant ON notification_jobs(tenant_id, id);
"""


def init():
    with db.writing() as conn:
        conn.executescript(SCHEMA)
        if 'photo_wait_started_at' not in {r['name'] for r in conn.execute('PRAGMA table_info(notification_jobs)')}:
            conn.execute('ALTER TABLE notification_jobs ADD COLUMN photo_wait_started_at REAL')
        columns = {r['name'] for r in conn.execute('PRAGMA table_info(notification_jobs)')}
        if 'language' not in columns:
            conn.execute("ALTER TABLE notification_jobs ADD COLUMN language TEXT NOT NULL DEFAULT 'zh-Hant'")
        if 'translation_wait_started_at' not in columns:
            conn.execute('ALTER TABLE notification_jobs ADD COLUMN translation_wait_started_at REAL')
        if 'schedule_version' not in columns:
            conn.execute('ALTER TABLE notification_jobs ADD COLUMN schedule_version INTEGER NOT NULL DEFAULT 0')
        if 'schedule_deadline' not in columns:
            conn.execute('ALTER TABLE notification_jobs ADD COLUMN schedule_deadline REAL')
        if 'schedule_override' not in columns:
            conn.execute('ALTER TABLE notification_jobs ADD COLUMN schedule_override INTEGER NOT NULL DEFAULT 0')
        if 'recipient_note' not in columns:
            conn.execute("ALTER TABLE notification_jobs ADD COLUMN recipient_note TEXT NOT NULL DEFAULT ''")
        if 'schedule_signature' not in columns:
            conn.execute("ALTER TABLE notification_jobs ADD COLUMN schedule_signature TEXT NOT NULL DEFAULT ''")
        conn.executescript(schedule.SCHEMA)
        # An interrupted request may already have been delivered: at-least-once.
        conn.execute("UPDATE notification_jobs SET status='retry', available_at=?,"
                     " last_error='服務重啟，待重新嘗試' WHERE status='sending'", (time.time(),))
        conn.commit()


def defaults(channel):
    common = {"enabled": False, "event_types": [], "include_synced": False}
    if channel == "email":
        return {**common, "host": "", "port": 587, "security": "starttls",
                "username": "", "password": "", "sender": "", "recipients": []}
    return {**common, "bot_token": "", "recipients": []}


def settings_row(tenant_id, channel):
    return db.get().execute("SELECT * FROM notification_settings WHERE tenant_id=? AND channel=?",
                            (tenant_id, channel)).fetchone()


def public_settings(tenant_id, channel):
    row = settings_row(tenant_id, channel)
    d = defaults(channel) if row is None else json.loads(row["settings"])
    secret = "password" if channel == "email" else "bot_token"
    d[secret + "_configured"] = bool(d.pop(secret, ""))
    d["version"] = row["version"] if row else 0
    return d


def _text(value, maxlen=250):
    if not isinstance(value, str) or len(value) > maxlen or any(ord(c) < 32 for c in value):
        raise ValueError("文字欄位格式不正確或過長")
    return value.strip()


def validate(channel, body, previous):
    if channel not in CHANNELS or not isinstance(body, dict):
        raise ValueError("不支援的通知通道或設定格式")
    d = defaults(channel)
    for k in d:
        if k in body:
            d[k] = body[k]
        elif k in previous:
            d[k] = previous[k]
    for k in ("enabled", "include_synced"):
        if not isinstance(d[k], bool):
            raise ValueError("啟用選項必須為是或否")
    types = d["event_types"]
    if not isinstance(types, list) or len(types) > 100:
        raise ValueError("事件類型最多 100 項")
    d["event_types"] = list(dict.fromkeys(filter(None, (_text(x, 120) for x in types))))
    recipients = d["recipients"]
    if not isinstance(recipients, list) or len(recipients) > 20:
        raise ValueError("收件人最多 20 個")
    d["recipients"] = list(dict.fromkeys(filter(None, (_text(x) for x in recipients))))
    entries = body.get("recipient_entries")
    if entries is None:
        # Preserve preferences for retained recipients from legacy clients.
        old_entries = {r["address"]: r for r in previous.get("recipient_entries", [])}
        entries = [old_entries.get(a, {"address": a, "enabled": True, "alerts": True})
                   for a in d["recipients"]]
    if not isinstance(entries, list) or len(entries) > 20:
        raise ValueError("收件人最多 20 個")
    normalized = []
    seen = set()
    old_entries = {r['address'].casefold(): r for r in previous.get('recipient_entries', [])}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("收件人設定格式不正確")
        address = _text(entry.get("address", ""))
        enabled, alerts = entry.get("enabled", True), entry.get("alerts", True)
        if not address or not isinstance(enabled, bool) or not isinstance(alerts, bool):
            raise ValueError("收件人及啟用選項格式不正確")
        key = address.casefold() if channel == "email" or address.startswith("@") else address
        if key in seen:
            raise ValueError("收件人不可重複")
        seen.add(key)
        recipient = {"address": address, "enabled": enabled, "alerts": alerts}
        language = entry.get('language', old_entries.get(address.casefold(), {}).get('language', 'zh-Hant'))
        if language not in ('zh-Hant', 'en'):
            raise ValueError('通知語言須為繁體中文或 English')
        recipient['language'] = language
        old_entry=old_entries.get(address.casefold(),{})
        note=_text(entry.get('note',old_entry.get('note','')),120)
        if note:recipient['note']=note
        custom=entry.get('schedule',old_entry.get('schedule'))
        if custom is not None:
            if not isinstance(custom,dict) or set(custom)-{'enabled','timezone','slots'}:
                raise ValueError('收件人通知時段格式不正確')
            recipient['schedule']=schedule.validate({**custom,'version':0})
        # An older client that only edits recipient switches must not silently
        # widen a saved camera restriction. Explicit null restores all cameras.
        camera_keys = entry.get('camera_keys', old_entries.get(address.casefold(), {}).get('camera_keys'))
        if camera_keys is not None:
            if not isinstance(camera_keys, list) or not 1 <= len(camera_keys) <= 200 or any(
                    not isinstance(k, str) or not re.fullmatch(r'[1-9][0-9]{0,18}:[0-9a-f]{24}', k) for k in camera_keys):
                raise ValueError('請選擇 1 至 200 個有效的鏡頭通道，或選擇全部通道')
            recipient['camera_keys'] = sorted(set(camera_keys))
        normalized.append(recipient)
    d["recipient_entries"] = normalized
    d["recipients"] = [r["address"] for r in normalized]
    secret = "password" if channel == "email" else "bot_token"
    # Omitted / blank retains the saved secret; an explicit flag clears it.
    v = body.get(secret)
    d[secret] = previous.get(secret, "") if v in (None, "") else _text(v, 500)
    if body.get("clear_secret") is True:
        d[secret] = ""
    if channel == "email":
        for k in ("host", "username", "sender"):
            d[k] = _text(d[k])
        if d["host"] and not re.fullmatch(r"[a-zA-Z0-9_.:-]+", d["host"]):
            raise ValueError("SMTP 主機只填主機名稱或 IP，不要填網址")
        if isinstance(d["port"], bool) or not isinstance(d["port"], int) or not 1 <= d["port"] <= 65535:
            raise ValueError("SMTP 連接埠須介乎 1–65535")
        if d["security"] not in ("starttls", "ssl"):
            raise ValueError("請選擇 STARTTLS 或 SSL/TLS")
        for addr in d["recipients"] + ([d["sender"]] if d["sender"] else []):
            if not re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+", addr):
                raise ValueError("請填寫有效的電郵地址（不含顯示名稱）")
    else:
        if d["bot_token"] and not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", d["bot_token"]):
            raise ValueError("Telegram Bot Token 格式不正確")
        for target in d["recipients"]:
            if not re.fullmatch(r"-?[0-9]+|@[A-Za-z][A-Za-z0-9_]{4,}", target):
                raise ValueError("Telegram 請填 Chat ID 或 @頻道名稱")
    if d["enabled"]:
        check_ready(channel, d)
    return d


def _camera_key(row):
    # Bind to the actual source and creation time, not a mutable display name or
    # a reusable SQLite integer ID. Deleting/recreating a channel cannot reroute
    # its previous recipients to a different camera that reuses the same ID.
    identity = [row[k] for k in ('tenant_id','id','ai_server_id','source_vid','created_at','server_created_at')]
    return str(row['id']) + ':' + hashlib.sha256(db.jdump(identity).encode('utf-8')).hexdigest()[:24]


def camera_options(tenant_id, conn=None):
    conn = conn or db.get()
    rows = conn.execute('SELECT c.*,s.name AS server_name,s.created_at AS server_created_at FROM cameras c'
                        ' JOIN ai_servers s ON s.id=c.ai_server_id AND s.tenant_id=c.tenant_id'
                        ' WHERE c.tenant_id=? ORDER BY s.name,c.source_vid,c.id',(tenant_id,)).fetchall()
    return [{'key':_camera_key(r), 'id':r['id'], 'ai_server_id':r['ai_server_id'],
             'source_vid':r['source_vid'], 'name':r['display_name'] or r['source_name'] or r['source_vid'],
             'server_name':r['server_name']} for r in rows]


def _event_camera_key(event, conn):
    if event['source_vid'] is not None:
        where, identity = 'c.source_vid=?', event['source_vid']
    else:
        where, identity = 'c.id=?', event['camera_id']
    row = conn.execute('SELECT c.*,s.created_at AS server_created_at FROM cameras c'
                       ' JOIN ai_servers s ON s.id=c.ai_server_id AND s.tenant_id=c.tenant_id'
                       ' WHERE c.tenant_id=? AND c.ai_server_id=? AND '+where,
                       (event['tenant_id'],event['ai_server_id'],identity)).fetchone()
    return _camera_key(row) if row else None


def active_recipients(d, event=None, conn=None):
    """Legacy lists remain active; row preferences apply to new settings."""
    entries = d.get("recipient_entries")
    if entries is None:
        return d["recipients"]
    camera_key = _event_camera_key(event, conn or db.get()) if event is not None and any(r.get('camera_keys') is not None for r in entries) else None
    return [r["address"] for r in entries if r["enabled"] and r["alerts"] and
            (event is None or r.get('camera_keys') is None or camera_key in r['camera_keys'])]


def recipient_language(d, recipient):
    return next((r.get('language', 'zh-Hant') for r in d.get('recipient_entries', [])
                 if r['address'] == recipient), 'zh-Hant')


def recipient_entry(d,recipient):
    return next((r for r in d.get('recipient_entries',[]) if r['address']==recipient),{'address':recipient})


def check_ready(channel, d):
    if not d["recipients"]:
        raise ValueError("請先設定收件人")
    if channel == "email" and (not d["host"] or not d["sender"]):
        raise ValueError("請先設定 SMTP 主機及寄件地址")
    if channel == "telegram" and not d["bot_token"]:
        raise ValueError("請先設定 Telegram Bot Token")


def save_settings(tenant_id, channel, body, expected_version):
    # Serializes saving against dispatch; once save returns, old jobs cannot start.
    with _dispatch_lock, db.writing() as conn:
        old = settings_row(tenant_id, channel)
        version = old["version"] if old else 0
        if version != expected_version:
            raise RuntimeError("設定已被其他人修改，請重新載入")
        d = validate(channel, body, json.loads(old["settings"]) if old else {})
        selected = {k for r in d['recipient_entries'] for k in r.get('camera_keys', [])}
        if selected and not selected.issubset({c['key'] for c in camera_options(tenant_id, conn)}):
            raise ValueError('鏡頭通道不存在、已更換或不屬於此客戶，請重新選擇')
        ts = db.now_iso()
        conn.execute("INSERT INTO notification_settings VALUES (?,?,?,?,?,?,?)"
                     " ON CONFLICT(tenant_id,channel) DO UPDATE SET settings=excluded.settings,"
                     " enabled=excluded.enabled,enabled_at=excluded.enabled_at,"
                     " version=excluded.version,updated_at=excluded.updated_at",
                     (tenant_id, channel, db.jdump(d), int(d["enabled"]), ts, version + 1, ts))
        conn.execute("UPDATE notification_jobs SET status='cancelled', updated_at=?,"
                     " last_error='設定已更改，取消舊設定的待發通知'"
                     " WHERE tenant_id=? AND channel=? AND status IN ('pending','retry')",
                     (ts, tenant_id, channel))
        conn.commit()
    return public_settings(tenant_id, channel)


def save_schedule(tenant_id,body):
    with _dispatch_lock,db.writing() as conn:
        try:
            result=schedule.save(conn,tenant_id,body)
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise


def enqueue_event(conn, event_id):
    """Caller owns transaction and write lock. Each source event / recipient once."""
    e = conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if not e:
        return
    rows = conn.execute("SELECT * FROM notification_settings WHERE tenant_id=? AND enabled=1",
                        (e["tenant_id"],)).fetchall()
    for row in rows:
        d = json.loads(row["settings"])
        if e["created_at"] < row["enabled_at"]:
            continue
        if e["origin_site_key"] and not d["include_synced"]:
            continue
        if d["event_types"] and not set(d["event_types"]).intersection(db.jload(e["event_types"], [])):
            continue
        for recipient in active_recipients(d, e, conn):
            entry=recipient_entry(d,recipient)
            admission=schedule.recipient_admission(conn,e,row,entry)
            if admission is None:continue
            ts = db.now_iso()
            conn.execute("INSERT OR IGNORE INTO notification_jobs"
                         " (tenant_id,channel,event_id,event_key,recipient,config_version,available_at,"
                         " created_at,updated_at,language,schedule_version,schedule_deadline,schedule_override,recipient_note,schedule_signature) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (e["tenant_id"], row["channel"], e["id"], event_key(e), recipient,
                          row["version"], time.time() + 10, ts, ts, recipient_language(d, recipient),admission['version'],admission['deadline'],int(entry.get('schedule') is not None),entry.get('note',''),schedule.signature(entry.get('schedule'))))


def event_key(e):
    return db.jdump([e["ai_server_id"], e["source_uuid"]])


def enqueue_test(tenant_id, channel):
    import secrets
    with _dispatch_lock, db.writing() as conn:
        policy=schedule.public(conn,tenant_id)
        row = settings_row(tenant_id, channel)
        if row is None:
            raise ValueError("請先儲存通知設定")
        d = json.loads(row["settings"])
        check_ready(channel, d)
        if not active_recipients(d):
            raise ValueError("請先啟用至少一位警報收件人")
        # Explicit test works with automatic notifications disabled; rate limited.
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        recent = conn.execute("SELECT 1 FROM notification_jobs WHERE tenant_id=? AND channel=?"
                              " AND is_test=1 AND created_at>? LIMIT 1",
                              (tenant_id, channel, cutoff)).fetchone()
        if recent:
            raise ValueError("請等候 30 秒再發送測試通知")
        eligible=[]
        for recipient in active_recipients(d):
            entry=recipient_entry(d,recipient)
            deadline=schedule.window(entry.get('schedule') or policy,schedule.now())
            if deadline is not False:eligible.append((recipient,entry,deadline))
        if not eligible:raise ValueError('所有收件人目前均不在通知時段內；未發送測試通知')
        key = "test:" + secrets.token_hex(16)
        for recipient,entry,deadline in eligible:
            ts = db.now_iso()
            conn.execute("INSERT INTO notification_jobs (tenant_id,channel,event_key,recipient,"
                         " config_version,is_test,available_at,created_at,updated_at,language,schedule_version,schedule_deadline,schedule_override,recipient_note,schedule_signature)"
                         " VALUES (?,?,?,?,?,1,?,?,?,?,?,?,?,?,?)",
                         (tenant_id, channel, key, recipient, row["version"], time.time(), ts, ts, recipient_language(d, recipient),policy['version'],deadline,int(entry.get('schedule') is not None),entry.get('note',''),schedule.signature(entry.get('schedule'))))
        conn.commit()


class DeliveryError(Exception):
    def __init__(self, message, retryable=True, retry_after=None):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


class PhotoPending(Exception):
    """Local preparation has not sent anything and must not consume an attempt."""
    def __init__(self, message, delay=5):
        super().__init__(message)
        self.delay = max(2, min(300, delay))


class TranslationPending(PhotoPending):
    """Wait without consuming an external delivery attempt or sending Chinese."""


def send_email(d, target, title, text, job_id, photo=None):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = d["sender"], target, title
    # Stable across retries. SMTP cannot guarantee exactly-once delivery.
    msg["Message-ID"] = "<visioncore-%s@%s>" % (job_id, d["sender"].split("@")[-1])
    msg.set_content(text)
    if photo:
        blob, mime = photo
        if not blob or len(blob) > PHOTO_MAX_BYTES or mime not in ('image/jpeg','image/png'):
            raise DeliveryError('Email 圖片格式或大小不合，未發送郵件', False)
        cid = 'visioncore-photo-%s@visioncore.local' % job_id
        content = html.escape(text).replace('\n','<br>\n')
        link = link_info(text)
        if link:
            # The final marker is the platform-generated link. A device's
            # untrusted description must not replace the event action URL.
            url = html.escape(link.group('url'), quote=True)
            content += '<p><a href="%s">%s</a></p>' % (url,html.escape(link.group('label')))
        msg.add_alternative('<html><body><div style="font-family:Arial,sans-serif;line-height:1.6">'
                            + content + '<p><img src="cid:' + cid + '" alt="Event image" '
                            'style="max-width:100%;height:auto"></p></div></body></html>',subtype='html')
        msg.get_payload()[-1].add_related(blob,maintype='image',subtype=mime.split('/')[1],
                                        cid='<'+cid+'>',filename='event-%s.%s' % (job_id,'jpg' if mime=='image/jpeg' else 'png'),
                                        disposition='inline')
    ctx = ssl.create_default_context()
    try:
        cls = smtplib.SMTP_SSL if d["security"] == "ssl" else smtplib.SMTP
        kwargs = {"timeout": 15}
        if d["security"] == "ssl":
            kwargs["context"] = ctx
        with cls(d["host"], d["port"], **kwargs) as smtp:
            if d["security"] == "starttls":
                smtp.ehlo()
                smtp.starttls(context=ctx)
                smtp.ehlo()
            if d["username"]:
                smtp.login(d["username"], d["password"])
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise DeliveryError("SMTP 認證失敗，請檢查帳號及應用程式密碼", False) from None
    except smtplib.SMTPRecipientsRefused as exc:
        codes = [v[0] for v in exc.recipients.values()]
        raise DeliveryError("SMTP 拒絕收件地址", any(400 <= c < 500 for c in codes)) from None
    except smtplib.SMTPResponseException as exc:
        raise DeliveryError("SMTP 回應錯誤（%s）" % exc.smtp_code,
                            400 <= exc.smtp_code < 500) from None
    except ssl.SSLError:
        raise DeliveryError("SMTP TLS 憑證或加密連線失敗", False) from None
    except smtplib.SMTPNotSupportedError:
        raise DeliveryError("SMTP 不支援所選加密或認證方式", False) from None
    except (OSError, smtplib.SMTPException):
        raise DeliveryError("SMTP 連線失敗或逾時，請檢查主機、連接埠及網絡") from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _utf16_clip(text, limit):
    return text.encode("utf-16-le")[:max(0, limit)*2].decode("utf-16-le", "ignore")


def photo_caption(text):
    link = link_info(text)
    head, suffix = (text[:link.start()], text[link.start():]) if link else (text, '')
    units = len(suffix.encode("utf-16-le")) // 2
    if link and units < 500:
        return _utf16_clip(head, 1000 - units - 2) + "\n…" + suffix if len(text.encode("utf-16-le")) > 2000 else text
    return _utf16_clip(text, 1000)


def snapshot_info(job):
    return db.get().execute("SELECT * FROM event_media"
                            " WHERE tenant_id=? AND event_id=? AND media_type='snapshot'"
                            " AND upload_status='stored' AND mime_type IN ('image/jpeg','image/png')"
                            " AND storage_key<>'' ORDER BY id LIMIT 1",
                            (job["tenant_id"], job["event_id"])).fetchone()


def load_photo(info, cfg):
    if info is None:
        return None, "尚未收到事件圖片，先發送文字通知"
    private = "tenant_id" in info.keys() and face_privacy.enabled(info)
    def unavailable(note):
        if private:
            raise DeliveryError("遮臉圖片無法傳送，未發送通知；請檢查圖片後重試", False)
        return None, note
    try:
        root = os.path.realpath(cfg["storage"]["media_dir"])
        if private:
            # Poll the persistent face job without blocking other recipients or
            # channels. Local failures may retry only after the face cooldown.
            state = face_privacy.request(db.get(), info, cfg, retry_failed=True)
            if state['status'] != 'ready':
                if state['status'] == 'failed':
                    raise PhotoPending("人臉馬賽克失敗，等候重試；尚未發送通知", state.get('retry_after_seconds', 300))
                if state['status'] == 'unavailable':
                    raise PhotoPending("遮臉服務或圖片尚未就緒，通知暫緩發送", 30)
                raise PhotoPending("等候人臉馬賽克完成，尚未發送通知")
            path = face_privacy.ready_path(db.get(), info, cfg)
            if not path:
                raise PhotoPending("等候人臉馬賽克完成，尚未發送通知")
            path = os.path.realpath(path)
        else:
            path = os.path.realpath(media_mod.abs_path(root, info["storage_key"]))
        if not path.startswith(root + os.sep):
            return unavailable("事件圖片路徑無效，改發文字通知")
        with open(path, "rb") as fh:
            blob = fh.read(PHOTO_MAX_BYTES + 1)
        if len(blob) > PHOTO_MAX_BYTES:
            return unavailable("事件圖片超過上傳大小限制，改發文字通知")
        mime = media_mod.sniff_mime(blob[:64])
        if mime not in ("image/jpeg", "image/png"):
            return unavailable("事件圖片格式無效，改發文字通知")
        return (blob, mime), None
    except (OSError, ValueError):
        return unavailable("事件圖片無法讀取，改發文字通知")


def send_telegram(d, target, title, text, job_id, photo=None, allow_text_fallback=True):
    method = "sendPhoto" if photo else "sendMessage"
    if photo:
        blob, mime = photo
        boundary = "VisionCore" + secrets.token_hex(16)
        body = bytearray()
        for key, value in (("chat_id", target), ("caption", photo_caption(text))):
            body.extend(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" %
                         (boundary, key, value)).encode("utf-8"))
        ext = "jpg" if mime == "image/jpeg" else "png"
        body.extend(("--%s\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"event.%s\"\r\n"
                     "Content-Type: %s\r\n\r\n" % (boundary, ext, mime)).encode())
        body.extend(blob)
        body.extend(("\r\n--%s--\r\n" % boundary).encode())
        body = bytes(body)
        content_type = "multipart/form-data; boundary=" + boundary
    else:
        body = json.dumps({"chat_id": target, "text": _utf16_clip(text, 3900),
                           "link_preview_options": {"is_disabled": True}}).encode("utf-8")
        content_type = "application/json"
    req = urllib.request.Request("https://api.telegram.org/bot" + d["bot_token"] + "/" + method,
                                 data=body, headers={"Content-Type": content_type})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=15) as resp:
            res = json.loads(resp.read(65536))
    except urllib.error.HTTPError as exc:
        # Only a definitive image-format rejection falls back to text.
        # Timeouts / 5xx retry the photo, never send text after ambiguous delivery.
        if photo and allow_text_fallback and exc.code == 400:
            try:
                detail = str(json.loads(exc.read(65536)).get("description", "")).upper()
            except (ValueError, AttributeError):
                detail = ""
            if any(x in detail for x in ("PHOTO_INVALID", "IMAGE_PROCESS_FAILED", "PHOTO_EXT_INVALID",
                                         "PHOTO_SAVE_FILE_INVALID", "PHOTO_CONTENT_TYPE_INVALID")):
                link = link_info(text)
                language = 'en' if link and link.group('label') == 'View event (sign-in required)' else 'zh-Hant'
                send_telegram(d, target, title, text + '\n' + note_text('圖片未能傳送，請在平台查看。', language), job_id)
                return "Telegram 無法處理圖片，已改發文字通知"
        retry_after = None
        if exc.code == 429:
            try:
                retry_after = int(json.loads(exc.read(65536)).get("parameters", {}).get("retry_after", 60))
            except (ValueError, TypeError, AttributeError):
                retry_after = 60
        raise DeliveryError("Telegram 回應錯誤（%s）；請檢查 Bot、Chat ID 及群組權限" % exc.code,
                            exc.code == 429 or exc.code >= 500, retry_after) from None
    except (OSError, urllib.error.URLError, ValueError):
        # Never log exception strings: urllib errors can contain the Bot Token.
        raise DeliveryError("Telegram 連線失敗或逾時") from None
    if not isinstance(res, dict) or res.get("ok") is not True:
        code = res.get("error_code", 500) if isinstance(res, dict) else 500
        raise DeliveryError("Telegram 未確認接收（%s）" % code,
                            code == 429 or (isinstance(code, int) and code >= 500))


def message(job, cfg):
    language = job['language'] if 'language' in job.keys() else 'zh-Hant'
    english = language == 'en'
    if job["is_test"]:
        if english:
            return 'VisionCore test notification', 'VisionCore test notification\nNotification channel connected successfully.\nTime: ' + db.now_iso()
        return "VisionCore 測試通知", "VisionCore 測試通知\n通知通道已成功連接。\n時間：" + db.now_iso()
    e = db.get().execute("SELECT e.*, c.display_name AS camera_label, s.name AS site_label,"
                         " s.timezone AS site_timezone, a.name AS server_label FROM events e"
                         " LEFT JOIN cameras c ON c.id=e.camera_id LEFT JOIN sites s ON s.id=e.site_id"
                         " LEFT JOIN ai_servers a ON a.id=e.ai_server_id"
                         " WHERE e.id=? AND e.tenant_id=?", (job["event_id"], job["tenant_id"])).fetchone()
    if e is None or event_key(e) != job["event_key"] or e["review_status"] == "false_alarm":
        return None
    names = db.jload(e['event_types'], [])
    description = e['description'] or ''
    if english:
        analysis = minimax.brief(db.get(), e['id'], e['tenant_id'])
        saved_description = analysis['en'] if analysis and analysis['status'] == 'ready' else None
        view = event_translation.brief(db.get(), e)
        if (saved_description is None and view['status'] not in ('ready', 'original')) or any(event_translation._has_cjk(x) for x in view['event_types']):
            view = event_translation.request(db.get(), e)
            if view['status'] == 'unavailable':
                raise TranslationPending('英文翻譯服務尚未就緒，通知暫緩發送', 30)
            if view['status'] == 'failed':
                raise TranslationPending('英文翻譯失敗，通知尚未發送；請重試事件翻譯', max(30, view.get('retry_after_seconds', 300)))
            if view['status'] not in ('ready', 'original'):
                raise TranslationPending('等候英文翻譯完成，通知尚未發送', 5)
        names = view['event_types']
        description = saved_description if saved_description is not None else view['description']
        if any(event_translation._has_cjk(x) for x in names) or event_translation._has_cjk(description):
            raise DeliveryError('英文翻譯不完整，未發送通知；請檢查事件翻譯', False)
    types = (', ' if english else '、').join(names) or ('AI event' if english else 'AI 事件')
    title = (("VisionCore alert: " if english else "VisionCore 警報：") + types).replace("\r", " ").replace("\n", " ")[:180]
    timestamp = e["event_time"] or ('Not provided' if english else "未提供")
    try:
        tz = e["site_timezone"] or "Asia/Hong_Kong"
        timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(
            ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M:%S") + " (" + tz + ")"
    except (ValueError, KeyError):
        pass
    template = '%s\nEvent ID: %s\nTime: %s\nSite: %s\nDevice: %s\nCamera: %s\nDescription: %s' if english else "%s\n事件編號：%s\n時間：%s\n場地：%s\n設備：%s\n鏡頭：%s\n描述：%s"
    missing = 'Not configured' if english else '未設定'
    text = template % (title, e['id'], timestamp, e['site_label'] or missing,
                      e['server_label'] or missing, e['camera_label'] or e['camera_name'] or missing,
                      (description or ('No analysis description provided' if english else '尚未提供分析描述'))[:2000])
    base = cfg["server"]["base_url"].rstrip("/")
    text += ('\nView event (sign-in required): %s/?event=%s#events' if english else "\n查看事件（需要登入）：%s/?event=%s#events") % (base, e['id'])
    return title, text


def dispatch_one(cfg):
    with _dispatch_lock:
        with db.writing() as conn:
            row = conn.execute("SELECT j.* FROM notification_jobs j JOIN tenants t ON t.id=j.tenant_id"
                               " WHERE j.status IN ('pending','retry') AND j.available_at<=?"
                               " AND t.status='active' ORDER BY j.available_at,j.id LIMIT 1",
                               (time.time(),)).fetchone()
            if row is None:
                return False
            job = dict(row)
            reason=schedule.job_reason(conn,job)
            if reason:
                _finish(conn,job,'cancelled',reason)
                return True
            if job["attempts"] >= MAX_ATTEMPTS:
                _finish(conn, job, "failed", "已達自動重試上限；可手動重試")
                return True
            config = settings_row(job["tenant_id"], job["channel"])
            if config is None or config["version"] != job["config_version"] or (
                    not job["is_test"] and not config["enabled"]):
                _finish(conn, job, "cancelled", "通知設定已停用或更改")
                return True
            d = json.loads(config["settings"])
            if not job['is_test']:
                event = conn.execute('SELECT * FROM events WHERE id=? AND tenant_id=?',(job['event_id'],job['tenant_id'])).fetchone()
                if event is None or event_key(event) != job['event_key'] or event['review_status'] == 'false_alarm':
                    _finish(conn, job, 'cancelled', '事件已刪除或標記為誤報')
                    return True
                if event is None or job['recipient'] not in active_recipients(d, event, conn):
                    _finish(conn, job, 'cancelled', '事件不符合收件人的鏡頭通道設定')
                    return True
            info = None
            private = False
            if job["channel"] in CHANNELS and not job["is_test"]:
                info = snapshot_info(job)
                private = face_privacy.event_policy(job['event_id'], job['tenant_id'], conn)['image_enabled']
                created = datetime.fromisoformat(job["created_at"].replace("Z", "+00:00")).timestamp()
                if info is None and private:
                    _defer_photo(conn, job, created, '等候事件圖片及人臉馬賽克，尚未發送通知', 5)
                    return True
                if info is None and time.time() < created + PHOTO_WAIT_SECONDS:
                    conn.execute("UPDATE notification_jobs SET available_at=?,last_error=?,updated_at=? WHERE id=?",
                                 (min(time.time()+2, created+PHOTO_WAIT_SECONDS), "等候事件圖片（最多 60 秒）",
                                  db.now_iso(), job["id"]))
                    conn.commit()
                    return True
        # Translation preparation may enqueue work. Do this outside a write
        # transaction, after validating the tenant/event/recipient scope.
        try:
            content = message(job, cfg)
        except TranslationPending as waiting:
            with db.writing() as conn:
                started = job.get('translation_wait_started_at')
                if started is None:
                    started = datetime.fromisoformat(job['created_at'].replace('Z', '+00:00')).timestamp()
                if time.time() >= started + TRANSLATION_WAIT_SECONDS:
                    _finish(conn, job, 'failed', '等候英文翻譯超過 24 小時，未發送通知；可手動重試')
                else:
                    conn.execute('UPDATE notification_jobs SET available_at=?,last_error=?,translation_wait_started_at=?,updated_at=? WHERE id=?',
                                 (time.time()+waiting.delay, str(waiting), started, db.now_iso(), job['id']))
                    conn.commit()
            return True
        except Exception as exc:
            error = str(exc) if isinstance(exc, DeliveryError) else '事件內容無法產生通知，請檢查事件資料'
            with db.writing() as conn:_finish(conn, job, 'failed', error)
            return True
        if content is None:
            with db.writing() as conn:_finish(conn, job, 'cancelled', '事件已刪除或標記為誤報')
            return True
        # File reads and face preparation run outside the SQLite write lock.
        photo, note = None, None
        if job['channel'] in CHANNELS and not job['is_test']:
            try:
                photo, note = load_photo(info, cfg)
            except PhotoPending as waiting:
                with db.writing() as conn:
                    _defer_photo(conn, job, created, str(waiting), waiting.delay)
                return True
            except Exception as exc:
                error = str(exc) if isinstance(exc, DeliveryError) else '圖片準備失敗，未發送通知；可手動重試'
                with db.writing() as conn:_finish(conn, job, 'failed', error)
                return True
        with db.writing() as conn:
            reason=schedule.job_reason(conn,job)
            if reason:
                _finish(conn,job,'cancelled',reason)
                return True
            conn.execute("UPDATE notification_jobs SET status='sending', attempts=attempts+1,"
                         " updated_at=? WHERE id=?", (db.now_iso(), job["id"]))
            conn.commit()
        # No SQLite write lock or transaction during network I/O.
        try:
            title, text = content
            if note:
                text += '\n' + note_text(note, job['language']) + ('.' if job['language'] == 'en' else '。')
            if job["channel"] == "email":
                send_email(d, job["recipient"], title, text, job["id"], photo=photo)
            elif job["is_test"]:
                send_telegram(d, job["recipient"], *content, job["id"])
            else:
                result = send_telegram(d, job["recipient"], title, text, job["id"], photo=photo,
                                       allow_text_fallback=not private)
                if isinstance(result, str):
                    note = result
        except Exception as exc:
            err = exc if isinstance(exc, DeliveryError) else DeliveryError("通知處理失敗，請檢查設定")
            attempts = job["attempts"] + 1
            retry = err.retryable and attempts < MAX_ATTEMPTS
            delay = max(30 * (2 ** (attempts - 1)), err.retry_after or 0)
            with db.writing() as conn:
                conn.execute("UPDATE notification_jobs SET status=?,last_error=?,available_at=?,"
                             " updated_at=? WHERE id=?",
                             ("retry" if retry else "failed", str(err), time.time() + delay,
                              db.now_iso(), job["id"]))
                conn.commit()
        else:
            with db.writing() as conn:
                _finish(conn, job, "sent", note)
        return True


def _defer_photo(conn, job, created, note, delay):
    started = job.get('photo_wait_started_at')
    if started is None:started = created
    if time.time() >= started + PRIVACY_WAIT_SECONDS:
        _finish(conn, job, 'failed', '等候遮臉圖片超過 24 小時，未發送通知；可手動重試')
    else:
        conn.execute("UPDATE notification_jobs SET available_at=?,last_error=?,updated_at=?,photo_wait_started_at=? WHERE id=?",
                     (time.time()+delay, note, db.now_iso(), started, job['id']))
        conn.commit()


def _finish(conn, job, status, error):
    ts = db.now_iso()
    conn.execute("UPDATE notification_jobs SET status=?,last_error=?,updated_at=?,sent_at=? WHERE id=?",
                 (status, error, ts, ts if status == "sent" else None, job["id"]))
    conn.commit()


def retry_job(tenant_id, job_id):
    with _dispatch_lock, db.writing() as conn:
        job = conn.execute("SELECT * FROM notification_jobs WHERE id=? AND tenant_id=?",
                           (job_id, tenant_id)).fetchone()
        if not job or job["status"] != "failed":
            raise ValueError("只可重試發送失敗的通知")
        reason=schedule.job_reason(conn,job)
        if reason:raise ValueError(reason)
        row = settings_row(tenant_id, job["channel"])
        if row is None or (not job["is_test"] and not row["enabled"]):
            raise ValueError("通知已停用；請先啟用或發送新的測試通知")
        if job["recipient"] not in active_recipients(json.loads(row["settings"])):
            raise ValueError("原收件人已從設定移除，不會重發")
        if not job['is_test']:
            event = conn.execute('SELECT * FROM events WHERE id=? AND tenant_id=?',(job['event_id'],tenant_id)).fetchone()
            if event is None or job['recipient'] not in active_recipients(json.loads(row['settings']), event, conn):
                raise ValueError('原事件已不符合收件人的鏡頭通道設定，不會重發')
        conn.execute("UPDATE notification_jobs SET status='retry',attempts=0,last_error=NULL,"
                     " config_version=?,available_at=?,photo_wait_started_at=?,translation_wait_started_at=?,updated_at=? WHERE id=?",
                     (row["version"], time.time(), time.time(), time.time(), db.now_iso(), job_id))
        conn.commit()


def start(cfg):
    global _thread
    _stop.clear()
    def loop():
        while not _stop.is_set():
            try:
                busy = dispatch_one(cfg)
            except Exception:
                log.error("通知工作暫停一輪；請檢查資料庫")
                busy = False
            _stop.wait(0.1 if busy else 2)
    _thread = threading.Thread(target=loop, name="notifications", daemon=True)
    _thread.start()


def stop():
    _stop.set()
    if _thread:
        _thread.join(timeout=17)
