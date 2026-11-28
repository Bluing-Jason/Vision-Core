"""Tenant scoped, on demand Excel reports with a durable single worker.

Reports count event records, never the detected object_count or words in an AI
description. All date boundaries and displayed times are Hong Kong (UTC+8).
The export writer is imported only inside the background worker.
"""
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from . import auth, db, media, face_privacy, minimax, event_translation
from .report_language import text as report_text
from .config import get_config

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])
log = logging.getLogger("aiep.reports")
HK = timezone(timedelta(hours=8))
MAX_DAYS = 366
MAX_EVENTS = 5000
MAX_IMAGES = 1000
MAX_QUEUE = 20
MAX_ACTIVE_PER_USER = 3
MAX_JOBS = 200
RETENTION_DAYS = 7
_cfg = None
_thread = None
_stop = threading.Event()
_wake = threading.Event()

SCHEMA = """
CREATE TABLE IF NOT EXISTS report_jobs (
 id TEXT PRIMARY KEY,
 tenant_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 filters TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'queued',
 phase TEXT NOT NULL DEFAULT 'queued',
 completed INTEGER NOT NULL DEFAULT 0,
 total INTEGER NOT NULL DEFAULT 0,
 privacy_version INTEGER NOT NULL DEFAULT 0,
 error TEXT,
 file_size INTEGER,
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_report_jobs_scope ON report_jobs(tenant_id,created_at);
CREATE INDEX IF NOT EXISTS idx_report_jobs_status ON report_jobs(status,created_at);
CREATE INDEX IF NOT EXISTS idx_report_events_recorded ON events(tenant_id,created_at);
"""


def _data():
    cfg = _cfg if _cfg is not None else get_config()
    return getattr(cfg, "data", cfg)


def _limits():
    section = _data().get("reports", {})
    # Configuration may lower these limits, but cannot remove resource bounds.
    def integer(key, default, minimum=1):
        try:
            return min(default, max(minimum, int(section.get(key, default))))
        except (ValueError, TypeError):
            return default
    return {"max_days": integer("max_days", MAX_DAYS),
            "max_events": integer("max_export_events", MAX_EVENTS),
            "max_images": integer("max_images", MAX_IMAGES)}


def _timeout():
    try:
        return min(180, max(10, float(_data().get("reports", {}).get("timeout_seconds", 180))))
    except (ValueError, TypeError):
        return 180


def _root():
    return (Path(_data()["storage"]["data_dir"]) / "reports").resolve()


def _job_path(tenant_id, job_id, temporary=False):
    if not isinstance(job_id, str) or re.fullmatch(r"[0-9a-f]{32}", job_id) is None:
        raise ValueError("invalid report identity")
    tid = int(tenant_id)
    if tid < 1:
        raise ValueError("invalid tenant")
    root = _root()
    name = ".%s.part.xlsx" % job_id if temporary else job_id + ".xlsx"
    expected = root / ("t%d" % tid) / name
    resolved = expected.resolve()
    # A report filename or tenant directory must never redirect to another
    # report, even when the redirected destination is inside the storage root.
    if resolved != expected or root not in resolved.parents:
        raise ValueError("invalid report path")
    return resolved


def init(cfg=None):
    global _cfg
    if cfg is not None:
        _cfg = cfg
    with db.writing() as conn:
        conn.executescript(SCHEMA)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(report_jobs)")}
        if "privacy_version" not in columns:
            conn.execute("ALTER TABLE report_jobs ADD COLUMN privacy_version INTEGER NOT NULL DEFAULT 0")
        conn.execute("UPDATE report_jobs SET status='queued',phase='queued',completed=0,"
                     "total=0,error=NULL,updated_at=? WHERE status='processing'", (db.now_iso(),))
        conn.commit()
    cleanup()
    # Only exact unfinished filenames belonging to persisted jobs are removed.
    for row in db.get().execute("SELECT id,tenant_id FROM report_jobs WHERE status='queued'"):
        _remove_output(row, temporary=True)
        _remove_output(row, temporary=True, writing=True)


def _remove_output(row, temporary=False, writing=False):
    try:
        path = _job_path(row["tenant_id"], row["id"], temporary)
        if writing:
            path = Path(str(path) + ".writing")
            if path.resolve() != path:
                raise ValueError("redirected temporary path")
        if path.is_file() and not path.is_symlink():
            path.unlink()
    except (OSError, ValueError, TypeError, KeyError):
        # Invalid paths are never followed or deleted during cleanup.
        pass


