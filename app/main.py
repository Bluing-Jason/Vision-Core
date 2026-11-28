"""Bluing AI Event Management Platform — Phase 1 後端。"""
import os
import io
import csv
import json
import time
import asyncio
import logging
import secrets
import contextlib

from fastapi import FastAPI, Request, Response, HTTPException, Query
from fastapi.responses import (JSONResponse, StreamingResponse, FileResponse,
                               HTMLResponse, PlainTextResponse)

from . import __version__, db, auth, bus, ingest, live, media as media_mod, processor, reconciler, sync, notifications, event_translation, video_playback, reports, face_privacy, minimax
from .media_response import file_response as media_file_response
from .notification_api import router as notification_router
from .face_privacy_api import router as face_privacy_router
from .config import get_config

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(BASE, "static")

cfg = get_config()
logging.basicConfig(
    level=getattr(logging, cfg["logging"]["level"].upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler(cfg["logging"]["file"])],
)
log = logging.getLogger("aiep")

app = FastAPI(title="Bluing AI Event Management Platform", version=__version__,
              docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(notification_router)
app.include_router(face_privacy_router)
app.include_router(minimax.router)
app.include_router(reports.router)
_proc = None


@app.on_event("startup")
def _startup():
    global _proc
    db.init(cfg["storage"]["db_path"])
    notifications.init()
    event_translation.init()
    video_playback.init()
    face_privacy.init(cfg)
    minimax.init(cfg)
    reports.init(cfg)
    if cfg["security"]["session_secret"] in ("CHANGE_ME_ON_INSTALL", "", None):
        log.warning("session_secret 仍是預設值，請在 config.yaml 設定隨機值")
    _proc = processor.Processor(cfg)
    ingest.start_workers(_proc, cfg["storage"]["spool_dir"], count=2)
    reconciler.start(cfg)
    sync.start(cfg)
    notifications.start(cfg)
    event_translation.start(cfg)
    video_playback.start(cfg)
    face_privacy.start(cfg)
    minimax.start(cfg)
    reports.start(cfg)
    log.info("AIEP 啟動完成，role=%s port=%s", cfg["role"], cfg["server"]["port"])


@app.on_event("shutdown")
def _shutdown():
    ingest.stop()
    reports.stop()
    minimax.stop()
    face_privacy.stop()
    video_playback.stop()
    reconciler.stop()
    sync.stop()
    notifications.stop()
    event_translation.stop()


# ================================================================ 接入層

def _resolve_device(device_key, request):
    if not device_key or len(device_key) < 16:
        raise HTTPException(status_code=404, detail="not found")
    row = db.get().execute(
        "SELECT s.*, t.status AS tenant_status FROM ai_servers s"
        " LEFT JOIN tenants t ON t.id = s.tenant_id"
        " WHERE s.device_key=? OR s.compat_key=?",
        (device_key, device_key)).fetchone()
    if row is None:
        log.warning("未知 device_key 來自 %s", auth.client_ip(request))
        raise HTTPException(status_code=404, detail="not found")
    allow = (row["ip_allowlist"] or "").strip()
    if allow:
        ip = auth.client_ip(request) or ""
        allowed = [a.strip() for a in allow.replace("\n", ",").split(",") if a.strip()]
        if ip not in allowed:
            log.warning("IP %s 不在 AI Server #%s 的白名單內", ip, row["id"])
            raise HTTPException(status_code=403, detail="forbidden")
    if not ingest.rate_ok(row["id"], cfg["security"]["ingest_rate_limit_per_min"]):
        raise HTTPException(status_code=429, detail="too many requests")
    return row


def _envelope(request, srv, channel, device_key):
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("authorization", "cookie")}
    return {
        "channel": channel,
        "tenant_id": srv["tenant_id"],
        "ai_server_id": srv["id"],
        "device_key_prefix": device_key[:8],
        "remote_ip": auth.client_ip(request),
        "method": request.method,
        "request_path": request.url.path,
        "headers": headers,
        "content_type": request.headers.get("content-type"),
        "content_length": headers.get("content-length"),
        "received_at": db.now_iso(),
    }


def _looks_like_message(request, declared):
    """判斷這個請求是消息還是檔案。

    原廠兩份協議文檔用的是同一個範例網址，暗示其設計假設可能是「單一端點
    接收全部內容」，由接收方自行分辨。實機亦確實會把消息送去文件端點。
    因此兩個端點都接受兩種內容，按實際特徵判斷，令填錯欄位不會造成資料遺失。
    """
    ct = (request.headers.get("content-type") or "").lower()
    has_path = bool((request.headers.get("path") or "").strip())
    try:
        clen = int(request.headers.get("content-length") or 0)
    except ValueError:
        clen = 0

    if has_path:
        return False                      # 帶 path 一定是檔案
    if "json" in ct or ct.startswith("text/"):
        return True                       # 明確聲明 JSON
    if ct.startswith(("image/", "video/", "application/octet-stream")):
        return False
    return declared == "events"           # 無從判斷時按端點原意


async def _ingest_message(request, srv, device_key, declared):
    body = await request.body()
    if len(body) > cfg["security"]["max_event_body_bytes"]:
        log.warning("消息過大 %d bytes server=%s", len(body), srv["id"])
        raise HTTPException(status_code=413, detail="payload too large")
    env = _envelope(request, srv, "events", device_key)
    env["body"] = body.decode("utf-8", "replace")
    if declared == "files":
        # 記低來源端點，方便日後查「原廠把消息送去了文件地址」這類設定問題
        env["declared_channel"] = "files"
    await asyncio.to_thread(ingest.spool_event, cfg["storage"]["spool_dir"], env)
    return JSONResponse({"ok": True}, status_code=200)


async def _ingest_file(request, srv, device_key, declared):
    max_bytes = cfg["security"]["max_file_bytes"]
    sid, bin_path, fh = ingest.open_file_spool(cfg["storage"]["spool_dir"])
    total = 0
    try:
        async for chunk in request.stream():
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                ingest.abort_file_spool(bin_path, fh)
                log.warning("檔案超過上限 server=%s", srv["id"])
                raise HTTPException(status_code=413, detail="file too large")
            fh.write(chunk)
        fh.close()
    except HTTPException:
        raise
    except Exception:
        ingest.abort_file_spool(bin_path, fh)
        log.exception("接收檔案失敗 server=%s", srv["id"])
        raise HTTPException(status_code=500, detail="write failed")

    if total == 0:
        ingest.abort_file_spool(bin_path, fh)
        return JSONResponse({"ok": True, "note": "empty body ignored"}, status_code=200)

    env = _envelope(request, srv, "files", device_key)
    env["source_path"] = request.headers.get("path")
    env["content_length"] = total
    if declared == "events":
        env["declared_channel"] = "events"
    await asyncio.to_thread(ingest.finish_file_spool, cfg["storage"]["spool_dir"],
                            sid, bin_path, env)
    return JSONResponse({"ok": True, "bytes": total}, status_code=200)


@app.post("/api/v1/ingest/events/{device_key}")
async def ingest_events(device_key: str, request: Request):
    """消息推送接口，同時容納誤送到此的檔案。

    協議規定 keepalive 未收到 200 時，AI Server 會停止推送後續事件，
    因此這裡只做身份與大小檢查，落盤後立即回 200，絕不同步處理。
    """
    srv = _resolve_device(device_key, request)
    if _looks_like_message(request, "events"):
        return await _ingest_message(request, srv, device_key, "events")
    log.info("events 端點收到檔案內容，已按檔案處理 server=%s", srv["id"])
    return await _ingest_file(request, srv, device_key, "events")


@app.post("/api/v1/ingest/files/{device_key}")
async def ingest_files(device_key: str, request: Request):
    """文件推送接口。協議規定 Body 為檔案二進制，Header path 為檔案路徑。

    實機會把 keepalive 與事件消息送到此端點，因此同時容納消息，
    避免因為原廠行為與文檔不符而丟失事件。
    """
    srv = _resolve_device(device_key, request)
    if _looks_like_message(request, "files"):
        log.debug("files 端點收到 JSON 消息，已按消息處理 server=%s", srv["id"])
        return await _ingest_message(request, srv, device_key, "files")
    return await _ingest_file(request, srv, device_key, "files")


# ── 相容路由 ────────────────────────────────────────────────────
# 部分設備的 HTTP 客戶端對長路徑、特殊字元或多層路徑處理有問題。
# 以下路由把金鑰改放 query string、路徑縮短並加上 .php 副檔名，
# 外觀與另一台已知可正常推送檔案的設備完全一致，用於排除該類相容問題。
# 功能與 /api/v1/ingest/* 完全相同。

@app.post("/api/push.php")
async def compat_push(request: Request, key: str = ""):
    srv = _resolve_device(key, request)
    if _looks_like_message(request, "events"):
        return await _ingest_message(request, srv, key, "events")
    return await _ingest_file(request, srv, key, "events")


@app.post("/api/filepush.php")
async def compat_filepush(request: Request, key: str = ""):
    srv = _resolve_device(key, request)
    if _looks_like_message(request, "files"):
        return await _ingest_message(request, srv, key, "files")
    return await _ingest_file(request, srv, key, "files")


@app.post("/api/v1/ingest/test/{device_key}")
@app.get("/api/v1/ingest/test/{device_key}")
async def ingest_test(device_key: str, request: Request):
    """給現場工程師確認推送地址是否通、金鑰是否正確。"""
    srv = _resolve_device(device_key, request)
    return {"ok": True, "ai_server": srv["name"], "ai_server_id": srv["id"],
            "tenant_id": srv["tenant_id"], "server_time": db.now_iso(),
            "your_ip": auth.client_ip(request)}


# ================================================================ 上行同步接收（雲端）

def _resolve_edge(site_key, request):
    if not site_key or len(site_key) < 16:
        raise HTTPException(status_code=404, detail="not found")
    row = db.get().execute("SELECT * FROM edge_sites WHERE site_key=?", (site_key,)).fetchone()
    if row is None:
        log.warning("未知 site_key 來自 %s", auth.client_ip(request))
        raise HTTPException(status_code=404, detail="not found")
    return row


