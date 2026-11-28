"""上行同步（現場機 → 雲端）。

設計前提：現場網絡並不可靠（4G、間歇上網，甚至完全斷網）。因此：

  - 現場機在任何時候都完整運作，不會因為沒有網絡而停止接收事件或發出告警；
  - 事件與媒體在本地排隊，一旦恢復網絡即自動補傳，次序依事件時間排列；
  - 所有操作皆為 idempotent —— 同一宗事件重複上傳不會在雲端變成兩宗；
  - 傳輸失敗會退避重試，不會以 busy loop 消耗 4G 數據。

只使用標準庫 urllib，不引入額外依賴（現場機可能完全沒有 pip 來源）。
"""
import io
import json
import sqlite3
import time
import logging
import threading
import urllib.error
import urllib.request

from . import db, media as media_mod

log = logging.getLogger("aiep.sync")
_stop = threading.Event()
_state = {"last_ok": None, "last_error": None, "last_attempt": None,
          "online": False, "backoff": 0}


def status():
    conn = db.get()
    def n(sql):
        return conn.execute(sql).fetchone()["c"]
    return {
        "pending_events": n("SELECT COUNT(*) c FROM events WHERE sync_state IN ('local','failed')"),
        "pending_media": n("SELECT COUNT(*) c FROM event_media WHERE sync_state IN ('local','failed')"
                           " AND upload_status='stored'"),
        "synced_events": n("SELECT COUNT(*) c FROM events WHERE sync_state='synced'"),
        **_state,
    }


def start(cfg):
    ed = cfg["edge"]
    if cfg["role"] != "edge" or not ed.get("sync_enabled"):
        log.info("上行同步未啟用（role=%s）", cfg["role"])
        return None
    if not ed.get("upstream_url") or not ed.get("site_key"):
        log.warning("role=edge 但未設定 upstream_url / site_key，事件只會留在本機")
        return None
    t = threading.Thread(target=_loop, args=(cfg,), name="upstream-sync", daemon=True)
    t.start()
    log.info("上行同步已啟動 → %s", ed["upstream_url"])
    return t


def stop():
    _stop.set()


MAX_BACKOFF_SECONDS = 300


def _probe(cfg):
    """斷線期間以一個成本極低的請求探測上游。一旦連通即時恢復同步，
    不必等待整段退避時間 —— 這對 4G 間歇上網的場地相當重要。"""
    url = cfg["edge"]["upstream_url"].rstrip("/") + "/healthz"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=cfg["edge"]["connect_timeout"]) as r:
            return r.status == 200
    except Exception:
        return False


def _loop(cfg):
    ed = cfg["edge"]
    base = ed["sync_interval_seconds"]
    while not _stop.wait(3):
        wait = min(base * (2 ** min(_state["backoff"], 6)), MAX_BACKOFF_SECONDS)
        due = (not _state["last_attempt"]) or (time.time() - _state["last_attempt"] >= wait)
        if not due:
            # 仍在退避期，但若上游已經恢復就不應繼續等待
            if _state["backoff"] and _probe(cfg):
                log.info("偵測到上游恢復，即刻同步")
                _state["backoff"] = 0
            else:
                continue
        _state["last_attempt"] = time.time()
        try:
            run_once(cfg)
        except Exception:
            log.exception("同步循環出錯")
            _state["backoff"] = min(_state["backoff"] + 1, 6)


def run_once(cfg):
    """執行一輪同步。回傳 (events_sent, media_sent)。"""
    ed = cfg["edge"]
    t0 = time.time()
    ev_sent = md_sent = 0
    try:
        ev_sent = _push_events(cfg)
        if ed.get("sync_media"):
            md_sent = _push_media(cfg)
    except (urllib.error.URLError, OSError, TimeoutError,
            sqlite3.OperationalError) as exc:
        was_online = _state["online"]
        _state.update(online=False, last_error=str(exc)[:300])
        _state["backoff"] = min(_state["backoff"] + 1, 6)
        if was_online or _state["backoff"] == 1:
            _log_sync(False, ev_sent, md_sent, t0, str(exc)[:300])
            log.warning("上行同步失敗，轉為離線排隊：%s", exc)
        return ev_sent, md_sent
    _state.update(online=True, last_ok=db.now_iso(), last_error=None, backoff=0)
    if ev_sent or md_sent:
        _log_sync(True, ev_sent, md_sent, t0, None)
        log.info("已補傳 %d 宗事件、%d 個媒體檔", ev_sent, md_sent)
    return ev_sent, md_sent


_prune_tick = [0]


def _log_sync(ok, ev, md, t0, detail):
    try:
        with db.writing() as conn:
            conn.execute("INSERT INTO sync_log (direction, ok, events_sent, media_sent,"
                         " duration_ms, detail, created_at) VALUES ('up',?,?,?,?,?,?)",
                         (1 if ok else 0, ev, md, int((time.time() - t0) * 1000),
                          detail, db.now_iso()))
            _prune_tick[0] += 1
            if _prune_tick[0] % 50 == 0:
                conn.execute("DELETE FROM sync_log WHERE id <"
                             " (SELECT MAX(id)-2000 FROM sync_log)")
            conn.commit()
    except Exception:
        log.exception("寫入 sync_log 失敗")


