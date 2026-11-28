"""事件處理核心。

接入層只負責落盤 + 回 200；所有配對、標準化、狀態計算都在這裡，由背景
worker 執行。架構書 3.3 明確要求接收 API 不可同步做這些事，否則 keepalive
一旦逾時，AI Server 會停止推送後續事件。
"""
import os
import json
import time
import logging
import threading

from . import db, bus, media as media_mod, notifications, video_playback, face_privacy, minimax
from .normalize import norm_message, norm_source_path

log = logging.getLogger("aiep.processor")

# 事件生命週期（與 review_status 分開，見 README「狀態設計」一節）
ST_TRIGGERED = "triggered"
ST_SNAPSHOT_READY = "snapshot_ready"
ST_ENDED = "ended"
ST_VIDEO_READY = "video_ready"
ST_COMPLETED = "completed"
ST_INCOMPLETE = "incomplete"

_RANK = {ST_TRIGGERED: 0, ST_SNAPSHOT_READY: 1, ST_ENDED: 2,
         ST_VIDEO_READY: 3, ST_COMPLETED: 4, ST_INCOMPLETE: 5}


def _peek(path, n=512):
    """讀檔案開頭作診斷用：可列印就直接顯示，否則顯示十六進位。"""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as f:
            head = f.read(n)
    except OSError:
        return None
    if not head:
        return "(空)"
    magic = head[:16].hex(" ")
    try:
        text = head.decode("utf-8")
        if all(ch == "\n" or ch == "\t" or ch >= " " for ch in text):
            return "[文字] magic=%s\n%s" % (magic, text)
    except UnicodeDecodeError:
        pass
    return "[二進位] magic=%s" % magic