def cleanup():
    now = db.now_iso()
    rows = db.get().execute("SELECT id,tenant_id FROM report_jobs WHERE expires_at<=?"
                            " AND status NOT IN ('expired','processing')", (now,)).fetchall()
    for row in rows:
        _remove_output(row)
        _remove_output(row, temporary=True)
        _remove_output(row, temporary=True, writing=True)
    if rows:
        with db.writing() as conn:
            conn.executemany("UPDATE report_jobs SET status='expired',phase='expired',"
                             "file_size=NULL,updated_at=? WHERE id=? AND status!='processing'",
                             [(now, row["id"]) for row in rows])
            conn.commit()
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat().replace("+00:00", "Z")
    with db.writing() as conn:
        conn.execute("DELETE FROM report_jobs WHERE status='expired' AND expires_at<?", (old,))
        conn.commit()


def _positive_id(value, field, optional=False):
    if optional and value in (None, ""):
        return None
    if isinstance(value, bool):
        raise HTTPException(400, "%s 格式不正確" % field)
    try:
        result = int(value)
        if result < 1 or result > 9223372036854775807 or (isinstance(value, float) and value != result):
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise HTTPException(400, "%s 格式不正確" % field) from None
    return result


def _tenant(user, requested=None):
    tid = _positive_id(requested, "tenant_id", optional=True)
    if tid is None:
        tid = user.get("tenant_id")
        if tid is None and user["is_super"]:
            row = db.get().execute("SELECT id FROM tenants WHERE status='active' ORDER BY id LIMIT 1").fetchone()
            tid = row["id"] if row else None
    if tid is None:
        raise HTTPException(400, "尚未有可用客戶")
    auth.assert_tenant(user, tid)
    row = db.get().execute("SELECT id,name FROM tenants WHERE id=? AND status='active'", (tid,)).fetchone()
    if row is None:
        raise HTTPException(404, "找不到客戶")
    return dict(row)


def _parse_date(value, field):
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise HTTPException(400, "%s 須為 YYYY-MM-DD" % field)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(400, "%s 日期不正確" % field) from None


def date_bounds(start_date, end_date):
    """Return [start, following local midnight), converted to UTC, and length."""
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")
    days = (end - start).days + 1
    if days < 1 or days > _limits()["max_days"]:
        raise HTTPException(400, "日期範圍須為 1 至 %d 天" % _limits()["max_days"])
    try:
        low = datetime.combine(start, datetime.min.time(), tzinfo=HK).astimezone(timezone.utc)
        high = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=HK).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise HTTPException(400, "日期超出可用範圍") from None
    return low, high, days


def filters_for(user, body):
    if not isinstance(body, dict):
        raise HTTPException(400, "報表條件須為物件")
    known = {"tenant_id", "start_date", "end_date", "time_basis", "ai_server_id",
             "camera_id", "event_type", "review_status", "include_images", "language"}
    if set(body) - known:
        raise HTTPException(400, "包含不支援的報表條件")
    tenant = _tenant(user, body.get("tenant_id"))
    language = body.get("language", "zh-Hant")
    if language not in ("en", "zh-Hant", "zh-HK", "zh"):
        raise HTTPException(400, "不支援的報表語言")
    language = "en" if language == "en" else "zh-Hant"
    today = datetime.now(HK).date()
    start = body.get("start_date", (today - timedelta(days=13)).isoformat())
    end = body.get("end_date", today.isoformat())
    date_bounds(start, end)
    basis = body.get("time_basis", "recorded")
    if basis not in ("recorded", "event"):
        raise HTTPException(400, "time_basis 須為 recorded 或 event")
    review = body.get("review_status", "all")
    if review not in ("all", "confirmed", "false_alarm", "pending"):
        raise HTTPException(400, "覆核條件不正確")
    include = body.get("include_images", True)
    if not isinstance(include, bool):
        raise HTTPException(400, "include_images 須為 true 或 false")
    server_id = _positive_id(body.get("ai_server_id"), "ai_server_id", optional=True)
    camera_id = _positive_id(body.get("camera_id"), "camera_id", optional=True)
    conn = db.get()
    if server_id and conn.execute("SELECT 1 FROM ai_servers WHERE id=? AND tenant_id=?",
                                  (server_id, tenant["id"])).fetchone() is None:
        raise HTTPException(404, "找不到裝置")
    if camera_id:
        camera = conn.execute("SELECT ai_server_id FROM cameras WHERE id=? AND tenant_id=?",
                               (camera_id, tenant["id"])).fetchone()
        if camera is None:
            raise HTTPException(404, "找不到點位")
        if server_id and camera["ai_server_id"] != server_id:
            raise HTTPException(400, "點位不屬於所選裝置")
    event_type = body.get("event_type")
    if event_type in (None, ""):
        event_type = None
    elif not isinstance(event_type, str) or len(event_type) > 200 or "\x00" in event_type:
        raise HTTPException(400, "事件類型格式不正確")
    return {"tenant_id": tenant["id"], "start_date": start, "end_date": end,
            "time_basis": basis, "ai_server_id": server_id, "camera_id": camera_id,
            "event_type": event_type, "review_status": review, "include_images": include,
            "language": language}, tenant