# ---------------------------------------------------------------- HTTP

def _post(url, data, headers, cfg, timeout=None):
    ed = cfg["edge"]
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout or ed["read_timeout"]) as r:
        body = r.read(65536)
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}


def _url(cfg, path):
    return "%s%s/%s" % (cfg["edge"]["upstream_url"].rstrip("/"), path,
                        cfg["edge"]["site_key"])


# ---------------------------------------------------------------- 事件

EVENT_COLS = ("source_uuid", "source_sid", "source_vid", "camera_name", "camera_tags",
              "event_types", "description",
              "event_time", "event_time_ms", "start_time", "end_time",
              "status", "review_status", "severity", "snapshot_status", "video_status",
              "snapshot_source_path", "video_source_path", "object_count", "max_score",
              "msg_flags", "created_at", "updated_at")


def _push_events(cfg):
    conn = db.get()
    rows = conn.execute(
        "SELECT e.*, s.name AS server_name FROM events e"
        " LEFT JOIN ai_servers s ON s.id = e.ai_server_id"
        " WHERE e.sync_state IN ('local','failed')"
        " ORDER BY e.event_time_ms, e.id LIMIT ?",
        (cfg["edge"]["sync_batch"],)).fetchall()
    if not rows:
        return 0

    payload = []
    for r in rows:
        d = {c: r[c] for c in EVENT_COLS}
        d["origin_event_id"] = r["id"]
        d["server_name"] = r["server_name"]
        d["objects"] = [
            {k: o[k] for k in ("object_index", "object_id", "object_type",
                               "confidence_score", "bbox_x", "bbox_y", "bbox_width",
                               "bbox_height", "triggered_types", "metadata")}
            for o in conn.execute(
                "SELECT * FROM event_objects WHERE event_id=? ORDER BY object_index",
                (r["id"],)).fetchall()]
        payload.append(d)

    body = json.dumps({"site_name": cfg["edge"].get("site_name") or "",
                       "agent": "aiep-edge/1.1", "events": payload},
                      ensure_ascii=False).encode("utf-8")
    log.debug("推送 %d 宗事件（%d bytes）", len(payload), len(body))
    res = _post(_url(cfg, "/api/v1/sync/events"), body,
                {"Content-Type": "application/json"}, cfg)
    log.debug("上游回覆 accepted=%d", len(res.get("accepted") or []))

    ok_ids = set(res.get("accepted") or [])
    ts = db.now_iso()
    with db.writing() as w:
        for r in rows:
            if not ok_ids or r["id"] in ok_ids:
                w.execute("UPDATE events SET sync_state='synced', synced_at=? WHERE id=?",
                          (ts, r["id"]))
            else:
                w.execute("UPDATE events SET sync_state='failed',"
                          " sync_attempts=sync_attempts+1 WHERE id=?", (r["id"],))
        w.commit()
    return len(ok_ids) if ok_ids else len(rows)


# ---------------------------------------------------------------- 媒體

def _push_media(cfg):
    conn = db.get()
    cap = cfg["edge"]["media_max_upload_bytes"]
    rows = conn.execute(
        "SELECT m.*, e.source_uuid FROM event_media m"
        " JOIN events e ON e.id = m.event_id"
        " WHERE m.sync_state IN ('local','failed') AND m.upload_status='stored'"
        "   AND e.sync_state='synced' AND m.storage_key <> ''"
        " ORDER BY m.id LIMIT ?", (cfg["edge"]["sync_batch"],)).fetchall()
    sent = 0
    for m in rows:
        if (m["file_size"] or 0) > cap:
            with db.writing() as w:
                w.execute("UPDATE event_media SET sync_state='skipped' WHERE id=?", (m["id"],))
                w.commit()
            log.info("媒體 #%s 超過上傳上限，只保留在現場", m["id"])
            continue
        try:
            path = media_mod.abs_path(cfg["storage"]["media_dir"], m["storage_key"])
            with open(path, "rb") as f:
                blob = f.read()
        except (OSError, ValueError):
            with db.writing() as w:
                w.execute("UPDATE event_media SET sync_state='skipped' WHERE id=?", (m["id"],))
                w.commit()
            continue
        _post(_url(cfg, "/api/v1/sync/media"), blob, {
            "Content-Type": m["mime_type"] or "application/octet-stream",
            "X-Origin-Event-Id": str(m["event_id"]),
            "X-Origin-Media-Id": str(m["id"]),
            "X-Source-Uuid": m["source_uuid"] or "",
            "X-Media-Type": m["media_type"] or "snapshot",
            "X-Checksum": m["checksum"] or "",
        }, cfg)
        with db.writing() as w:
            w.execute("UPDATE event_media SET sync_state='synced', synced_at=? WHERE id=?",
                      (db.now_iso(), m["id"]))
            w.commit()
        sent += 1
    return sent