def _edge_server(conn, site):
    """每個現場機在雲端對應一個佔位 ai_server，使事件表結構不必更改。"""
    row = conn.execute("SELECT id FROM ai_servers WHERE edge_site_id=?", (site["id"],)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO ai_servers (tenant_id, site_id, name, vendor, device_key,"
        " edge_site_id, status, note, created_at) VALUES (?,?,?,?,?,?,'unknown',?,?)",
        (site["tenant_id"], site["site_id"], "%s（現場機）" % site["name"], "edge",
         "edge-" + secrets.token_urlsafe(24), site["id"],
         "由現場機同步自動建立，不接受直接推送", db.now_iso()))
    conn.commit()
    return cur.lastrowid


@app.post("/api/v1/sync/events/{site_key}")
async def sync_events(site_key: str, request: Request):
    """接收現場機補傳的事件。同一 source_uuid 重複上傳只會更新，不會產生兩宗。"""
    site = _resolve_edge(site_key, request)
    body = await request.body()
    if len(body) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="batch too large")
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise HTTPException(status_code=400, detail="bad json")

    conn = db.get()
    with db.write_lock:
        server_id = _edge_server(conn, site)
    ts = db.now_iso()
    accepted = []
    db.write_lock.acquire()
    try:
      for e in (data.get("events") or [])[:500]:
          if not isinstance(e, dict) or not e.get("source_uuid"):
              continue
          oid = e.get("origin_event_id")
          fields = {
              "tenant_id": site["tenant_id"], "site_id": site["site_id"],
              "ai_server_id": server_id, "source_uuid": str(e["source_uuid"])[:200],
              "origin_site_key": site_key, "origin_event_id": oid,
              "sync_state": "remote", "updated_at": ts,
          }
          for c in ("source_sid", "source_vid", "camera_name", "camera_tags", "event_types",
                  "description",
                    "event_time", "event_time_ms", "start_time", "end_time", "status",
                    "review_status", "severity", "snapshot_status", "video_status",
                    "snapshot_source_path", "video_source_path", "object_count", "max_score",
                    "msg_flags"):
              if c in e:
                  fields[c] = e[c]
          row = conn.execute("SELECT id FROM events WHERE tenant_id=? AND ai_server_id=?"
                             " AND source_uuid=?",
                             (site["tenant_id"], server_id, fields["source_uuid"])).fetchone()
          if row:
              event_id = row["id"]
              sets = ",".join("%s=?" % k for k in fields)
              conn.execute("UPDATE events SET %s WHERE id=?" % sets,
                           tuple(fields.values()) + (event_id,))
          else:
              fields["created_at"] = e.get("created_at") or ts
              cur = conn.execute(
                  "INSERT INTO events (%s) VALUES (%s)"
                  % (",".join(fields), ",".join("?" * len(fields))), tuple(fields.values()))
              event_id = cur.lastrowid
              face_privacy.capture_event(conn,event_id,site['tenant_id'],fields['created_at'])
              minimax.enqueue_new_event(conn,event_id,site['tenant_id'],fields['created_at'])

          objs = e.get("objects") or []
          if objs:
              conn.execute("DELETE FROM event_objects WHERE event_id=?", (event_id,))
              for o in objs[:60]:
                  if not isinstance(o, dict):
                      continue
                  conn.execute(
                      "INSERT INTO event_objects (tenant_id, event_id, source_msg,"
                      " object_index, object_id, object_type, confidence_score, bbox_x,"
                      " bbox_y, bbox_width, bbox_height, triggered_types, metadata,"
                      " created_at) VALUES (?,?,'sync',?,?,?,?,?,?,?,?,?,?,?)",
                      (site["tenant_id"], event_id, o.get("object_index"), o.get("object_id"),
                       o.get("object_type"), o.get("confidence_score"), o.get("bbox_x"),
                       o.get("bbox_y"), o.get("bbox_width"), o.get("bbox_height"),
                       o.get("triggered_types"), o.get("metadata"), ts))
          notifications.enqueue_event(conn, event_id)
          if oid is not None:
              accepted.append(oid)

      conn.execute("UPDATE edge_sites SET status='online', last_sync_at=?, last_remote_ip=?,"
                   " events_received=events_received+? WHERE id=?",
                   (ts, auth.client_ip(request), len(accepted), site["id"]))
      conn.commit()
    finally:
        db.write_lock.release()
    bus.publish("sync.received", site["tenant_id"],
                {"site": site["name"], "events": len(accepted)})
    return {"ok": True, "accepted": accepted}


@app.post("/api/v1/sync/media/{site_key}")
async def sync_media(site_key: str, request: Request):
    """接收現場機補傳的截圖與短片，按 origin_event_id 掛回對應事件。"""
    site = _resolve_edge(site_key, request)
    cap = cfg["security"]["max_file_bytes"]
    sid, bin_path, fh = ingest.open_file_spool(cfg["storage"]["spool_dir"])
    total = 0
    try:
        async for chunk in request.stream():
            total += len(chunk)
            if total > cap:
                ingest.abort_file_spool(bin_path, fh)
                raise HTTPException(status_code=413, detail="file too large")
            fh.write(chunk)
        fh.close()
    except HTTPException:
        raise
    except Exception:
        ingest.abort_file_spool(bin_path, fh)
        raise HTTPException(status_code=500, detail="write failed")
    if total == 0:
        ingest.abort_file_spool(bin_path, fh)
        return {"ok": True, "note": "empty"}

    conn = db.get()
    with db.write_lock:
        server_id = _edge_server(conn, site)
    oid = request.headers.get("x-origin-event-id")
    uuid = request.headers.get("x-source-uuid")
    row = None
    if oid:
        row = conn.execute("SELECT id FROM events WHERE origin_site_key=? AND origin_event_id=?",
                           (site_key, oid)).fetchone()
    if row is None and uuid:
        row = conn.execute("SELECT id FROM events WHERE ai_server_id=? AND source_uuid=?",
                           (server_id, uuid)).fetchone()

    info, err = media_mod.commit_file(cfg["storage"]["media_dir"], bin_path,
                                      site["tenant_id"], server_id,
                                      set(cfg["security"]["allowed_media_mime"]), cap)
    ts = db.now_iso()
    if err:
        log.warning("拒收現場機媒體 site=%s: %s", site["name"], err)
        return {"ok": False, "detail": err}

    mtype = request.headers.get("x-media-type") or info["media_type"]
    # 相同雜湊只會實際儲存一份檔案，但不同事件可各自有一筆記錄指向它
    with db.writing() as w:
        dup = w.execute("SELECT id FROM event_media WHERE ai_server_id=? AND checksum=?"
                        " AND (event_id IS ? OR event_id IS NULL)",
                        (server_id, info["checksum"],
                         row["id"] if row else None)).fetchone()
        if dup:
            media_id = dup["id"]
            if row:
                w.execute("UPDATE event_media SET event_id=?, media_type=? WHERE id=?",
                          (row["id"], mtype, media_id))
        else:
            cur = w.execute(
                "INSERT INTO event_media (tenant_id, event_id, ai_server_id, media_type,"
                " storage_key, mime_type, file_size, checksum, upload_status, sync_state,"
                " received_at, created_at) VALUES (?,?,?,?,?,?,?,?,'stored','remote',?,?)",
                (site["tenant_id"], row["id"] if row else None, server_id, mtype,
                 info["storage_key"], info["mime_type"], info["file_size"],
                 info["checksum"], ts, ts))
            media_id = cur.lastrowid
        if row:
            col = "video_status" if mtype == "video" else "snapshot_status"
            w.execute("UPDATE events SET %s='ready' WHERE id=?" % col, (row["id"],))
        w.execute("UPDATE edge_sites SET last_sync_at=?, media_received=media_received+1"
                  " WHERE id=?", (ts, site["id"]))
        w.commit()
    received_media = db.get().execute("SELECT * FROM event_media WHERE id=?", (media_id,)).fetchone()
    face_privacy.capture_media(db.get(),received_media,ts)
    db.get().commit()
    if received_media is not None and face_privacy.enabled(received_media):
        face_privacy.request(db.get(), received_media, cfg)
    elif received_media is not None and mtype == "video":
        video_playback.request(db.get(), received_media, cfg)
    return {"ok": True, "media_id": media_id}


@app.get("/api/v1/sync/status")
async def sync_status(request: Request):
    """現場機：查看本機尚有多少未傳送。雲端：查看各現場機的最後同步時間。"""
    u = auth.current_user(request)
    out = {"role": cfg["role"]}
    if cfg["role"] == "edge":
        out.update(sync.status())
        out["site_name"] = cfg["edge"].get("site_name")
        out["upstream_url"] = cfg["edge"].get("upstream_url") or None
        rows = db.get().execute(
            "SELECT ok, events_sent, media_sent, detail, created_at FROM sync_log"
            " ORDER BY id DESC LIMIT 20").fetchall()
        out["recent"] = [dict(r) for r in rows]
    else:
        where, vals = auth.tenant_filter(u)
        rows = db.get().execute(
            "SELECT id, name, status, last_sync_at, events_received, media_received"
            " FROM edge_sites WHERE %s ORDER BY id" % where, vals).fetchall()
        out["edge_sites"] = [dict(r) for r in rows]
    return out