def _types(raw):
    value = db.jload(raw, [])
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(t for t in value if isinstance(t, str) and t.strip()))


def _review(value):
    if value in ("acknowledged", "resolved"):
        return "confirmed"
    return "false_alarm" if value == "false_alarm" else "pending"


def _stamp(row, basis):
    try:
        if basis == "event":
            return datetime.fromtimestamp(row["event_time_ms"] / 1000, timezone.utc).astimezone(HK)
        value = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(HK)
    except (ValueError, TypeError, OverflowError, OSError, AttributeError):
        return None


def _read_events(filters, low=None, high=None, cancel=None, count_only=False):
    if low is None:
        low, high, _ = date_bounds(filters["start_date"], filters["end_date"])
    clauses, params = ["e.tenant_id=?"], [filters["tenant_id"]]
    if filters["time_basis"] == "event":
        clauses.extend(["e.event_time_ms>=?", "e.event_time_ms<?"])
        params.extend([int(low.timestamp() * 1000), int(high.timestamp() * 1000)])
        order = "e.event_time_ms"
    else:
        clauses.extend(["julianday(e.created_at)>=julianday(?)", "julianday(e.created_at)<julianday(?)"])
        params.extend([low.isoformat(), high.isoformat()])
        order = "e.created_at"
    for key in ("ai_server_id", "camera_id"):
        if filters[key] is not None:
            clauses.append("e.%s=?" % key)
            params.append(filters[key])
    reviews = {"confirmed": ("acknowledged", "resolved"), "false_alarm": ("false_alarm",), "pending": ("pending",)}
    if filters["review_status"] != "all":
        values = reviews[filters["review_status"]]
        clauses.append("e.review_status IN (%s)" % ",".join("?" for _ in values))
        params.extend(values)
    sql = ("SELECT e.id,e.tenant_id,e.ai_server_id,e.camera_id,e.camera_name,e.source_vid,e.event_types,"
           "e.description,e.review_status,e.created_at,e.event_time_ms,s.name AS device_name,"
           "c.display_name AS point_name,c.source_name AS point_source,"
           "EXISTS(SELECT 1 FROM event_media m WHERE m.event_id=e.id AND m.tenant_id=e.tenant_id"
           " AND m.media_type='snapshot' AND m.upload_status='stored') AS has_snapshot"
           " FROM events e LEFT JOIN ai_servers s ON s.id=e.ai_server_id AND s.tenant_id=e.tenant_id"
           " LEFT JOIN cameras c ON c.id=e.camera_id AND c.tenant_id=e.tenant_id"
           " WHERE %s ORDER BY %s,e.id") % (" AND ".join(clauses), order)
    result, count = [], 0
    for row in db.get().execute(sql, params):
        if cancel:
            cancel()
        types = _types(row["event_types"])
        if filters["event_type"] and filters["event_type"] not in types:
            continue
        stamp = _stamp(row, filters["time_basis"])
        if stamp is None:
            continue
        count += 1
        if count_only:
            continue
        analysis=minimax.brief(db.get(),row['id'],row['tenant_id'])
        english = event_translation.brief(db.get(), row) if filters.get('language') == 'en' else None
        description_en = (analysis['en'] if analysis and analysis['status']=='ready'
                          else english['description'] if english and english['status'] in ('ready', 'original') else None)
        result.append({"id": row["id"], "time": stamp.isoformat(),
                       "ai_server_id": row["ai_server_id"], "camera_id": row["camera_id"],
                       "source_vid": row["source_vid"] or "",
                       "device": row["device_name"] or ("Device #%s" if filters.get('language') == 'en' else "裝置 #%s") % row["ai_server_id"],
                       "point": row["point_name"] or row["point_source"] or row["camera_name"] or row["source_vid"] or report_text("(未指定點位)", filters.get('language')),
                       "types": types, "review": _review(row["review_status"]),
                       "description": analysis['zh'] if analysis and analysis['status']=='ready' else row["description"] or "", "has_snapshot": bool(row["has_snapshot"]),
                       "description_en": description_en,
                       "types_en": english['event_types'] if english else None,
                       "translation_source_hash": english['source_hash'] if english else None})
        if len(result) > _limits()["max_events"]:
            raise HTTPException(400, "符合條件的事件超過 %d 筆，請縮短日期或增加篩選條件" % _limits()["max_events"])
    if count_only:
        return count
    # UTC source strings may differ in fractional precision or offset notation.
    # Sorting parsed instants keeps detail and preview newest first reliably.
    return sorted(result, key=lambda event: (datetime.fromisoformat(event["time"]), event["id"]), reverse=True)