class Processor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.media_dir = cfg["storage"]["media_dir"]
        self.spool_dir = cfg["storage"]["spool_dir"]
        self.archive_dir = cfg["storage"]["archive_dir"]
        self.max_file = cfg["security"]["max_file_bytes"]
        self.allowed_mime = set(cfg["security"]["allowed_media_mime"])
        self.raw_log_enabled = cfg["ingest"]["raw_log_enabled"]
        self.auto_cameras = cfg["ingest"]["auto_create_cameras"]
        self.lock = db.write_lock      # 與 sync / reconciler 共用

    # ------------------------------------------------------------ 入口

    def process_envelope_file(self, env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                env = json.load(f)
        except (OSError, ValueError) as exc:
            log.error("spool 信封無法讀取 %s: %s", env_path, exc)
            self._discard(env_path)
            return
        try:
            if env.get("channel") == "files":
                self.process_file(env)
            else:
                self.process_event(env)
        except Exception:
            log.exception("處理 spool 失敗 %s", env_path)
        finally:
            self._discard(env_path, env.get("body_file"))

    def _discard(self, env_path, body_file=None):
        for p in (env_path, body_file):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    # ------------------------------------------------------------ 消息通道

    def process_event(self, env):
        body = env.get("body") or ""
        parse_ok, parse_err, payload = 1, None, None
        try:
            payload = json.loads(body)
        except ValueError as exc:
            parse_ok, parse_err = 0, "JSON 解析失敗: %s" % exc

        norm = None
        if parse_ok:
            ok, res = norm_message(payload)
            if ok:
                norm = res
            else:
                parse_ok, parse_err = 0, res

        self._raw_log(env, body_text=body[:200000], parse_ok=parse_ok, parse_error=parse_err)
        if norm is None:
            log.warning("丟棄無法解析的消息 (server=%s): %s", env.get("ai_server_id"), parse_err)
            return

        with self.lock:
            if norm["event"] == "keepalive":
                self._handle_keepalive(env, norm)
            else:
                self._upsert_event(env, norm, payload)

    def _handle_keepalive(self, env, norm):
        conn = db.get()
        sid = env["ai_server_id"]
        ts = db.now_iso()
        conn.execute(
            "INSERT INTO device_heartbeats (ai_server_id, tenant_id, source_sid,"
            " msg_time_ms, remote_ip, received_at) VALUES (?,?,?,?,?,?)",
            (sid, env["tenant_id"], norm.get("sid"), norm.get("time_ms"),
             env.get("remote_ip"), ts),
        )
        row = conn.execute("SELECT status, source_sid FROM ai_servers WHERE id=?",
                           (sid,)).fetchone()
        prev = row["status"] if row else "unknown"
        conn.execute("UPDATE ai_servers SET last_keepalive_at=?, status='online' WHERE id=?",
                     (ts, sid))
        if row is not None and not row["source_sid"] and norm.get("sid"):
            conn.execute("UPDATE ai_servers SET source_sid=? WHERE id=?", (norm["sid"], sid))
        if prev != "online":
            conn.execute(
                "INSERT INTO device_status_log (ai_server_id, status, note, changed_at)"
                " VALUES (?,?,?,?)", (sid, "online", "收到 keepalive", ts))
            bus.publish("device.online", env["tenant_id"],
                        {"ai_server_id": sid, "at": ts})
        conn.commit()
        # 保留最近 2000 條心跳即可，其餘由 device_status_log 記錄上落線歷史
        conn.execute(
            "DELETE FROM device_heartbeats WHERE ai_server_id=? AND id < ("
            "  SELECT MIN(id) FROM (SELECT id FROM device_heartbeats WHERE ai_server_id=?"
            "  ORDER BY id DESC LIMIT 2000))", (sid, sid))
        conn.commit()

    # ------------------------------------------------------------ 事件 upsert

    def _upsert_event(self, env, n, raw_payload):
        conn = db.get()
        ts = db.now_iso()
        tenant_id = env["tenant_id"]
        server_id = env["ai_server_id"]
        uuid = n["uuid"]

        if n.get("sid"):
            conn.execute(
                "UPDATE ai_servers SET source_sid=? WHERE id=? AND (source_sid IS NULL"
                " OR source_sid='')", (n["sid"], server_id))

        camera_id, site_id = self._resolve_camera(conn, tenant_id, server_id, n, ts)

        row = conn.execute(
            "SELECT * FROM events WHERE tenant_id=? AND ai_server_id=? AND source_uuid=?",
            (tenant_id, server_id, uuid)).fetchone()

        flags = db.jload(row["msg_flags"], {}) if row else {}
        flags[n["event"]] = (flags.get(n["event"]) or 0) + 1
        raws = db.jload(row["raw_payload"], {}) if row else {}
        raws[n["event"]] = raw_payload

        types = db.jload(row["event_types"], []) if row else []
        for t in n["types"]:
            if t not in types:
                types.append(t)

        time_ms = n.get("time_ms")
        start_time = row["start_time"] if row else None
        end_time = row["end_time"] if row else None
        if n["event"] == "start" or (start_time is None and n["event"] in ("snap", "video")):
            start_time = db.ms_to_iso(time_ms) or start_time
        if n["event"] == "end":
            end_time = db.ms_to_iso(time_ms) or end_time or ts

        event_time_ms = (row["event_time_ms"] if row and row["event_time_ms"] else None)
        if event_time_ms is None or (time_ms and n["event"] == "start"):
            event_time_ms = time_ms or event_time_ms or int(time.time() * 1000)

        # 描述只出現在部分消息（實機 end 沒有），保留最長版本，不可被覆蓋
        desc = n.get("description")
        prev_desc = row["description"] if row else None
        if not desc or (prev_desc and len(prev_desc) > len(desc)):
            desc = prev_desc

        snap_path = n.get("snap_path") or (row["snapshot_source_path"] if row else None)
        video_path = n.get("video_path") or (row["video_source_path"] if row else None)

        snap_status = row["snapshot_status"] if row else "none"
        video_status = row["video_status"] if row else "none"
        if n.get("snap_path") and snap_status in ("none", "missing"):
            snap_status = "expected"
        if n.get("video_path") and video_status in ("none", "missing"):
            video_status = "expected"

        tags = n.get("vtags") or (db.jload(row["camera_tags"], []) if row else [])

        fields = {
            "tenant_id": tenant_id, "site_id": site_id, "ai_server_id": server_id,
            "camera_id": camera_id, "source_uuid": uuid,
            "source_sid": n.get("sid") or (row["source_sid"] if row else None),
            "source_vid": n.get("vid") or (row["source_vid"] if row else None),
            "camera_name": n.get("vname") or (row["camera_name"] if row else None),
            "camera_tags": db.jdump(tags),
            "event_types": db.jdump(types),
            "description": desc,
            "event_time": db.ms_to_iso(event_time_ms),
            "event_time_ms": event_time_ms,
            "start_time": start_time, "end_time": end_time,
            "snapshot_status": snap_status, "video_status": video_status,
            "snapshot_source_path": snap_path, "video_source_path": video_path,
            "msg_flags": db.jdump(flags), "raw_payload": db.jdump(raws),
            "updated_at": ts,
            # 任何改動都要重新上傳，使雲端狀態與現場一致
            "sync_state": "local",
        }

        if row is None:
            fields["created_at"] = ts
            fields["status"] = ST_TRIGGERED
            fields["severity"] = self._severity_for(conn, types)
            cols = ",".join(fields.keys())
            marks = ",".join("?" * len(fields))
            cur = conn.execute("INSERT INTO events (%s) VALUES (%s)" % (cols, marks),
                               tuple(fields.values()))
            event_id = cur.lastrowid
            face_privacy.capture_event(conn,event_id,tenant_id,env.get('received_at') or ts)
            minimax.enqueue_new_event(conn,event_id,tenant_id,env.get('received_at') or ts)
            is_new = True
        else:
            event_id = row["id"]
            sets = ",".join("%s=?" % k for k in fields)
            conn.execute("UPDATE events SET %s WHERE id=?" % sets,
                         tuple(fields.values()) + (event_id,))
            is_new = False

        if n["objects"]:
            self._store_objects(conn, tenant_id, server_id, event_id, n, ts)

        conn.execute("UPDATE ai_servers SET last_event_at=?, status='online' WHERE id=?",
                     (ts, server_id))
        if camera_id:
            conn.execute("UPDATE cameras SET last_event_at=? WHERE id=?", (ts, camera_id))
        notifications.enqueue_event(conn, event_id)
        conn.commit()

        # 檔案可能早於消息到達：把已收到但未配對的媒體接上
        for path, kind in ((snap_path, "snapshot"), (video_path, "video")):
            if path:
                self._attach_pending_media(conn, server_id, event_id, tenant_id, path, kind)

        self._recompute_status(conn, event_id)
        conn.commit()
        for m in conn.execute("SELECT * FROM event_media WHERE event_id=?"
                              " AND upload_status='stored'", (event_id,)).fetchall():
            if face_privacy.enabled(m):
                face_privacy.request(conn, m, self.cfg)
            elif m['media_type']=='video':
                video_playback.request(conn, m, self.cfg)
        bus.publish("event.created" if is_new else "event.updated", tenant_id,
                    {"event_id": event_id, "uuid": uuid, "msg": n["event"]})

    def _severity_for(self, conn, types):
        if not types:
            return "normal"
        marks = ",".join("?" * len(types))
        rows = conn.execute(
            "SELECT severity FROM event_types WHERE code IN (%s)" % marks, tuple(types)
        ).fetchall()
        order = {"critical": 3, "high": 2, "normal": 1, "low": 0}
        best = "normal"
        for r in rows:
            if order.get(r["severity"], 1) > order.get(best, 1):
                best = r["severity"]
        return best

    def _resolve_camera(self, conn, tenant_id, server_id, n, ts):
        srv = conn.execute("SELECT site_id FROM ai_servers WHERE id=?", (server_id,)).fetchone()
        site_id = srv["site_id"] if srv else None
        vid = n.get("vid")
        if not vid:
            return None, site_id
        row = conn.execute("SELECT id, site_id, source_name FROM cameras"
                           " WHERE ai_server_id=? AND source_vid=?",
                           (server_id, vid)).fetchone()
        if row:
            if n.get("vname") and n["vname"] != row["source_name"]:
                conn.execute("UPDATE cameras SET source_name=? WHERE id=?",
                             (n["vname"], row["id"]))
            return row["id"], (row["site_id"] or site_id)
        if not self.auto_cameras:
            return None, site_id
        cur = conn.execute(
            "INSERT INTO cameras (tenant_id, site_id, ai_server_id, source_vid,"
            " source_name, tags, auto_created, enabled, created_at)"
            " VALUES (?,?,?,?,?,?,1,1,?)",
            (tenant_id, site_id, server_id, vid, n.get("vname"),
             db.jdump(n.get("vtags") or []), ts))
        return cur.lastrowid, site_id

    def _store_objects(self, conn, tenant_id, server_id, event_id, n, ts):
        """以目標數最多的一條消息為準；同數量時後到的覆蓋前面的。"""
        existing = conn.execute(
            "SELECT COUNT(*) c FROM event_objects WHERE event_id=?", (event_id,)
        ).fetchone()["c"]
        if len(n["objects"]) < existing:
            return
        conn.execute("DELETE FROM event_objects WHERE event_id=?", (event_id,))
        for o in n["objects"]:
            dens_id = feat_id = None
            for b64, mtype, slot in ((o.get("heatmap_density"), "heatmap_density", "d"),
                                     (o.get("heatmap_feature"), "heatmap_feature", "f")):
                if not b64:
                    continue
                info, err = media_mod.store_base64(
                    self.media_dir, b64, tenant_id, server_id, mtype, self.max_file)
                if err:
                    log.warning("熱力圖落檔失敗 event=%s: %s", event_id, err)
                    continue
                cur = conn.execute(
                    "INSERT INTO event_media (tenant_id, event_id, ai_server_id, media_type,"
                    " storage_key, mime_type, file_size, checksum, upload_status,"
                    " received_at, created_at) VALUES (?,?,?,?,?,?,?,?,'stored',?,?)",
                    (tenant_id, event_id, server_id, mtype, info["storage_key"],
                     info["mime_type"], info["file_size"], info["checksum"], ts, ts))
                if slot == "d":
                    dens_id = cur.lastrowid
                else:
                    feat_id = cur.lastrowid
            conn.execute(
                "INSERT INTO event_objects (tenant_id, event_id, source_msg, object_index,"
                " object_id, object_type, confidence_score, bbox_x, bbox_y, bbox_width,"
                " bbox_height, triggered_types, heatmap_density_media_id,"
                " heatmap_feature_media_id, metadata, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tenant_id, event_id, n["event"], o["object_index"], o["object_id"],
                 o["object_type"], o["confidence_score"], o["bbox_x"], o["bbox_y"],
                 o["bbox_width"], o["bbox_height"], db.jdump(o["triggered_types"]),
                 dens_id, feat_id, db.jdump(o["metadata"]), ts))
        agg = conn.execute(
            "SELECT COUNT(*) c, MAX(confidence_score) m FROM event_objects WHERE event_id=?",
            (event_id,)).fetchone()
        conn.execute("UPDATE events SET object_count=?, max_score=? WHERE id=?",
                     (agg["c"], agg["m"], event_id))

    # ------------------------------------------------------------ 檔案通道

    def process_file(self, env):
        tmp = env.get("body_file")
        src_path = norm_source_path(env.get("source_path"))
        # 保留開頭一小段內容。原廠實作與文檔不符時（送 JSON、multipart、
        # base64 而非原始二進位），這段預覽是唯一能看出實情的線索。
        self._raw_log(env, body_text=_peek(tmp), parse_ok=1 if src_path else 0,
                      parse_error=None if src_path else "缺少或不合法的 path header")
        if not tmp or not os.path.exists(tmp):
            log.error("檔案 spool 遺失: %s", tmp)
            return

        tenant_id, server_id = env["tenant_id"], env["ai_server_id"]
        info, err = media_mod.commit_file(self.media_dir, tmp, tenant_id, server_id,
                                          self.allowed_mime, self.max_file)
        conn = db.get()
        ts = db.now_iso()
        if err:
            log.warning("拒收檔案 server=%s path=%s: %s", server_id, src_path, err)
            with db.writing() as c2:
                c2.execute(
                    "INSERT INTO event_media (tenant_id, event_id, ai_server_id, media_type,"
                    " storage_key, original_path, original_path_norm, upload_status,"
                    " reject_reason, received_at, created_at)"
                    " VALUES (?,?,?,?,'',?,?,'rejected',?,?,?)",
                    (tenant_id, None, server_id, "unknown", env.get("source_path"),
                     src_path, err, ts, ts))
                c2.commit()
            return

        with self.lock:
            event_id, mtype = None, info["media_type"]
            if src_path:
                row = conn.execute(
                    "SELECT id, snapshot_source_path, video_source_path FROM events"
                    " WHERE ai_server_id=? AND (snapshot_source_path=? OR video_source_path=?)"
                    " ORDER BY id DESC LIMIT 1", (server_id, src_path, src_path)).fetchone()
                if row:
                    event_id = row["id"]
                    mtype = "video" if row["video_source_path"] == src_path else "snapshot"

            dup = conn.execute(
                "SELECT id FROM event_media WHERE ai_server_id=? AND checksum=?"
                " AND original_path_norm IS ? AND upload_status='stored'",
                (server_id, info["checksum"], src_path)).fetchone()
            if dup:
                media_id = dup["id"]
                if event_id:
                    conn.execute("UPDATE event_media SET event_id=?, media_type=? WHERE id=?",
                                 (event_id, mtype, media_id))
            else:
                cur = conn.execute(
                    "INSERT INTO event_media (tenant_id, event_id, ai_server_id, media_type,"
                    " storage_key, original_path, original_path_norm, mime_type, file_size,"
                    " checksum, upload_status, received_at, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (tenant_id, event_id, server_id, mtype, info["storage_key"],
                     env.get("source_path"), src_path, info["mime_type"], info["file_size"],
                     info["checksum"], "stored" if event_id else "pending", ts, ts))
                media_id = cur.lastrowid

            conn.execute("UPDATE ai_servers SET last_file_at=? WHERE id=?", (ts, server_id))
            if event_id:
                col = "video_status" if mtype == "video" else "snapshot_status"
                conn.execute("UPDATE events SET %s='ready', updated_at=? WHERE id=?" % col,
                             (ts, event_id))
                self._recompute_status(conn, event_id)
            conn.commit()

        prepared=conn.execute("SELECT * FROM event_media WHERE id=?",(media_id,)).fetchone()
        face_privacy.capture_media(conn,prepared,env.get('received_at') or ts)
        conn.commit()
        if prepared is not None and face_privacy.enabled(prepared):
            face_privacy.request(conn,prepared,self.cfg)
        elif mtype == "video" and prepared is not None:
            video_playback.request(conn,prepared,self.cfg)
        if event_id:
            bus.publish("media.ready", tenant_id,
                        {"event_id": event_id, "media_id": media_id, "media_type": mtype})

    def _attach_pending_media(self, conn, server_id, event_id, tenant_id, src_path, kind):
        rows = conn.execute(
            "SELECT id FROM event_media WHERE ai_server_id=? AND original_path_norm=?"
            " AND event_id IS NULL AND upload_status IN ('pending','stored')",
            (server_id, src_path)).fetchall()
        if not rows:
            return
        ts = db.now_iso()
        for r in rows:
            conn.execute("UPDATE event_media SET event_id=?, media_type=?,"
                         " upload_status='stored' WHERE id=?", (event_id, kind, r["id"]))
        col = "video_status" if kind == "video" else "snapshot_status"
        conn.execute("UPDATE events SET %s='ready', updated_at=? WHERE id=?" % col,
                     (ts, event_id))
        bus.publish("media.ready", tenant_id,
                    {"event_id": event_id, "media_id": rows[0]["id"], "media_type": kind})

    # ------------------------------------------------------------ 狀態機

    def _recompute_status(self, conn, event_id):
        row = conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        if row is None:
            return
        flags = db.jload(row["msg_flags"], {})
        has_end = bool(flags.get("end"))
        snap_ok = row["snapshot_status"] == "ready"
        video_ok = row["video_status"] == "ready"
        video_expected = row["video_status"] in ("expected", "ready")
        snap_expected = row["snapshot_status"] in ("expected", "ready")

        if has_end and (snap_ok or not snap_expected) and (video_ok or not video_expected):
            status = ST_COMPLETED
        elif video_ok:
            status = ST_VIDEO_READY
        elif has_end:
            status = ST_ENDED
        elif snap_ok:
            status = ST_SNAPSHOT_READY
        else:
            status = ST_TRIGGERED

        # incomplete 不是終態：遲到的媒體補齊之後應該升回正常狀態。
        # 只有在補件之後仍然缺媒體時才維持 incomplete。
        if row["status"] == ST_INCOMPLETE:
            still_missing = (row["snapshot_status"] == "missing"
                             or row["video_status"] == "missing")
            if still_missing and status != ST_COMPLETED:
                return
        if row["status"] != status:
            conn.execute("UPDATE events SET status=?, updated_at=? WHERE id=?",
                         (status, db.now_iso(), event_id))

    # ------------------------------------------------------------ 原始接收日誌

    def _raw_log(self, env, body_text, parse_ok, parse_error):
        if not self.raw_log_enabled:
            return
        try:
          with db.writing() as _c:
            _c.execute(
                "INSERT INTO ingest_raw_log (ai_server_id, device_key_prefix, channel,"
                " remote_ip, method, request_path, headers, content_type, content_length,"
                " body_text, body_file, parse_ok, parse_error, http_status, received_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (env.get("ai_server_id"), env.get("device_key_prefix"), env.get("channel"),
                 env.get("remote_ip"), env.get("method"), env.get("request_path"),
                 db.jdump(env.get("headers")), env.get("content_type"),
                 env.get("content_length"), body_text,
                 os.path.basename(env["body_file"]) if env.get("body_file") else None,
                 parse_ok, parse_error, 200, env.get("received_at") or db.now_iso()))
            _c.commit()
        except Exception:
            log.exception("寫入 raw log 失敗")
