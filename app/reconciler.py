"""背景對帳工作。

處理三件靠推送本身無法完成的事：
  1. Keepalive 停了要判離線（協議 30 秒一次，逾時即離線）
  2. 事件過了指定時間仍缺媒體 → incomplete
  3. 收到但配對不到事件的檔案 → orphan
另外做接收日誌與媒體保存期限的清理。
"""
import os
import time
import logging
import threading
from datetime import datetime, timedelta, timezone

from . import db, bus, media as media_mod, video_playback, face_privacy

log = logging.getLogger("aiep.reconciler")
_stop = threading.Event()


def start(cfg):
    t = threading.Thread(target=_loop, args=(cfg,), name="reconciler", daemon=True)
    t.start()
    return t


def stop():
    _stop.set()


def _loop(cfg):
    tick = 0
    while not _stop.wait(20):
        tick += 1
        try:
            with db.write_lock:
                check_offline(cfg["ingest"]["offline_after_seconds"])
                mark_incomplete(cfg["ingest"]["event_incomplete_after_seconds"])
                mark_orphans(cfg["ingest"]["media_orphan_after_hours"])
                if tick % 90 == 0:                   # 約每 30 分鐘
                    purge_raw_log(cfg["ingest"]["raw_log_retention_days"])
                    purge_expired_media(cfg["storage"]["media_dir"], cfg)
                    purge_sessions()
        except Exception:
            log.exception("對帳工作出錯")


def _cutoff(seconds):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")


def check_offline(offline_after_seconds):
    conn = db.get()
    cut = _cutoff(offline_after_seconds)
    rows = conn.execute(
        "SELECT id, tenant_id, name, last_keepalive_at FROM ai_servers"
        " WHERE status='online' AND (last_keepalive_at IS NULL OR last_keepalive_at < ?)",
        (cut,)).fetchall()
    ts = db.now_iso()
    for r in rows:
        conn.execute("UPDATE ai_servers SET status='offline' WHERE id=?", (r["id"],))
        conn.execute("INSERT INTO device_status_log (ai_server_id, status, note, changed_at)"
                     " VALUES (?,?,?,?)",
                     (r["id"], "offline", "超過 %d 秒未收到 keepalive" % offline_after_seconds, ts))
        bus.publish("device.offline", r["tenant_id"],
                    {"ai_server_id": r["id"], "name": r["name"],
                     "last_keepalive_at": r["last_keepalive_at"], "at": ts})
        log.warning("AI Server #%s (%s) 離線", r["id"], r["name"])
    conn.commit()


def mark_incomplete(after_seconds):
    """逾時結算。

    incomplete 只代表「原廠通報了媒體路徑但檔案始終沒到」，
    不代表「沒收到 end 消息」—— 部分規則本來就不一定發 end，
    若把兩者混為一談，圖片與影片都齊全的事件會被誤標為不完整。
    """
    conn = db.get()
    cut_ms = int((time.time() - after_seconds) * 1000)
    rows = conn.execute(
        "SELECT id, tenant_id, snapshot_status, video_status FROM events"
        " WHERE status NOT IN ('completed','incomplete') AND event_time_ms IS NOT NULL"
        " AND event_time_ms < ? LIMIT 500", (cut_ms,)).fetchall()
    ts = db.now_iso()
    n_bad = n_ok = 0
    for r in rows:
        missing = (r["snapshot_status"] == "expected" or r["video_status"] == "expected")
        if missing:
            snap = "missing" if r["snapshot_status"] == "expected" else r["snapshot_status"]
            vid = "missing" if r["video_status"] == "expected" else r["video_status"]
            conn.execute("UPDATE events SET status='incomplete', snapshot_status=?,"
                         " video_status=?, updated_at=? WHERE id=?",
                         (snap, vid, ts, r["id"]))
            status = "incomplete"
            n_bad += 1
        else:
            # 媒體齊全（或本來就沒有），只是沒收到 end —— 視為完成
            conn.execute("UPDATE events SET status='completed', updated_at=? WHERE id=?",
                         (ts, r["id"]))
            status = "completed"
            n_ok += 1
        bus.publish("event.updated", r["tenant_id"],
                    {"event_id": r["id"], "status": status})
    conn.commit()
    if n_bad:
        log.info("標示 %d 宗逾時仍缺媒體的事件為 incomplete", n_bad)
    if n_ok:
        log.info("結算 %d 宗媒體齊全但未收到 end 的事件為 completed", n_ok)