def _scope(filters, type_labels=None):
    conn = db.get()
    tid = filters["tenant_id"]
    parts = []
    if filters["ai_server_id"]:
        row = conn.execute("SELECT name FROM ai_servers WHERE id=? AND tenant_id=?", (filters["ai_server_id"], tid)).fetchone()
        parts.append(row["name"] if row else "(裝置已移除)")
    else:
        parts.append("全部裝置")
    if filters["camera_id"]:
        row = conn.execute("SELECT display_name,source_name FROM cameras WHERE id=? AND tenant_id=?", (filters["camera_id"], tid)).fetchone()
        parts.append((row["display_name"] or row["source_name"] or ("Camera #%s" if filters.get('language') == 'en' else "點位 #%s") % filters["camera_id"]) if row else "(點位已移除)")
    else:
        parts.append("全部點位")
    if filters["event_type"]:
        parts.append(filters["event_type"])
    if filters["review_status"] != "all":
        parts.append({"confirmed": "已確認", "false_alarm": "誤報", "pending": "待覆核"}[filters["review_status"]])
    if filters.get('language') == 'en':
        # Translate only platform-owned labels, never device/camera names.
        if not filters['ai_server_id']: parts[0] = 'All devices'
        elif parts[0] == '(裝置已移除)': parts[0] = '(Device removed)'
        if not filters['camera_id']: parts[1] = 'All cameras'
        elif parts[1] == '(點位已移除)': parts[1] = '(Camera removed)'
        if filters['event_type']: parts[2] = (type_labels or {}).get(filters['event_type'], event_translation.label(conn, filters['event_type']))
        if filters['review_status'] != 'all': parts[-1] = report_text(parts[-1], 'en')
    return " / ".join(parts)


def build_preview(filters, tenant, cancel=None):
    if cancel is None:
        deadline = time.monotonic() + min(30, _timeout())
        def cancel():
            if time.monotonic() >= deadline:
                raise HTTPException(408, "統計耗時過長，請縮小範圍或增加篩選條件")
    cancel()
    low, high, days_count = date_bounds(filters["start_date"], filters["end_date"])
    events = _read_events(filters, low, high, cancel)
    if filters["include_images"] and sum(e["has_snapshot"] for e in events) > _limits()["max_images"]:
        raise HTTPException(400, "附圖事件超過 %d 筆，請縮短範圍或取消附圖" % _limits()["max_images"])
    try:
        previous_start = low - timedelta(days=days_count)
    except OverflowError:
        raise HTTPException(400, "日期超出可用比較範圍") from None
    previous = _read_events(filters, previous_start, low, cancel, count_only=True)
    summary = {"total": len(events), "confirmed": 0, "false_alarm": 0, "pending": 0,
               "previous_total": previous,
               "change_percent": round((len(events) - previous) / previous * 100, 1) if previous else None}
    type_stats, point_stats = {}, {}
    day_stats = {(date.fromisoformat(filters["start_date"]) + timedelta(days=i)).isoformat(): 0
                 for i in range(days_count)}
    for event in events:
        if cancel:
            cancel()
        summary[event["review"]] += 1
        day_stats[event["time"][:10]] += 1
        for name in event["types"] or ["(未分類)"]:
            stat = type_stats.setdefault(name, {"name": name, "total": 0, "confirmed": 0, "false_alarm": 0, "pending": 0})
            stat["total"] += 1
            stat[event["review"]] += 1
        key = (event["ai_server_id"], event["camera_id"],
               "" if event["camera_id"] is not None else event["source_vid"] or event["point"])
        point = point_stats.setdefault(key, {"ai_server_id": event["ai_server_id"], "camera_id": event["camera_id"],
                                             "source_vid": event["source_vid"], "device": event["device"],
                                             "point": event["point"], "count": 0, "pending": 0})
        point["count"] += 1
        if event["review"] == "pending":
            point["pending"] += 1
    result = {"filters": filters, "tenant": tenant, "scope_label": _scope(filters), "summary": summary,
              "types": sorted(type_stats.values(), key=lambda item: (-item["total"], item["name"])),
              "days": [{"date": day, "count": count} for day, count in day_stats.items()],
              "points": sorted(point_stats.values(), key=lambda item: (-item["count"], item["device"], item["point"],
                                                                        item["ai_server_id"], item["camera_id"] or 0, item["source_vid"])),
              "events": events[:10], "total_events": len(events), "export_language": filters.get('language', 'zh-Hant')}
    if filters.get('language') == 'en':
        labels = {name: translated for event in events for name, translated in zip(event['types'], event['types_en'] or [])}
        for item in result['types']:
            item['name_en'] = labels.get(item['name'], report_text(item['name'], 'en'))
    return result, events