@app.post("/api/v1/sync/run")
async def sync_run(request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    if cfg["role"] != "edge":
        raise HTTPException(status_code=400, detail="只有現場機可以手動同步")
    ev, md = await asyncio.to_thread(sync.run_once, cfg)
    return {"ok": True, "events": ev, "media": md, **sync.status()}


@app.get("/api/v1/edge-sites")
async def list_edge_sites(request: Request):
    u = auth.current_user(request)
    where, vals = auth.tenant_filter(u)
    rows = db.get().execute("SELECT * FROM edge_sites WHERE %s ORDER BY id" % where,
                            vals).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if u["role"] in auth.ROLE_CAN_ADMIN:
            d["sync_url"] = "%s/api/v1/sync/events/%s" % (
                cfg["server"]["base_url"].rstrip("/"), d["site_key"])
        else:
            d["site_key"] = d["site_key"][:6] + "…"
        out.append(d)
    return {"edge_sites": out}


@app.post("/api/v1/edge-sites")
async def create_edge_site(request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    b = await request.json()
    tid = auth.resolve_tenant(u, b.get("tenant_id"))
    name = (b.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 必填")
    key = secrets.token_urlsafe(32)
    cur = db.get().execute(
        "INSERT INTO edge_sites (tenant_id, site_id, name, site_key, note, created_at)"
        " VALUES (?,?,?,?,?,?)", (tid, b.get("site_id"), name, key, b.get("note"),
                                 db.now_iso()))
    db.get().commit()
    db.audit(tid, u["id"], "edge_site.create", "edge_site", cur.lastrowid, name,
             auth.client_ip(request))
    return {"ok": True, "id": cur.lastrowid, "site_key": key,
            "upstream_url": cfg["server"]["base_url"].rstrip("/")}


# ================================================================ 認證

def _face_access(user):
    granted = bool(user.get("face_privacy_access") and user.get("tenant_id") is not None)
    return {"face_privacy_access": granted,
            "can_manage_face_privacy": user["role"] in auth.ROLE_CAN_ADMIN or granted,
            "minimax_access":bool(user.get('minimax_access') and user.get('tenant_id') is not None),
            "can_manage_minimax":minimax.can_manage(user)}


def _face_grant(body, role):
    value = body.get("face_privacy_access", False)
    if not (type(value) is bool or type(value) is int and value in (0, 1)):
        raise HTTPException(400, "人臉馬賽克權限格式不正確")
    if value and role in auth.ROLE_SUPER:
        raise HTTPException(400, "跨客戶帳號不可授予客戶共用設定權限")
    return int(bool(value))


def _minimax_grant(body,role):
    value=body.get('minimax_access',False)
    if not (type(value) is bool or type(value) is int and value in (0,1)):
        raise HTTPException(400,'MiniMax 權限格式不正確')
    if value and role in auth.ROLE_SUPER:raise HTTPException(400,'跨客戶帳號不可授予客戶共用設定權限')
    return int(bool(value))

@app.post("/api/v1/auth/login")
async def api_login(request: Request):
    body = await request.json()
    sid, user = auth.login(body.get("username"), body.get("password"),
                           auth.client_ip(request), cfg["security"]["session_ttl_hours"])
    resp = JSONResponse({"ok": True, "user": {
        "id": user["id"], "username": user["username"], "role": user["role"],
        "display_name": user["display_name"], "tenant_id": user["tenant_id"],
        "must_change_password": bool(user["must_change_password"]), **_face_access(user)}})
    resp.set_cookie(auth.COOKIE, sid, httponly=True, samesite="lax",
                    max_age=cfg["security"]["session_ttl_hours"] * 3600,
                    secure=cfg["server"]["base_url"].startswith("https"))
    return resp


@app.post("/api/v1/auth/logout")
async def api_logout(request: Request):
    auth.logout(request.cookies.get(auth.COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.get("/api/v1/me")
async def api_me(request: Request):
    u = auth.current_user(request)
    return {"id": u["id"], "username": u["username"], "role": u["role"],
            "display_name": u["display_name"], "tenant_id": u["tenant_id"],
            "is_super": u["is_super"], "must_change_password": bool(u["must_change_password"]),
            "can_view_live": bool(u.get("can_view_live") or u["is_super"]), **_face_access(u)}


@app.post("/api/v1/me/password")
async def api_change_password(request: Request):
    u = auth.current_user(request)
    body = await request.json()
    if not db.verify_password(body.get("old") or "", u["password_hash"]):
        raise HTTPException(status_code=400, detail="舊密碼不正確")
    new = body.get("new") or ""
    if len(new) < 10:
        raise HTTPException(status_code=400, detail="新密碼至少 10 個字元")
    with db.writing() as w:
        w.execute("UPDATE users SET password_hash=?, must_change_password=0,"
                  " failed_attempts=0, locked_until=NULL WHERE id=?",
                  (db.hash_password(new), u["id"]))
        # 只登出其他裝置，保留目前這個工作階段
        w.execute("DELETE FROM sessions WHERE user_id=? AND id<>?", (u["id"], u["sid"]))
        w.commit()
    db.audit(u["tenant_id"], u["id"], "auth.password_change", "user", u["id"],
             None, auth.client_ip(request))
    return {"ok": True}


# ================================================================ 用戶管理

@app.get("/api/v1/users")
async def list_users(request: Request):
    """客戶管理員只看到自己客戶的用戶；系統管理員看到全部。"""
    u = auth.current_user(request)
    auth.require_admin(u)
    if u["is_super"]:
        where, vals = "1=1", []
    elif u["tenant_id"] is None:
        where, vals = "1=0", []
    else:
        where, vals = "us.tenant_id = ?", [u["tenant_id"]]
    rows = db.get().execute(
        "SELECT us.id, us.username, us.display_name, us.role, us.status, us.tenant_id,"
        " us.must_change_password, us.can_view_live, us.face_privacy_access, us.minimax_access, us.last_login_at, us.created_at,"
        " us.locked_until, us.failed_attempts,"
        " t.name AS tenant_name"
        " FROM users us LEFT JOIN tenants t ON t.id = us.tenant_id"
        " WHERE %s ORDER BY us.tenant_id, us.id" % where, vals).fetchall()
    return {"users": [dict(r) for r in rows],
            "assignable_roles": [{"code": c, "label": auth.ROLE_LABELS[c]}
                                 for c in auth.assignable_roles(u)],
            "can_pick_tenant": u["is_super"]}


@app.post("/api/v1/users")
async def create_user(request: Request):
    """建立用戶時必須綁定客戶，該用戶之後只看得到那個客戶的場地與事件。"""
    u = auth.current_user(request)
    auth.require_admin(u)
    b = await request.json()
    username = (b.get("username") or "").strip().lower()
    if len(username) < 3 or not username.replace("_", "").replace(".", "").isalnum():
        raise HTTPException(status_code=400, detail="帳號至少 3 個字元，只可用英數字、底線和點")
    role = (b.get("role") or "").strip()
    auth.check_role_assignable(u, role)
    face_grant = _face_grant(b, role)
    minimax_grant = _minimax_grant(b,role)

    # super_admin / support 是跨客戶角色，不綁客戶；其餘一定要綁
    if role in auth.ROLE_SUPER:
        tenant_id = None
    else:
        tenant_id = auth.resolve_tenant(u, b.get("tenant_id"))

    password = b.get("password") or secrets.token_urlsafe(9)
    if len(password) < 10:
        raise HTTPException(status_code=400, detail="密碼至少 10 個字元")
    if db.get().execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        raise HTTPException(status_code=400, detail="帳號已存在")

    with db.writing() as w:
        cur = w.execute(
            "INSERT INTO users (tenant_id, username, password_hash, display_name, role,"
            " status, must_change_password, face_privacy_access, minimax_access, created_at) VALUES (?,?,?,?,?,'active',1,?,?,?)",
            (tenant_id, username, db.hash_password(password),
             (b.get("display_name") or username).strip()[:100], role, face_grant, minimax_grant, db.now_iso()))
        w.commit()
    db.audit(tenant_id, u["id"], "user.create", "user", cur.lastrowid,
             "%s / %s" % (username, role), auth.client_ip(request))
    return {"ok": True, "id": cur.lastrowid, "username": username,
            "password": password, "tenant_id": tenant_id}


@app.patch("/api/v1/users/{user_id}")
async def update_user(user_id: int, request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    row = db.get().execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到用戶")
    # 客戶管理員只可以改自己客戶的用戶，而且改不到跨客戶角色的帳號
    if not u["is_super"]:
        if row["tenant_id"] != u["tenant_id"] or row["role"] in auth.ROLE_SUPER:
            raise HTTPException(status_code=404, detail="找不到用戶")
    b = await request.json()
    sets, vals = [], []
    if "display_name" in b:
        sets.append("display_name=?")
        vals.append((b["display_name"] or "").strip()[:100])
    if "role" in b:
        auth.check_role_assignable(u, b["role"])
        if u["id"] == user_id and b["role"] not in auth.ROLE_CAN_ADMIN:
            raise HTTPException(status_code=400, detail="不可以移除自己的管理權限")
        sets.append("role=?")
        vals.append(b["role"])
    if "can_view_live" in b:
        sets.append("can_view_live=?")
        vals.append(1 if b["can_view_live"] else 0)
    if "face_privacy_access" in b:
        sets.append("face_privacy_access=?")
        vals.append(_face_grant(b, b.get("role", row["role"])))
    elif b.get("role") in auth.ROLE_SUPER:
        sets.append("face_privacy_access=0")
    if 'minimax_access' in b:
        sets.append('minimax_access=?');vals.append(_minimax_grant(b,b.get('role',row['role'])))
    elif b.get('role') in auth.ROLE_SUPER:sets.append('minimax_access=0')
    if "status" in b:
        if u["id"] == user_id and b["status"] != "active":
            raise HTTPException(status_code=400, detail="不可以停用自己的帳號")
        sets.append("status=?")
        vals.append("active" if b["status"] == "active" else "disabled")
    # 解鎖：帳號連續登入失敗被鎖時使用
    if b.get("unlock"):
        sets += ["failed_attempts=0", "locked_until=NULL"]

    # 密碼可以由管理員自訂，或由系統產生隨機密碼
    newpw = None
    generated = False
    if b.get("new_password"):
        newpw = str(b["new_password"])
        if len(newpw) < 10:
            raise HTTPException(status_code=400, detail="密碼至少 10 個字元")
        # 管理員刻意設定的密碼，不必強制對方再改一次
        sets += ["password_hash=?", "must_change_password=0", "failed_attempts=0",
                 "locked_until=NULL"]
        vals.append(db.hash_password(newpw))
    elif b.get("reset_password"):
        newpw = secrets.token_urlsafe(9)
        generated = True
        sets += ["password_hash=?", "must_change_password=1", "failed_attempts=0",
                 "locked_until=NULL"]
        vals.append(db.hash_password(newpw))

    if not sets:
        return {"ok": True}
    with db.writing() as w:
        w.execute("UPDATE users SET %s WHERE id=?" % ",".join(sets), vals + [user_id])
        # 改了別人的密碼要把對方踢出去；改自己的話保留當前工作階段，
        # 否則管理員一改自己密碼就即刻被登出，非常礙事
        if b.get("status") == "disabled" or (newpw and user_id != u["id"]):
            w.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        w.commit()
    db.audit(row["tenant_id"], u["id"], "user.update", "user", user_id,
             ",".join(k for k in b if k != "new_password"), auth.client_ip(request))
    return {"ok": True, "password": newpw, "generated": generated}


# ================================================================ 租戶 / 場地 / 設備

@app.get("/api/v1/tenants")
async def list_tenants(request: Request):
    u = auth.current_user(request)
    if u["is_super"]:
        where, params = "1=1", []
    elif u["tenant_id"] is None:
        where, params = "1=0", []
    else:
        where, params = "id = ?", [u["tenant_id"]]
    rows = db.get().execute("SELECT * FROM tenants WHERE %s ORDER BY id" % where,
                            params).fetchall()
    return {"tenants": [dict(r) for r in rows]}


@app.post("/api/v1/tenants")
async def create_tenant(request: Request):
    u = auth.current_user(request)
    if u["role"] != "super_admin":
        raise HTTPException(status_code=403, detail="需要 super admin")
    b = await request.json()
    code = (b.get("code") or "").strip()
    name = (b.get("name") or "").strip()
    if not code or not name:
        raise HTTPException(status_code=400, detail="code 和 name 必填")
    try:
        cur = db.get().execute(
            "INSERT INTO tenants (code, name, status, media_retention_days, created_at)"
            " VALUES (?,?,'active',?,?)",
            (code, name, int(b.get("media_retention_days") or 90), db.now_iso()))
        db.get().commit()
    except Exception:
        raise HTTPException(status_code=400, detail="code 已存在")
    db.audit(cur.lastrowid, u["id"], "tenant.create", "tenant", cur.lastrowid,
             name, auth.client_ip(request))
    return {"ok": True, "id": cur.lastrowid}


@app.get("/api/v1/sites")
async def list_sites(request: Request):
    u = auth.current_user(request)
    where, params = auth.tenant_filter(u)
    rows = db.get().execute("SELECT * FROM sites WHERE %s ORDER BY id" % where,
                            params).fetchall()
    return {"sites": [dict(r) for r in rows]}


@app.post("/api/v1/sites")
async def create_site(request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    b = await request.json()
    tid = auth.resolve_tenant(u, b.get("tenant_id"))
    cur = db.get().execute(
        "INSERT INTO sites (tenant_id, code, name, address, timezone, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (tid, (b.get("code") or "").strip(), (b.get("name") or "").strip(),
         b.get("address"), b.get("timezone") or "Asia/Hong_Kong", db.now_iso()))
    db.get().commit()
    return {"ok": True, "id": cur.lastrowid}


@app.get("/api/v1/devices")
async def list_devices(request: Request):
    u = auth.current_user(request)
    where, params = auth.tenant_filter(u, "s")
    rows = db.get().execute(
        "SELECT s.*, t.name AS tenant_name, si.name AS site_name,"
        " (SELECT COUNT(*) FROM cameras c WHERE c.ai_server_id=s.id) AS camera_count"
        " FROM ai_servers s LEFT JOIN tenants t ON t.id=s.tenant_id"
        " LEFT JOIN sites si ON si.id=s.site_id WHERE %s ORDER BY s.id" % where,
        params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        # 原廠帳密永不外傳，只回報有沒有設定過
        d["live_password_set"] = bool(d.pop("live_password", None))
        if u["role"] not in auth.ROLE_CAN_ADMIN:
            d.pop("live_username", None)
        # 金鑰只給管理員看，其餘角色一律遮蔽
        if u["role"] in auth.ROLE_CAN_ADMIN:
            d["ingest_events_url"] = "%s/api/v1/ingest/events/%s" % (
                cfg["server"]["base_url"].rstrip("/"), d["device_key"])
            d["ingest_files_url"] = "%s/api/v1/ingest/files/%s" % (
                cfg["server"]["base_url"].rstrip("/"), d["device_key"])
            base = cfg["server"]["base_url"].rstrip("/")
            d["compat_events_url"] = "%s/api/push.php?key=%s" % (base, d["compat_key"] or "")
            d["compat_files_url"] = "%s/api/filepush.php?key=%s" % (base, d["compat_key"] or "")
        else:
            d["device_key"] = d["device_key"][:6] + "…"
        out.append(d)
    return {"devices": out}


@app.post("/api/v1/devices")
async def create_device(request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    b = await request.json()
    tid = auth.resolve_tenant(u, b.get("tenant_id"))
    name = (b.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 必填")
    key = secrets.token_urlsafe(32)
    compat = secrets.token_hex(14)      # 相容路由用，純十六進位無特殊字元
    cur = db.get().execute(
        "INSERT INTO ai_servers (tenant_id, site_id, name, vendor, model, device_key,"
        " compat_key, ip_allowlist, admin_base_url, media_base_url, note, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (tid, b.get("site_id"), name, b.get("vendor") or "vlm", b.get("model"), key,
         compat, b.get("ip_allowlist"), b.get("admin_base_url"), b.get("media_base_url"),
         b.get("note"), db.now_iso()))
    db.get().commit()
    db.audit(tid, u["id"], "device.create", "ai_server", cur.lastrowid, name,
             auth.client_ip(request))
    base = cfg["server"]["base_url"].rstrip("/")
    return {"ok": True, "id": cur.lastrowid, "device_key": key,
            "ingest_events_url": "%s/api/v1/ingest/events/%s" % (base, key),
            "ingest_files_url": "%s/api/v1/ingest/files/%s" % (base, key),
            "compat_events_url": "%s/api/push.php?key=%s" % (base, compat),
            "compat_files_url": "%s/api/filepush.php?key=%s" % (base, compat)}


@app.post("/api/v1/devices/{device_id}/rotate-key")
async def rotate_key(device_id: int, request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    row = db.get().execute("SELECT * FROM ai_servers WHERE id=?", (device_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到設備")
    auth.assert_tenant(u, row["tenant_id"])
    key = secrets.token_urlsafe(32)
    compat = secrets.token_hex(14)
    db.get().execute("UPDATE ai_servers SET device_key=?, compat_key=?,"
                     " device_key_rotated_at=? WHERE id=?",
                     (key, compat, db.now_iso(), device_id))
    db.get().commit()
    db.audit(row["tenant_id"], u["id"], "device.rotate_key", "ai_server", device_id,
             None, auth.client_ip(request))
    base = cfg["server"]["base_url"].rstrip("/")
    return {"ok": True, "device_key": key,
            "ingest_events_url": "%s/api/v1/ingest/events/%s" % (base, key),
            "ingest_files_url": "%s/api/v1/ingest/files/%s" % (base, key),
            "compat_events_url": "%s/api/push.php?key=%s" % (base, compat),
            "compat_files_url": "%s/api/filepush.php?key=%s" % (base, compat)}


@app.patch("/api/v1/devices/{device_id}")
async def update_device(device_id: int, request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    row = db.get().execute("SELECT * FROM ai_servers WHERE id=?", (device_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到設備")
    auth.assert_tenant(u, row["tenant_id"])
    b = await request.json()
    allowed = ("name", "site_id", "model", "ip_allowlist", "admin_base_url",
               "media_base_url", "note", "live_enabled", "live_base_url",
               "live_sip", "live_username", "live_password")
    sets, vals = [], []
    for k in allowed:
        if k in b:
            sets.append("%s=?" % k)
            vals.append(b[k])
    if sets:
        db.get().execute("UPDATE ai_servers SET %s WHERE id=?" % ",".join(sets),
                         vals + [device_id])
        db.get().commit()
    return {"ok": True}


@app.delete("/api/v1/devices/{device_id}")
async def delete_device(device_id: int, request: Request, purge: int = 0):
    """刪除 AI Server。

    設備底下可能已累積事件、鏡頭與媒體檔案。預設不會直接刪除，而是先回報
    影響範圍讓操作者確認；帶 purge=1 才真正連同資料一併刪除。
    這樣可以避免手一滑就把一個場地的全部歷史記錄清空。
    """
    u = auth.current_user(request)
    auth.require_admin(u)
    conn = db.get()
    row = conn.execute("SELECT * FROM ai_servers WHERE id=?", (device_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到設備")
    auth.assert_tenant(u, row["tenant_id"])
    if row["vendor"] == "edge":
        raise HTTPException(status_code=400,
                            detail="這是現場機的佔位設備，請在「現場機」頁面移除該場地")

    def n(sql):
        return conn.execute(sql, (device_id,)).fetchone()["c"]

    counts = {
        "events": n("SELECT COUNT(*) c FROM events WHERE ai_server_id=?"),
        "cameras": n("SELECT COUNT(*) c FROM cameras WHERE ai_server_id=?"),
        "media": n("SELECT COUNT(*) c FROM event_media WHERE ai_server_id=?"),
    }
    if not purge and any(counts.values()):
        return JSONResponse({"ok": False, "need_confirm": True, "counts": counts,
                             "name": row["name"]}, status_code=409)

    with db.writing() as w:
        media_rows = w.execute("SELECT id,storage_key FROM event_media WHERE ai_server_id=?",
                               (device_id,)).fetchall()
        video_playback.cancel([m["id"] for m in media_rows])
        removed = _remove_media_files(w, media_rows)
        w.execute("DELETE FROM event_objects WHERE event_id IN"
                  " (SELECT id FROM events WHERE ai_server_id=?)", (device_id,))
        w.execute("DELETE FROM event_actions WHERE event_id IN"
                  " (SELECT id FROM events WHERE ai_server_id=?)", (device_id,))
        for t in ("event_media", "events", "cameras", "device_heartbeats",
                  "device_status_log", "ingest_raw_log"):
            w.execute("DELETE FROM %s WHERE ai_server_id=?" % t, (device_id,))
        w.execute("DELETE FROM ai_servers WHERE id=?", (device_id,))
        w.commit()

    db.audit(row["tenant_id"], u["id"], "device.delete", "ai_server", device_id,
             "%s（事件 %d、鏡頭 %d、媒體 %d，實際刪檔 %d）"
             % (row["name"], counts["events"], counts["cameras"], counts["media"], removed),
             auth.client_ip(request))
    log.warning("已刪除 AI Server #%s %s，連同 %s", device_id, row["name"], counts)
    return {"ok": True, "deleted": counts, "files_removed": removed}


@app.get("/api/v1/devices/{device_id}/health")
async def device_health(device_id: int, request: Request):
    u = auth.current_user(request)
    conn = db.get()
    row = conn.execute("SELECT * FROM ai_servers WHERE id=?", (device_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到設備")
    auth.assert_tenant(u, row["tenant_id"])
    hb = conn.execute("SELECT received_at, msg_time_ms, remote_ip FROM device_heartbeats"
                      " WHERE ai_server_id=? ORDER BY id DESC LIMIT 30",
                      (device_id,)).fetchall()
    st = conn.execute("SELECT status, note, changed_at FROM device_status_log"
                      " WHERE ai_server_id=? ORDER BY id DESC LIMIT 50",
                      (device_id,)).fetchall()
    counts = conn.execute(
        "SELECT COUNT(*) c FROM events WHERE ai_server_id=? AND event_time_ms > ?",
        (device_id, int((time.time() - 86400) * 1000))).fetchone()["c"]
    return {"device": dict(row) if u["role"] in auth.ROLE_CAN_ADMIN else
            {k: row[k] for k in row.keys() if k != "device_key"},
            "heartbeats": [dict(r) for r in hb],
            "status_log": [dict(r) for r in st],
            "events_24h": counts}


@app.get("/api/v1/cameras")
async def list_cameras(request: Request, ai_server_id: int = None):
    u = auth.current_user(request)
    where, params = auth.tenant_filter(u, "c")
    sql = ("SELECT c.*, s.name AS server_name FROM cameras c"
           " LEFT JOIN ai_servers s ON s.id=c.ai_server_id WHERE %s" % where)
    if ai_server_id:
        sql += " AND c.ai_server_id = ?"
        params = params + [ai_server_id]
    rows = db.get().execute(sql + " ORDER BY c.ai_server_id, c.id", params).fetchall()
    return {"cameras": [dict(r) for r in rows]}


@app.patch("/api/v1/cameras/{camera_id}")
async def update_camera(camera_id: int, request: Request):
    u = auth.current_user(request)
    auth.require_admin(u)
    row = db.get().execute("SELECT * FROM cameras WHERE id=?", (camera_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到攝像機")
    auth.assert_tenant(u, row["tenant_id"])
    b = await request.json()
    sets, vals = [], []
    for k in ("display_name", "site_id", "enabled"):
        if k in b:
            sets.append("%s=?" % k)
            vals.append(b[k])
    if "tags" in b:
        sets.append("tags=?")
        vals.append(db.jdump(b["tags"]))
    if sets:
        db.get().execute("UPDATE cameras SET %s WHERE id=?" % ",".join(sets),
                         vals + [camera_id])
        db.get().commit()
    return {"ok": True}


# ================================================================ 事件

def _event_query(u, params):
    where, vals = auth.tenant_filter(u, "e")
    clauses = [where]
    for key, col in (("ai_server_id", "e.ai_server_id"), ("camera_id", "e.camera_id"),
                     ("site_id", "e.site_id"), ("status", "e.status"),
                     ("review_status", "e.review_status"), ("severity", "e.severity")):
        v = params.get(key)
        if v not in (None, "", "all"):
            clauses.append("%s = ?" % col)
            vals.append(v)
    if params.get("from_ms"):
        clauses.append("e.event_time_ms >= ?")
        vals.append(int(params["from_ms"]))
    if params.get("to_ms"):
        clauses.append("e.event_time_ms <= ?")
        vals.append(int(params["to_ms"]))
    if params.get("event_type"):
        clauses.append("e.event_types LIKE ?")
        vals.append("%%%s%%" % params["event_type"])
    if params.get("has_snapshot") == "1":
        clauses.append("e.snapshot_status = 'ready'")
    if params.get("has_video") == "1":
        clauses.append("e.video_status = 'ready'")
    if params.get("q"):
        clauses.append("(e.camera_name LIKE ? OR e.source_uuid LIKE ?"
                       " OR e.event_types LIKE ? OR e.description LIKE ?)")
        like = "%%%s%%" % params["q"]
        vals += [like, like, like, like]
    return " AND ".join(clauses), vals


@app.get("/api/v1/events")
async def list_events(request: Request, limit: int = Query(50, ge=1, le=500),
                      offset: int = Query(0, ge=0)):
    u = auth.current_user(request)
    where, vals = _event_query(u, dict(request.query_params))
    conn = db.get()
    total = conn.execute("SELECT COUNT(*) c FROM events e WHERE %s" % where,
                         vals).fetchone()["c"]
    rows = conn.execute(
        "SELECT e.*, c.display_name AS camera_display_name, s.name AS server_name"
        " FROM events e LEFT JOIN cameras c ON c.id=e.camera_id"
        " LEFT JOIN ai_servers s ON s.id=e.ai_server_id"
        " WHERE %s ORDER BY e.event_time_ms DESC, e.id DESC LIMIT ? OFFSET ?" % where,
        vals + [limit, offset]).fetchall()
    return {"total": total, "events": [_event_brief(conn, r) for r in rows]}


def _event_brief(conn, r):
    d = {k: r[k] for k in ("id", "source_uuid", "source_vid", "camera_name", "camera_id",
                           "ai_server_id", "site_id", "event_time", "event_time_ms",
                           "status", "review_status", "severity", "snapshot_status",
                           "video_status", "object_count", "max_score", "description")}
    d["event_types"] = db.jload(r["event_types"], [])
    d["english"] = event_translation.brief(conn, r)
    d["camera_label"] = r["camera_display_name"] or r["camera_name"] or r["source_vid"]
    d["server_name"] = r["server_name"]
    snap = conn.execute(
        "SELECT id FROM event_media WHERE event_id=? AND tenant_id=? AND media_type='snapshot'"
        " AND upload_status='stored' ORDER BY id LIMIT 1", (r["id"], r["tenant_id"])).fetchone()
    d["snapshot_media_id"] = snap["id"] if snap else None
    d["privacy"] = face_privacy.event_policy(r['id'],r["tenant_id"],conn)
    d['minimax']=minimax.brief(conn,r['id'],r['tenant_id'])
    d["snapshot_privacy_version"] = d["privacy"]["version"]
    d["snapshot_url"] = ("/media/%d?pv=%d" % (snap["id"], d["privacy"]["version"])) if snap else None
    return d


async def _english_ids(request):
    body = await request.body()
    if len(body) > 4096:
        raise HTTPException(status_code=413, detail="payload too large")
    try:
        value = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(status_code=400, detail="invalid JSON")
    ids = value.get("event_ids") if isinstance(value, dict) else None
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 50 or
            any(type(i) is not int or not 0 < i <= 9223372036854775807 for i in ids)):
        raise HTTPException(status_code=400, detail="event_ids must contain 1 to 50 positive integers")
    if "retry_failed" in value and type(value["retry_failed"]) is not bool:
        raise HTTPException(status_code=400, detail="retry_failed must be a boolean")
    return list(dict.fromkeys(ids)), value.get("retry_failed") is True


def _english_result(conn, rows, retry_failed=False):
    return {"events": [{"id": row["id"], "event_types": db.jload(row["event_types"], []),
                        "description": row["description"],
                        "english": event_translation.request(conn, row, retry_failed=retry_failed)} for row in rows]}


@app.post("/api/v1/events/english")
async def events_english(request: Request):
    user = auth.current_user(request)
    ids, retry_failed = await _english_ids(request)
    where, params = auth.tenant_filter(user)
    conn = db.get()
    rows = conn.execute("SELECT * FROM events WHERE %s AND id IN (%s)" %
                        (where, ",".join("?" for _ in ids)), params + ids).fetchall()
    return _english_result(conn, rows, retry_failed)


@app.get("/api/v1/events/export.csv")
async def export_events(request: Request):
    u = auth.current_user(request)
    where, vals = _event_query(u, dict(request.query_params))
    rows = db.get().execute(
        "SELECT e.*, s.name AS server_name, si.name AS site_name FROM events e"
        " LEFT JOIN ai_servers s ON s.id=e.ai_server_id"
        " LEFT JOIN sites si ON si.id=e.site_id"
        " WHERE %s ORDER BY e.event_time_ms DESC LIMIT 50000" % where, vals).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    # 匯出給客戶的報表：不含原廠 UUID 等內部識別碼
    admin = u["role"] in auth.ROLE_CAN_ADMIN or u["is_super"]
    head = ["事件編號", "時間", "地點", "攝像機", "事件類型", "AI 描述",
            "狀態", "處理狀態", "嚴重程度", "圖片", "影片"]
    if admin:
        head += ["分析主機", "原廠 UUID"]
    w.writerow(head)
    ST = {"triggered": "偵測中", "snapshot_ready": "已取得圖片", "ended": "已結束",
          "video_ready": "已取得影片", "completed": "已完成",
          "incomplete": "缺少圖片或影片"}
    RV = {"pending": "未處理", "acknowledged": "已確認", "resolved": "已完成",
          "false_alarm": "誤報"}
    for r in rows:
        row = [r["id"], r["event_time"] or "", r["site_name"] or "",
               r["camera_name"] or "",
               "/".join(db.jload(r["event_types"], [])), r["description"] or "",
               ST.get(r["status"], r["status"]),
               RV.get(r["review_status"], r["review_status"]), r["severity"],
               "有" if r["snapshot_status"] == "ready" else "無",
               "有" if r["video_status"] == "ready" else "無"]
        if admin:
            row += [r["server_name"] or "", r["source_uuid"]]
        w.writerow(row)
    data = "\ufeff" + buf.getvalue()          # UTF-8 BOM，Excel 直開不亂碼
    fname = "aiep_events_%s.csv" % time.strftime("%Y%m%d_%H%M%S")
    return Response(content=data.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % fname})


@app.get("/api/v1/events/{event_id}")
async def get_event(event_id: int, request: Request):
    u = auth.current_user(request)
    conn = db.get()
    r = conn.execute(
        "SELECT e.*, c.display_name AS camera_display_name, s.name AS server_name,"
        " s.admin_base_url, si.name AS site_name"
        " FROM events e LEFT JOIN cameras c ON c.id=e.camera_id"
        " LEFT JOIN ai_servers s ON s.id=e.ai_server_id"
        " LEFT JOIN sites si ON si.id=e.site_id WHERE e.id=?",
        (event_id,)).fetchone()
    if r is None:
        raise HTTPException(status_code=404, detail="找不到事件")
    auth.assert_tenant(u, r["tenant_id"])
    d = _event_brief(conn, r)
    d.update({"start_time": r["start_time"], "end_time": r["end_time"],
              "site_name": r["site_name"],
              "camera_tags": db.jload(r["camera_tags"], []),
              "snapshot_source_path": r["snapshot_source_path"],
              "video_source_path": r["video_source_path"],
              "msg_flags": db.jload(r["msg_flags"], {}),
              "admin_base_url": r["admin_base_url"],
              "resolution": r["resolution"],
              "created_at": r["created_at"], "updated_at": r["updated_at"]})
    image_private = bool(d["privacy"]["image_enabled"])
    if not image_private and (u["role"] in auth.ROLE_CAN_ADMIN or u["is_super"]):
        d["raw_payload"] = db.jload(r["raw_payload"], {})
    objs = conn.execute("SELECT * FROM event_objects WHERE event_id=? ORDER BY object_index",
                        (event_id,)).fetchall()
    d["objects"] = [{**dict(o), "triggered_types": db.jload(o["triggered_types"], []),
                     "metadata": None if image_private else db.jload(o["metadata"], None)} for o in objs]
    mediarows = conn.execute(
        "SELECT * FROM event_media WHERE event_id=? AND tenant_id=? ORDER BY id",
        (event_id, r["tenant_id"])).fetchall()
    secret = cfg["security"]["session_secret"]
    ttl = cfg["security"]["media_url_ttl_seconds"]
    d["media"] = []
    for m in mediarows:
        md = {key: m[key] for key in ("id", "media_type", "mime_type", "file_size", "checksum",
                                      "upload_status", "original_path", "received_at")}
        if m["upload_status"] == "stored":
            exp, sig = media_mod.sign_media(secret, m["id"], r["tenant_id"], ttl)
            captured=face_privacy.media_policy(m,conn)
            md["url"] = "/media/%d?t=%d&e=%d&s=%s&pv=%d" % (m["id"], r["tenant_id"], exp, sig, captured["version"])
            if face_privacy.enabled(m):
                md["privacy"] = face_privacy.request(conn, m, cfg)
            else:
                md["privacy"] = {"enabled": False, "version": captured["version"]}
            if m["media_type"] == "video":
                state = _media_playback_state(conn, m)
                links = _playback_links(m, state)
                md.update(original_url=md["url"], playback_url=links["playback_url"],
                          viewer_url=links["viewer_url"], playback=state)
        d["media"].append(md)
    acts = conn.execute(
        "SELECT a.*, u.display_name, u.username FROM event_actions a"
        " LEFT JOIN users u ON u.id=a.user_id WHERE a.event_id=? ORDER BY a.id",
        (event_id,)).fetchall()
    d["actions"] = [dict(a) for a in acts]
    return d


async def _act(event_id, request, action, review_status=None):
    u = auth.current_user(request)
    auth.require_write(u)
    conn = db.get()
    r = conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if r is None:
        raise HTTPException(status_code=404, detail="找不到事件")
    auth.assert_tenant(u, r["tenant_id"])
    try:
        b = await request.json()
    except Exception:
        b = {}
    comment = (b.get("comment") or "").strip()[:2000] or None
    ts = db.now_iso()
    if review_status == "acknowledged":
        conn.execute("UPDATE events SET review_status=?, acknowledged_by=?,"
                     " acknowledged_at=?, updated_at=? WHERE id=?",
                     (review_status, u["id"], ts, ts, event_id))
    elif review_status in ("resolved", "false_alarm"):
        conn.execute("UPDATE events SET review_status=?, resolved_by=?, resolved_at=?,"
                     " resolution=?, updated_at=? WHERE id=?",
                     (review_status, u["id"], ts, comment, ts, event_id))
    conn.execute("INSERT INTO event_actions (tenant_id, event_id, user_id, action,"
                 " comment, created_at) VALUES (?,?,?,?,?,?)",
                 (r["tenant_id"], event_id, u["id"], action, comment, ts))
    conn.commit()
    db.audit(r["tenant_id"], u["id"], "event." + action, "event", event_id,
             comment, auth.client_ip(request))
    bus.publish("event." + (review_status or action), r["tenant_id"],
                {"event_id": event_id, "by": u["display_name"] or u["username"]})
    return {"ok": True}


@app.post("/api/v1/events/{event_id}/acknowledge")
async def ack_event(event_id: int, request: Request):
    return await _act(event_id, request, "acknowledge", "acknowledged")


@app.post("/api/v1/events/{event_id}/resolve")
async def resolve_event(event_id: int, request: Request):
    return await _act(event_id, request, "resolve", "resolved")


@app.post("/api/v1/events/{event_id}/false-alarm")
async def false_alarm(event_id: int, request: Request):
    return await _act(event_id, request, "false_alarm", "false_alarm")


@app.post("/api/v1/events/{event_id}/comments")
async def comment_event(event_id: int, request: Request):
    return await _act(event_id, request, "comment", None)


def _remove_media_files(conn, rows):
    """Remove copies under the publish lock, retaining any shared original."""
    ids = [row["id"] for row in rows]
    if not ids:
        return 0
    face_privacy.cancel(ids)
    paths = set(video_playback.cleanup_paths(conn, ids, cfg))
    paths.update(face_privacy.cleanup_paths(conn, ids, cfg))
    selected = set(ids)
    for row in rows:
        key = row["storage_key"]
        if not key or any(other["id"] not in selected for other in conn.execute(
                "SELECT id FROM event_media WHERE storage_key=?", (key,))):
            continue
        try:
            paths.add(media_mod.abs_path(cfg["storage"]["media_dir"], key))
        except ValueError:
            pass
    removed = 0
    for path in paths:
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed


def _delete_events(u, ids, request):
    """刪除事件本體、關聯物件、處理記錄與媒體檔（連磁碟實體檔一併清除）。

    只限管理員。每宗事件都逐一核對租戶，跨租戶的 id 一律當作不存在，
    避免用一個 bulk 請求試探別家客戶的事件編號。
    """
    auth.require_admin(u)
    ids = sorted({int(i) for i in ids if i is not None})
    if not ids:
        raise HTTPException(status_code=400, detail="沒有指定事件")
    if len(ids) > 500:
        raise HTTPException(status_code=400, detail="一次最多刪除 500 宗")
    conn = db.get()
    marks = ",".join("?" * len(ids))
    rows = conn.execute("SELECT id, tenant_id, source_uuid FROM events WHERE id IN (%s)"
                        % marks, ids).fetchall()
    ok_rows = []
    for r in rows:
        try:
            auth.assert_tenant(u, r["tenant_id"])
            ok_rows.append(r)
        except HTTPException:
            continue
    found = [r["id"] for r in ok_rows]
    if not found:
        raise HTTPException(status_code=404, detail="找不到事件")
    fmarks = ",".join("?" * len(found))

    with db.writing() as w:
        media_rows = w.execute("SELECT id,storage_key FROM event_media WHERE event_id IN (%s)"
                                % fmarks, found).fetchall()
        video_playback.cancel([m["id"] for m in media_rows])
        removed = _remove_media_files(w, media_rows)
        for t in ("event_objects", "event_actions", "event_media"):
            w.execute("DELETE FROM %s WHERE event_id IN (%s)" % (t, fmarks), found)
        w.execute("DELETE FROM events WHERE id IN (%s)" % fmarks, found)
        w.commit()

    ip = auth.client_ip(request)
    by_tenant = {}
    for r in ok_rows:
        by_tenant.setdefault(r["tenant_id"], []).append(r["id"])
    for tid, tids in by_tenant.items():
        db.audit(tid, u["id"], "event.delete", "event",
                 tids[0] if len(tids) == 1 else None,
                 "刪除 %d 宗事件（媒體 %d 個，實際刪檔 %d）：%s"
                 % (len(tids), len(media_rows), removed,
                    ",".join(str(i) for i in tids[:50]) + ("…" if len(tids) > 50 else "")),
                 ip)
        bus.publish("event.deleted", tid,
                    {"event_ids": tids, "by": u["display_name"] or u["username"]})
    log.warning("用戶 #%s 刪除 %d 宗事件，媒體檔 %d 個", u["id"], len(found), removed)
    return {"ok": True, "deleted": len(found), "media_removed": len(media_rows),
            "files_removed": removed,
            "not_found": [i for i in ids if i not in found]}


@app.delete("/api/v1/events/{event_id}")
async def delete_event(event_id: int, request: Request):
    u = auth.current_user(request)
    return _delete_events(u, [event_id], request)


@app.post("/api/v1/events/bulk-delete")
async def bulk_delete_events(request: Request):
    """一次刪除多宗事件。Body: {"ids": [1,2,3]}"""
    u = auth.current_user(request)
    try:
        b = await request.json()
    except Exception:
        b = {}
    ids = b.get("ids") if isinstance(b, dict) else None
    if not isinstance(ids, list):
        raise HTTPException(status_code=400, detail="請提供 ids 陣列")
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="ids 必須是整數")
    return _delete_events(u, ids, request)


# ================================================================ Dashboard

@app.get("/api/v1/dashboard/summary")
async def dashboard(request: Request):
    u = auth.current_user(request)
    where, vals = auth.tenant_filter(u, "e")
    conn = db.get()
    day_ms = int((time.time() - 86400) * 1000)

    def one(sql, extra=()):
        return conn.execute(sql, vals + list(extra)).fetchone()["c"]

    today = one("SELECT COUNT(*) c FROM events e WHERE %s AND e.event_time_ms > ?" % where,
                (day_ms,))
    pending = one("SELECT COUNT(*) c FROM events e WHERE %s AND e.review_status='pending'"
                  % where)
    high = one("SELECT COUNT(*) c FROM events e WHERE %s AND e.severity IN"
               " ('high','critical') AND e.event_time_ms > ?" % where, (day_ms,))
    incomplete = one("SELECT COUNT(*) c FROM events e WHERE %s AND e.status='incomplete'"
                     % where)
    swhere, svals = auth.tenant_filter(u, "s")
    devs = conn.execute("SELECT status, COUNT(*) c FROM ai_servers s WHERE %s"
                        " GROUP BY status" % swhere, svals).fetchall()
    by_type = conn.execute(
        "SELECT e.event_types, COUNT(*) c FROM events e WHERE %s AND e.event_time_ms > ?"
        " GROUP BY e.event_types ORDER BY c DESC LIMIT 12" % where,
        vals + [day_ms]).fetchall()
    types_agg = {}
    for r in by_type:
        for t in db.jload(r["event_types"], []) or ["(未分類)"]:
            types_agg[t] = types_agg.get(t, 0) + r["c"]
    hourly = conn.execute(
        "SELECT (e.event_time_ms/3600000) h, COUNT(*) c FROM events e"
        " WHERE %s AND e.event_time_ms > ? GROUP BY h ORDER BY h" % where,
        vals + [day_ms]).fetchall()
    return {
        "events_24h": today, "pending": pending, "high_severity_24h": high,
        "incomplete": incomplete,
        "devices": {r["status"]: r["c"] for r in devs},
        "types_24h": sorted(types_agg.items(), key=lambda kv: -kv[1])[:10],
        "type_labels": {name: event_translation.label(conn, name) for name in types_agg},
        "hourly": [{"hour_ms": r["h"] * 3600000, "count": r["c"]} for r in hourly],
        "queue_depth": ingest.queue_depth(),
        "sse_clients": bus.subscriber_count(),
    }


@app.get("/api/v1/ingest-log")
async def ingest_log(request: Request, limit: int = Query(50, ge=1, le=200),
                     channel: str = None, ai_server_id: int = None,
                     only_errors: int = 0):
    """Phase 1 專用：查看原始 Header 和 Body，用來驗證協議實際行為。"""
    u = auth.current_user(request)
    auth.require_admin(u)
    clauses, vals = ["1=1"], []
    if not u["is_super"]:
        clauses.append("ai_server_id IN (SELECT id FROM ai_servers WHERE tenant_id=?)")
        vals.append(u["tenant_id"])
    if channel:
        clauses.append("channel=?")
        vals.append(channel)
    if ai_server_id:
        clauses.append("ai_server_id=?")
        vals.append(ai_server_id)
    if only_errors:
        clauses.append("parse_ok=0")
    rows = db.get().execute(
        "SELECT l.*, a.tenant_id AS privacy_tenant_id FROM ingest_raw_log l"
        " LEFT JOIN ai_servers a ON a.id=l.ai_server_id WHERE %s ORDER BY l.id DESC LIMIT ?"
        % " AND ".join(clauses), vals + [limit]).fetchall()
    logs = []
    for r in rows:
        record = {**dict(r), "headers": db.jload(r["headers"], {})}
        tid = record.pop("privacy_tenant_id", None)
        if tid is not None and face_privacy.policy_at(tid,record['received_at'])["image_enabled"]:
            # Raw JSON can include base64 photographs/heatmaps. Keep the source
            # log intact but do not publish those bytes while protection is on.
            record["body_text"] = "圖片人臉馬賽克已啟用，原始內容已隱藏"
        logs.append(record)
    return {"logs": logs}


# ================================================================ 媒體

def _authorized_media(media_id, request, t=None, e=None, s=None, video_only=False):
    """The same tenant/signature guard protects originals and playback copies."""
    conn = db.get()
    row = conn.execute("SELECT * FROM event_media WHERE id=?", (media_id,)).fetchone()
    if row is None or row["upload_status"] != "stored" or not row["storage_key"]:
        raise HTTPException(status_code=404, detail="找不到媒體")

    ok = False
    if s and e and t is not None:
        ok = (int(t) == row["tenant_id"] and media_mod.verify_media_sig(
            cfg["security"]["session_secret"], media_id, row["tenant_id"], e, s))
    if not ok:
        u = auth.current_user(request)
        auth.assert_tenant(u, row["tenant_id"])
    if video_only and row["media_type"] != "video":
        raise HTTPException(status_code=404, detail="找不到影片")
    return row


def _media_playback_state(conn, row, retry_failed=False):
    if face_privacy.enabled(row):
        return face_privacy.request(conn, row, cfg, retry_failed=retry_failed)
    return video_playback.request(conn, row, cfg, retry_failed=retry_failed)


def _playback_links(row, state):
    exp, sig = media_mod.sign_media(cfg["security"]["session_secret"], row["id"], row["tenant_id"],
                                   cfg["security"]["media_url_ttl_seconds"])
    version = face_privacy.media_policy(row)["version"]
    query = "?t=%d&e=%d&s=%s&pv=%d" % (row["tenant_id"], exp, sig, version)
    return {"media_id": row["id"], "original_url": "/media/%d" % row["id"] + query,
            "viewer_url": "/video/%d" % row["id"] + query,
            "playback_url": "/media/%d/play" % row["id"] + query if state["status"] == "ready" else None,
            "privacy": {"enabled": bool(face_privacy.enabled(row)), "version": version}}


def _private_media_response(path, request, mime, filename=None, download=False):
    response = media_file_response(path, request, mime, filename, download)
    # Even unmasked responses must not remain fresh after a later policy change.
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _privacy_wait_response(state):
    pending = state.get("status") in ("pending", "processing")
    return JSONResponse({"detail": "人臉馬賽克處理中" if pending else "人臉馬賽克尚未準備完成，未提供原始媒體", **state},
                        status_code=425 if pending else 503,
                        headers={"Cache-Control": "private, no-store", "Retry-After": "2"})


@app.api_route("/media/{media_id}", methods=["GET", "HEAD"])
async def serve_media(media_id: int, request: Request, t: int = None, e: int = None,
                      s: str = None, download: bool = False):
    row = _authorized_media(media_id, request, t, e, s)

    if face_privacy.enabled(row):
        state = face_privacy.request(db.get(), row, cfg)
        path = face_privacy.ready_path(db.get(), row, cfg)
        if not path:
            return _privacy_wait_response(state)
        mime = "video/mp4" if row["media_type"] == "video" else "image/jpeg"
        ext = ".mp4" if mime == "video/mp4" else ".jpg"
        return _private_media_response(path, request, mime, "event-%d-protected%s" % (media_id, ext), download)

    try:
        path = media_mod.abs_path(cfg["storage"]["media_dir"], row["storage_key"])
    except ValueError:
        raise HTTPException(status_code=404, detail="找不到媒體")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="檔案已刪除")
    extension = media_mod.EXT_BY_MIME.get(row["mime_type"], ".bin")
    return _private_media_response(path, request, row["mime_type"] or "application/octet-stream",
                               "event-%d-original%s" % (media_id, extension), download)


@app.get("/api/v1/media/{media_id}/playback")
async def video_status(media_id: int, request: Request, t: int = None, e: int = None, s: str = None):
    row = _authorized_media(media_id, request, t, e, s, video_only=True)
    state = _media_playback_state(db.get(), row)
    return JSONResponse({**state, **_playback_links(row, state)}, headers={"Cache-Control": "no-store"})


@app.post("/api/v1/media/{media_id}/playback")
async def retry_video(media_id: int, request: Request, t: int = None, e: int = None, s: str = None):
    row = _authorized_media(media_id, request, t, e, s, video_only=True)
    try:
        raw = await request.body()
        if len(raw) > 1024:
            raise ValueError()
        body = json.loads(raw)
        if (not isinstance(body, dict) or set(body) != {"retry_failed"}
                or not isinstance(body["retry_failed"], bool)):
            raise ValueError()
    except (ValueError, UnicodeError, TypeError):
        raise HTTPException(status_code=400, detail="請檢查輸入格式。") from None
    state = _media_playback_state(db.get(), row, retry_failed=body["retry_failed"])
    return JSONResponse({**state, **_playback_links(row, state)}, headers={"Cache-Control": "no-store"})


@app.api_route("/media/{media_id}/play", methods=["GET", "HEAD"])
async def playable_video(media_id: int, request: Request, t: int = None, e: int = None, s: str = None):
    row = _authorized_media(media_id, request, t, e, s, video_only=True)
    private = face_privacy.enabled(row)
    path = (face_privacy.ready_path(db.get(), row, cfg) if private
            else video_playback.ready_path(db.get(), row, cfg))
    if not path:
        state = _media_playback_state(db.get(), row)
        if private:
            return _privacy_wait_response(state)
        return JSONResponse({"detail": "影片尚未準備完成", **state}, status_code=409,
                            headers={"Cache-Control": "no-store"})
    return _private_media_response(path, request, "video/mp4", "event-%d-playback.mp4" % media_id)


@app.get("/video/{media_id}")
async def video_viewer(media_id: int, request: Request, t: int = None, e: int = None, s: str = None):
    row = _authorized_media(media_id, request, t, e, s, video_only=True)
    _media_playback_state(db.get(), row)
    return FileResponse(os.path.join(STATIC, "video.html"), media_type="text/html",
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                 "X-Content-Type-Options": "nosniff",
                                 "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline';"
                                 " style-src 'self' 'unsafe-inline'; media-src 'self'; img-src 'self' data:;"
                                 " frame-ancestors 'self'; base-uri 'none'; object-src 'none'"})


# ================================================================ SSE

@app.get("/api/v1/stream")
async def stream(request: Request):
    u = auth.current_user(request)
    sub = await bus.subscribe(u["tenant_id"], u["is_super"])

    async def gen():
        yield "retry: 3000\n\n"
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(sub.queue.get(), timeout=20.0)
                    yield "data: %s\n\n" % payload
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            await bus.unsubscribe(sub)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no",
                                      "Connection": "keep-alive"})


# ================================================================ 即時畫面

@app.get("/api/v1/live/servers")
async def live_servers(request: Request):
    """列出這個用戶可以看即時畫面的主機。無權限就回空清單，介面據此隱藏功能。"""
    u = auth.current_user(request)
    where, vals = auth.tenant_filter(u, "s")
    rows = db.get().execute(
        "SELECT s.*, si.name AS site_name FROM ai_servers s"
        " LEFT JOIN sites si ON si.id = s.site_id"
        " WHERE %s AND s.live_enabled = 1 AND s.vendor <> 'edge'"
        " ORDER BY s.id" % where, vals).fetchall()
    out = []
    for r in rows:
        allowed, _why = live.can_view(u, r)
        if not allowed:
            continue
        cams = db.get().execute(
            "SELECT id, source_vid, source_name, display_name FROM cameras"
            " WHERE ai_server_id=? AND enabled=1 ORDER BY id", (r["id"],)).fetchall()
        out.append({"id": r["id"], "name": r["name"], "site_name": r["site_name"],
                    "status": r["status"],
                    "cameras": [dict(c) for c in cams]})
    return {"servers": out, "can_view_live": bool(u.get("can_view_live") or u["is_super"])}


@app.post("/api/v1/live/session/{server_id}")
async def live_session(server_id: int, request: Request):
    """建立一次即時畫面工作階段。

    後端代向原廠取 token，瀏覽器只會拿到短效登入網址，
    原廠帳密永遠不會離開伺服器。
    """
    u = auth.current_user(request)
    row = db.get().execute("SELECT * FROM ai_servers WHERE id=?", (server_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到主機")
    auth.assert_tenant(u, row["tenant_id"])
    allowed, why = live.can_view(u, row)
    if not allowed:
        raise HTTPException(status_code=403, detail=why)

    try:
        b = await request.json()
    except Exception:
        b = {}
    vids = b.get("camera_ids") or []
    q = ("SELECT id, source_vid, source_name, display_name FROM cameras"
         " WHERE ai_server_id=? AND enabled=1")
    params = [server_id]
    if vids:
        marks = ",".join("?" * len(vids[:9]))
        q += " AND id IN (%s)" % marks
        params += [int(v) for v in vids[:9]]
    cams = [dict(c) for c in db.get().execute(q + " ORDER BY id LIMIT 9", params).fetchall()]
    if not cams:
        raise HTTPException(status_code=400, detail="這部主機尚未有鏡頭記錄")

    try:
        sess = live.build_session(row, cams, {"auto": bool(b.get("auto"))})
    except live.LiveError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    db.audit(row["tenant_id"], u["id"], "live.open", "ai_server", server_id,
             "鏡頭 %s" % ",".join(c["source_vid"] for c in cams), auth.client_ip(request))
    sess["ttl_seconds"] = 300      # 前端據此自動關閉，省頻寬亦符合最小必要原則
    return sess


# ================================================================ 現場值班屏（離線可用）

def _wall_ok(k):
    """值班屏是固定裝置，重新開機後需自動恢復，因此使用長效 token 而非 session。"""
    tok = (cfg["wall"].get("token") or "").strip()
    if not cfg["wall"].get("enabled") or not tok or len(tok) < 12:
        raise HTTPException(status_code=404, detail="not found")
    if not secrets.compare_digest(tok, (k or "").strip()):
        raise HTTPException(status_code=403, detail="forbidden")
    return True


def _wall_tenant():
    """值班屏必須綁定一個客戶，否則掛在 A 客戶地盤的屏會看到 B 客戶的事件。
    config 未指定時，只有在系統僅有一個客戶的情況下才自動採用。"""
    tid = cfg["wall"].get("tenant_id")
    if tid:
        return int(tid)
    rows = db.get().execute("SELECT id FROM tenants WHERE status='active'"
                            " ORDER BY id LIMIT 2").fetchall()
    if len(rows) == 1:
        return rows[0]["id"]
    raise HTTPException(status_code=409,
                        detail="系統有多個客戶，請在 config.yaml 的 wall.tenant_id 指定這部值班屏屬於哪一個")


def _wall_events(limit, tenant_id):
    conn = db.get()
    rows = conn.execute(
        "SELECT e.*, c.display_name AS camera_display_name, s.name AS server_name"
        " FROM events e LEFT JOIN cameras c ON c.id=e.camera_id"
        " LEFT JOIN ai_servers s ON s.id=e.ai_server_id"
        " WHERE e.review_status='pending' AND e.tenant_id=?"
        " ORDER BY CASE e.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1"
        "   WHEN 'normal' THEN 2 ELSE 3 END, e.event_time_ms DESC LIMIT ?",
        (tenant_id, limit)).fetchall()
    secret = cfg["security"]["session_secret"]
    ttl = max(cfg["security"]["media_url_ttl_seconds"], 3600)
    out = []
    for r in rows:
        d = _event_brief(conn, r)
        d["media_url"] = None
        if d["snapshot_media_id"]:
            exp, sg = media_mod.sign_media(secret, d["snapshot_media_id"], r["tenant_id"], ttl)
            d["media_url"] = "/media/%d?t=%d&e=%d&s=%s&pv=%d" % (
                d["snapshot_media_id"], r["tenant_id"], exp, sg, d["privacy"]["version"])
        out.append(d)
    return out


@app.get("/api/v1/wall/state")
async def wall_state(k: str = None):
    _wall_ok(k)
    tid = _wall_tenant()
    conn = db.get()
    online = conn.execute("SELECT COUNT(*) c FROM ai_servers WHERE status='online'"
                          " AND tenant_id=?", (tid,)).fetchone()["c"]
    total = conn.execute("SELECT COUNT(*) c FROM ai_servers WHERE vendor<>'edge'"
                         " AND tenant_id=?", (tid,)).fetchone()["c"]
    day = conn.execute("SELECT COUNT(*) c FROM events WHERE tenant_id=?"
                       " AND event_time_ms > ?",
                       (tid, int((time.time() - 86400) * 1000))).fetchone()["c"]
    st = {"role": cfg["role"], "site_name": cfg["edge"].get("site_name") or "",
          "servers_online": online, "servers_total": total, "events_24h": day,
          "server_time": db.now_iso()}
    if cfg["role"] == "edge":
        s = sync.status()
        st["uplink"] = "online" if s.get("online") else "offline"
        st["pending_sync"] = s.get("pending_events", 0)
        st["last_ok"] = s.get("last_ok")
    return {"status": st, "events": _wall_events(cfg["wall"].get("show_pending", 8), tid)}


@app.post("/api/v1/wall/english")
async def wall_english(request: Request, k: str = None):
    _wall_ok(k)
    tid = _wall_tenant()
    ids, retry_failed = await _english_ids(request)
    # A wall token may only request the pending events actually shown on it.
    try:
        limit = max(0, min(50, int(cfg["wall"].get("show_pending", 8))))
    except (ValueError, TypeError):
        limit = 8
    conn = db.get()
    rows = conn.execute(
        "SELECT * FROM events WHERE review_status='pending' AND tenant_id=?"
        " ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1"
        " WHEN 'normal' THEN 2 ELSE 3 END, event_time_ms DESC LIMIT ?", (tid, limit)).fetchall()
    allowed = set(ids)
    return _english_result(conn, [row for row in rows if row["id"] in allowed], retry_failed)


@app.post("/api/v1/wall/ack/{event_id}")
async def wall_ack(event_id: int, k: str = None):
    """值班人員在屏上確認。沒有網絡時仍可進行，因為這是本機操作。"""
    _wall_ok(k)
    tid = _wall_tenant()
    conn = db.get()
    r = conn.execute("SELECT * FROM events WHERE id=? AND tenant_id=?",
                     (event_id, tid)).fetchone()
    if r is None:
        raise HTTPException(status_code=404, detail="找不到事件")
    ts = db.now_iso()
    with db.writing() as w:
        w.execute("UPDATE events SET review_status='acknowledged', acknowledged_at=?,"
                  " updated_at=?, sync_state='local' WHERE id=?", (ts, ts, event_id))
        w.execute("INSERT INTO event_actions (tenant_id, event_id, user_id, action,"
                  " comment, created_at) VALUES (?,?,NULL,'acknowledge','現場值班屏確認',?)",
                  (r["tenant_id"], event_id, ts))
        w.commit()
    bus.publish("event.acknowledged", r["tenant_id"],
                {"event_id": event_id, "by": "現場值班屏"})
    return {"ok": True}


@app.get("/wall")
async def wall_page(k: str = None):
    _wall_ok(k)
    path = os.path.join(STATIC, "wall.html")
    if not os.path.exists(path):
        return PlainTextResponse("static/wall.html 不存在", status_code=500)
    with open(path, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())


# ================================================================ 靜態頁

@app.get("/i18n.js")
async def ui_translations():
    """Local interface strings shared by the main UI and offline wall."""
    return FileResponse(os.path.join(STATIC, "i18n.js"), media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})

@app.get("/healthz")
async def healthz():
    out = {"ok": True, "role": cfg["role"], "queue_depth": ingest.queue_depth(),
           "time": db.now_iso()}
    if cfg["role"] == "edge":
        st = sync.status()
        out["uplink"] = "online" if st.get("online") else "offline"
        out["pending_sync"] = st.get("pending_events", 0)
    return out


@app.get("/")
async def index():
    path = os.path.join(STATIC, "index.html")
    if not os.path.exists(path):
        return PlainTextResponse("static/index.html 不存在", status_code=500)
    with open(path, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())