def mark_orphans(after_hours):
    conn = db.get()
    cut = _cutoff(after_hours * 3600)
    cur = conn.execute(
        "UPDATE event_media SET upload_status='orphan' WHERE upload_status='pending'"
        " AND event_id IS NULL AND received_at < ?", (cut,))
    n = cur.rowcount
    conn.commit()
    if n:
        log.info("標示 %d 個配對不到事件的檔案為 orphan", n)


def purge_raw_log(retention_days):
    conn = db.get()
    cut = _cutoff(retention_days * 86400)
    cur = conn.execute("DELETE FROM ingest_raw_log WHERE received_at < ?", (cut,))
    n = cur.rowcount
    conn.commit()
    if n:
        log.info("清理 %d 條過期接收日誌", n)


def purge_expired_media(media_dir, playback_cfg=None):
    """按每個租戶的 media_retention_days 刪除媒體，並留下 audit log。"""
    conn = db.get()
    total = 0
    for t in conn.execute("SELECT id, media_retention_days FROM tenants").fetchall():
        days = t["media_retention_days"] or 0
        if days <= 0:
            continue
        cut = _cutoff(days * 86400)
        rows = conn.execute(
            "SELECT id, storage_key FROM event_media WHERE tenant_id=? AND created_at < ?"
            " AND upload_status IN ('stored','orphan') AND storage_key <> '' LIMIT 2000",
            (t["id"], cut)).fetchall()
        with db.write_lock:
            for r in rows:
                # Re-read under the promotion lock so a new copy cannot appear
                # between cleanup and retiring the source row.
                current = conn.execute("SELECT * FROM event_media WHERE id=? AND tenant_id=?",
                                       (r["id"], t["id"])).fetchone()
                if not current or not current["storage_key"]:
                    continue
                video_playback.cancel([r["id"]])
                face_privacy.cancel([r["id"]])
                paths = video_playback.cleanup_paths(conn, [r["id"]], playback_cfg or
                                                     {"storage": {"media_dir": media_dir}})
                paths.extend(face_privacy.cleanup_paths(conn, [r["id"]], playback_cfg or
                                                       {"storage": {"media_dir": media_dir}}))
                shared = conn.execute("SELECT 1 FROM event_media WHERE storage_key=? AND id<>? LIMIT 1",
                                      (current["storage_key"], r["id"])).fetchone()
                try:
                    if not shared:
                        paths.append(media_mod.abs_path(media_dir, current["storage_key"]))
                    for path in set(paths):
                        if os.path.isfile(path):
                            os.remove(path)
                except (OSError, ValueError):
                    continue
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_video_playback'").fetchone():
                    conn.execute("DELETE FROM event_video_playback WHERE media_id=? AND tenant_id=?",
                                 (r["id"], t["id"]))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_face_privacy'").fetchone():
                    conn.execute("DELETE FROM event_face_privacy WHERE media_id=? AND tenant_id=?",
                                 (r["id"], t["id"]))
                conn.execute("UPDATE event_media SET upload_status='purged', storage_key=''"
                             " WHERE id=? AND tenant_id=?", (r["id"], t["id"]))
                total += 1
            if rows:
                conn.commit()
        if rows:
            db.audit(t["id"], None, "media.purge", "tenant", t["id"],
                     "保存期 %d 日，刪除 %d 個檔案" % (days, len(rows)))
    if total:
        log.info("按保存期限刪除 %d 個媒體檔案", total)


def purge_sessions():
    conn = db.get()
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (db.now_iso(),))
    conn.commit()