def _snapshots(tenant_id, events, cancel=None):
    snapshots = {}
    wanted = {e["id"] for e in events if e["has_snapshot"]}
    root = _data()["storage"]["media_dir"]
    # Chunking avoids the SQLite host-parameter limit on older VPS versions.
    values = sorted(wanted)
    for start in range(0, len(values), 400):
        ids = values[start:start + 400]
        rows = db.get().execute("SELECT * FROM event_media WHERE tenant_id=?"
                                " AND event_id IN (%s) AND media_type='snapshot' AND upload_status='stored'"
                                " ORDER BY id DESC" % ",".join("?" for _ in ids), [tenant_id] + ids)
        for row in rows:
            if cancel:
                cancel()
            if row["event_id"] in snapshots or row["mime_type"] not in ("image/png", "image/jpeg"):
                continue
            try:
                if face_privacy.enabled(row):
                    try:
                        path = face_privacy.wait_path(row, _data(), timeout=25, cancel=cancel)
                        snapshots[row["event_id"]] = {"path": path, "mime": "image/jpeg"}
                    except face_privacy.FacePrivacyError as exc:
                        # No source fallback. The explicit note distinguishes a
                        # withheld photograph from an event with no photograph.
                        note = ("人臉馬賽克處理中，未附圖片" if exc.reason == "face_processing_pending"
                                else "人臉馬賽克尚未完成，未附圖片")
                        snapshots[row["event_id"]] = {"note": note}
                    continue
                key = row["storage_key"]
                if not isinstance(key, str) or Path(key.replace("\\", "/")).parts[0] != "t%d" % tenant_id:
                    continue
                path = media.abs_path(root, key)
                tenant_root = Path(root).resolve() / ("t%d" % tenant_id)
                if tenant_root not in Path(path).parents:
                    continue
                if not os.path.isfile(path):
                    continue
                with open(path, "rb") as stream:
                    if media.sniff_mime(stream.read(64)) != row["mime_type"]:
                        continue
                snapshots[row["event_id"]] = {"path": path, "mime": row["mime_type"]}
            except (OSError, ValueError, IndexError, TypeError):
                continue
    return snapshots


def _brief(row):
    return {"id": row["id"], "tenant_id": row["tenant_id"], "status": row["status"],
            "filters": db.jload(row["filters"], {}), "created_at": row["created_at"],
            "updated_at": row["updated_at"], "expires_at": row["expires_at"],
            "file_size": row["file_size"], "error": row["error"], "privacy_version": row["privacy_version"],
            "progress": {"phase": row["phase"], "completed": row["completed"], "total": row["total"]},
            "download_url": "/api/v1/reports/%s/download" % row["id"] if row["status"] == "ready" else None}


def _get_job(user, job_id):
    row = db.get().execute("SELECT * FROM report_jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "找不到報表")
    auth.assert_tenant(user, row["tenant_id"])
    return row


@router.get("/options")
def options(request: Request, tenant_id: int = None):
    user = auth.current_user(request)
    selected = _tenant(user, tenant_id)
    clause, params = auth.tenant_filter(user)
    conn = db.get()
    tenants = [dict(r) for r in conn.execute("SELECT id,name FROM tenants WHERE status='active' AND "
                                            + ("1=1" if user["is_super"] else "id=?") + " ORDER BY id",
                                            [] if user["is_super"] else [user["tenant_id"]])]
    devices = [dict(r) for r in conn.execute("SELECT id,tenant_id,name FROM ai_servers WHERE %s ORDER BY tenant_id,id" % clause, params)]
    for device in devices:
        device["ai_server_id"] = device["id"]
    cameras = [dict(r) for r in conn.execute("SELECT id,tenant_id,ai_server_id,display_name,source_name FROM cameras"
                                            " WHERE %s ORDER BY tenant_id,ai_server_id,id" % clause, params)]
    for cam in cameras:
        cam["name"] = cam["display_name"] or cam["source_name"] or "點位 #%s" % cam["id"]
    types = set()
    for row in conn.execute("SELECT DISTINCT event_types FROM events WHERE tenant_id=? ORDER BY id DESC LIMIT 1000", (selected["id"],)):
        types.update(_types(row["event_types"]))
    today = datetime.now(HK).date()
    return {"tenants": tenants, "devices": devices, "cameras": cameras, "event_types": sorted(types),
            "defaults": {"tenant_id": selected["id"], "start_date": (today - timedelta(days=13)).isoformat(),
                         "end_date": today.isoformat(), "time_basis": "recorded", "review_status": "all", "include_images": True},
            "limits": _limits(), "languages": ["zh-Hant", "en"], "language": "zh", "export_language": "zh-Hant"}


async def _body(request):
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > 8192:
            raise HTTPException(400, "報表條件過長")
        payload.extend(chunk)
    try:
        return json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "報表條件不是有效 JSON") from None


@router.post("/preview")
async def preview(request: Request):
    user = auth.current_user(request)
    filters, tenant = filters_for(user, await _body(request))
    result, _ = await run_in_threadpool(build_preview, filters, tenant)
    return result


@router.get("")
def history(request: Request, tenant_id: int = None):
    user = auth.current_user(request)
    tenant = _tenant(user, tenant_id)
    cleanup()
    rows = db.get().execute("SELECT * FROM report_jobs WHERE tenant_id=? ORDER BY created_at DESC,id DESC LIMIT 20", (tenant["id"],))
    return {"jobs": [_brief(row) for row in rows]}


@router.post("")
async def create(request: Request):
    user = auth.current_user(request)
    filters, tenant = filters_for(user, await _body(request))
    # Reject oversized exports before enqueueing; the worker checks again because
    # events may arrive or be reviewed between this request and job execution.
    await run_in_threadpool(build_preview, filters, tenant)
    cleanup()
    stamp = db.now_iso()
    job_id = uuid.uuid4().hex
    expires = (datetime.now(timezone.utc) + timedelta(days=RETENTION_DAYS)).isoformat().replace("+00:00", "Z")
    with db.writing() as conn:
        queued = conn.execute("SELECT COUNT(*) FROM report_jobs WHERE status IN ('queued','processing')").fetchone()[0]
        active = conn.execute("SELECT COUNT(*) FROM report_jobs WHERE user_id=? AND status IN ('queued','processing')", (user["id"],)).fetchone()[0]
        count = conn.execute("SELECT COUNT(*) FROM report_jobs WHERE status!='expired'").fetchone()[0]
        if queued >= MAX_QUEUE or active >= MAX_ACTIVE_PER_USER or count >= MAX_JOBS:
            raise HTTPException(429, "報表工作已達上限，請等待現有工作完成或報表到期")
        privacy_version = face_privacy.settings(tenant["id"])["version"]
        conn.execute("INSERT INTO report_jobs(id,tenant_id,user_id,filters,status,phase,created_at,updated_at,expires_at,privacy_version)"
                     " VALUES(?,?,?,?,'queued','queued',?,?,?,?)",
                     (job_id, tenant["id"], user["id"], db.jdump(filters), stamp, stamp, expires, privacy_version))
        conn.commit()
        row = conn.execute("SELECT * FROM report_jobs WHERE id=?", (job_id,)).fetchone()
    _wake.set()
    return _brief(row)


@router.get("/{job_id}")
def job(request: Request, job_id: str):
    user = auth.current_user(request)
    cleanup()
    return _brief(_get_job(user, job_id))


@router.get("/{job_id}/download")
def download(request: Request, job_id: str):
    user = auth.current_user(request)
    cleanup()
    row = _get_job(user, job_id)
    if row["status"] != "ready":
        raise HTTPException(409 if row["status"] != "expired" else 410, "報表尚未完成或已到期")
    filters = db.jload(row["filters"], {})
    try:
        path = _job_path(row["tenant_id"], row["id"])
        if not path.is_file() or path.stat().st_size != row["file_size"]:
            raise ValueError()
    except (OSError, ValueError):
        raise HTTPException(410, "報表檔案已不存在，請重新產生") from None
    filename = "VisionCore_%s_%s_%s.xlsx" % (filters.get("start_date", "report"), filters.get("end_date", "report"),
                                           "en" if filters.get("language") == "en" else "zh")
    return FileResponse(str(path), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        filename=filename, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


def _update(job_id, status=None, phase=None, completed=None, total=None, error=None, file_size=None):
    values = {"updated_at": db.now_iso()}
    for key, value in (("status", status), ("phase", phase), ("completed", completed), ("total", total),
                       ("error", error), ("file_size", file_size)):
        if value is not None:
            values[key] = value
    with db.writing() as conn:
        conn.execute("UPDATE report_jobs SET %s WHERE id=?" % ",".join(key + "=?" for key in values), list(values.values()) + [job_id])
        conn.commit()


class ReportStopped(Exception):
    pass


class ReportTimeout(Exception):
    pass


def _english_export(events, result, filters, check, progress):
    """Wait for the existing bounded translation worker; never call MiniMax.

    Preview is read-only. Only an explicitly requested English export enqueues
    missing translations. A report must not quietly contain untranslated text.
    """
    conn = db.get()
    pending = list(events)
    labels = {}
    done = 0
    while pending:
        check()
        remaining = []
        for event in pending:
            check()
            row = conn.execute('SELECT * FROM events WHERE tenant_id=? AND id=?',
                               (filters['tenant_id'], event['id'])).fetchone()
            if row is None or event_translation._source(row)[1] != event['translation_source_hash']:
                raise HTTPException(409, '事件內容已變更，請重新產生報表')
            view = event_translation.brief(conn, row)
            names = view['event_types']
            needs_types = any(event_translation._has_cjk(name) for name in names)
            if event['description_en'] is None or needs_types:
                view = event_translation.request(conn, row)
                if view['status'] in ('unavailable', 'failed'):
                    raise HTTPException(409, '英文翻譯尚未就緒，請檢查本機翻譯服務後重新產生報表')
                if view['status'] not in ('ready', 'original'):
                    remaining.append(event)
                    continue
                names = view['event_types']
                if event['description_en'] is None:
                    event['description_en'] = view['description']
            if any(event_translation._has_cjk(name) for name in names) or event_translation._has_cjk(event['description_en']):
                raise HTTPException(409, '英文翻譯尚未就緒，請檢查本機翻譯服務後重新產生報表')
            event['types_en'] = names
            event['description'] = event['description_en']
            labels.update(zip(event['types'], names))
            done += 1
        progress({'phase': 'translating', 'completed': done, 'total': len(events)})
        pending = remaining
        if pending:
            _stop.wait(0.2)
    for item in result['types']:
        item['name_en'] = labels.get(item['name'], report_text(item['name'], 'en'))
    # Rebuild the scope from validated names and the selected translated type.
    if filters.get('event_type') and filters['event_type'] not in labels and event_translation._has_cjk(event_translation.label(conn, filters['event_type'])):
        raise HTTPException(409, '英文翻譯尚未就緒，請檢查本機翻譯服務後重新產生報表')
    result['scope_label'] = _scope(filters, labels)


def _build(row):
    deadline = time.monotonic() + _timeout()
    last_progress = [0.0, -1]
    def check():
        if _stop.is_set():
            raise ReportStopped()
        if time.monotonic() >= deadline:
            raise ReportTimeout()
    def progress(completed, total=None):
        check()
        # Compatible with a numeric row callback or a named writer phase.
        if isinstance(completed, dict):
            values = completed
            _update(row["id"], phase=values.get("phase", "writing"), completed=int(values.get("completed", 0)), total=int(values.get("total", 0)))
        else:
            done, count = int(completed), int(total or 0)
            now = time.monotonic()
            if done in (0, count) or done - last_progress[1] >= 50 or now - last_progress[0] >= 0.25:
                _update(row["id"], phase="writing", completed=done, total=count)
                last_progress[:] = [now, done]
    temporary = None
    try:
        check()
        filters = db.jload(row["filters"], {})
        tenant_row = db.get().execute("SELECT id,name FROM tenants WHERE id=? AND status='active'", (row["tenant_id"],)).fetchone()
        if tenant_row is None:
            raise HTTPException(400, "客戶已停用或移除")
        # Re-validate device/camera scope using the original tenant; a job never
        # inherits the current global administrator's unrestricted tenant scope.
        service_user = {"tenant_id": row["tenant_id"], "is_super": False}
        filters, tenant = filters_for(service_user, filters)
        _update(row["id"], phase="querying")
        privacy_version = face_privacy.settings(row["tenant_id"])["version"]
        result, events = build_preview(filters, tenant, check)
        if filters.get('language') == 'en':
            _english_export(events, result, filters, check, progress)
        snapshots = _snapshots(row["tenant_id"], events, check) if filters["include_images"] else {}
        context = {"tenant_name": tenant["name"], "scope_label": result["scope_label"],
                   "language": filters.get('language', 'zh-Hant'),
                   "start_date": filters["start_date"], "end_date": filters["end_date"],
                   "time_basis": filters["time_basis"], "generated_at": datetime.now(HK).isoformat(),
                   "summary": result["summary"], "types": result["types"], "days": result["days"], "points": result["points"]}
        target = _job_path(row["tenant_id"], row["id"])
        temporary = _job_path(row["tenant_id"], row["id"], temporary=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-check after creating a directory to reject redirects during setup.
        if _job_path(row["tenant_id"], row["id"]) != target:
            raise ValueError()
        _update(row["id"], phase="writing", completed=0, total=len(events))
        from .report_workbook import write_report
        write_report(str(temporary), context, events, snapshots, include_images=filters["include_images"], progress=progress)
        check()
        size = temporary.stat().st_size
        if size <= 0 or size > 314572800:
            raise HTTPException(400, "報表檔案超過大小上限，請縮小範圍或取消附圖")
        os.chmod(temporary, 0o600)
        with db.write_lock:
            check()
            current = db.get().execute("SELECT status FROM report_jobs WHERE id=?", (row["id"],)).fetchone()
            if current is None or current["status"] != "processing":
                raise HTTPException(409, "報表工作已到期，請重新產生報表")
            os.replace(temporary, target)
            with db.writing() as conn:
                conn.execute("UPDATE report_jobs SET privacy_version=? WHERE id=?", (privacy_version, row["id"]))
                conn.commit()
            _update(row["id"], status="ready", phase="ready", completed=len(events), total=len(events), file_size=size)
    except ReportStopped:
        _update(row["id"], status="queued", phase="queued", completed=0, total=0)
    except Exception as exc:
        from .report_workbook import ReportWorkbookError
        message = (exc.detail if isinstance(exc, HTTPException) else
                   "報表產生逾時，請縮小範圍" if isinstance(exc, ReportTimeout) else
                   str(exc) if isinstance(exc, ReportWorkbookError) else "報表產生失敗，請重新產生")
        _update(row["id"], status="failed", phase="failed", error=str(message)[:300])
        # Do not emit source descriptions, filenames or credentials in logs.
        log.warning("Report %s failed (%s)", row["id"], type(exc).__name__)
    finally:
        _remove_output(row, temporary=True)
        _remove_output(row, temporary=True, writing=True)


def _worker():
    try:
        while not _stop.is_set():
            cleanup()
            with db.writing() as conn:
                row = conn.execute("SELECT * FROM report_jobs WHERE status='queued' ORDER BY created_at,id LIMIT 1").fetchone()
                if row:
                    conn.execute("UPDATE report_jobs SET status='processing',phase='querying',updated_at=? WHERE id=?",
                                 (db.now_iso(), row["id"]))
                    conn.commit()
            if row:
                _build(row)
                continue
            _wake.wait(5)
            _wake.clear()
    except Exception as exc:
        log.error("Report worker stopped (%s)", type(exc).__name__)
    finally:
        conn = getattr(db._local, "conn", None)
        if conn is not None:
            conn.close()
            db._local.conn = None


def start(cfg):
    global _cfg, _thread
    if _thread is not None and _thread.is_alive():
        return
    _cfg = cfg
    _stop.clear()
    _wake.clear()
    _thread = threading.Thread(target=_worker, name="report-export", daemon=True)
    _thread.start()


def stop():
    global _thread
    _stop.set()
    _wake.set()
    if _thread is not None:
        _thread.join(timeout=5)
        if not _thread.is_alive():
            _thread = None
