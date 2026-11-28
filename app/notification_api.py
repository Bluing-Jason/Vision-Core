"""Administrator-only notification management. No secrets in responses or audits."""
import json

from fastapi import APIRouter, HTTPException, Request, Query
from starlette.concurrency import run_in_threadpool

from . import auth, db, notifications as nt

router = APIRouter(prefix="/api/v1/notifications")


def tenant(request, tenant_id):
    u = auth.current_user(request)
    auth.require_admin(u)
    auth.assert_tenant(u, tenant_id)
    row = db.get().execute("SELECT id FROM tenants WHERE id=? AND status='active'", (tenant_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "找不到客戶")
    return u


def channel_ok(channel):
    if channel not in nt.CHANNELS:
        raise HTTPException(404, "找不到通知通道")


def audit(u, tid, action, request, target):
    with db.writing():
        db.audit(tid, u["id"], action, "notification", target, None, auth.client_ip(request))


@router.get("/settings")
def get_settings(request: Request, tenant_id: int):
    tenant(request, tenant_id)
    return {**{channel: nt.public_settings(tenant_id, channel) for channel in nt.CHANNELS},
            'schedule':nt.schedule.public(db.get(),tenant_id)}


@router.put('/schedule')
async def put_schedule(request:Request,tenant_id:int):
    u=tenant(request,tenant_id)
    raw=bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw)>16384:raise HTTPException(413,'設定內容過大')
    try:
        body=json.loads(raw)
        result=await run_in_threadpool(nt.save_schedule,tenant_id,body)
    except (ValueError,TypeError) as exc:
        raise HTTPException(400,str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(409,str(exc)) from None
    audit(u,tenant_id,'notification.schedule',request,'schedule')
    return result


@router.get('/cameras')
def cameras(request: Request, tenant_id: int):
    tenant(request, tenant_id)
    return {'cameras': nt.camera_options(tenant_id)}


@router.put("/settings/{channel}")
async def put_settings(channel: str, request: Request, tenant_id: int):
    u = tenant(request, tenant_id)
    channel_ok(channel)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        # Up to 20 recipients may each select 200 camera identities.
        if len(raw) > 262144:
            raise HTTPException(413, "設定內容過大")
    try:
        body = json.loads(raw)
        if not isinstance(body, dict) or type(body.get("version")) is not int:
            raise ValueError("請重新載入設定後再儲存")
        result = await run_in_threadpool(nt.save_settings, tenant_id, channel, body, body["version"])
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    audit(u, tenant_id, "notification.settings", request, channel)
    return result


@router.post("/test/{channel}")
async def test(channel: str, request: Request, tenant_id: int):
    u = tenant(request, tenant_id)
    channel_ok(channel)
    try:
        await run_in_threadpool(nt.enqueue_test, tenant_id, channel)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    audit(u, tenant_id, "notification.test", request, channel)
    return {"ok": True, "message": "測試通知已排隊，請查看發送紀錄"}


@router.get("/logs")
def logs(request: Request, tenant_id: int, limit: int = Query(50, ge=1, le=100),
         offset: int = Query(0, ge=0)):
    tenant(request, tenant_id)
    conn = db.get()
    rows = conn.execute("SELECT id,channel,event_id,recipient,is_test,status,attempts,last_error,language,recipient_note,"
                        " created_at,updated_at,sent_at,available_at FROM notification_jobs"
                        " WHERE tenant_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
                        (tenant_id, limit, offset)).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM notification_jobs WHERE tenant_id=?", (tenant_id,)).fetchone()[0]
    return {"logs": [dict(r) for r in rows], "total": total}


@router.post("/logs/{job_id}/retry")
async def retry(job_id: int, request: Request, tenant_id: int):
    u = tenant(request, tenant_id)
    try:
        await run_in_threadpool(nt.retry_job, tenant_id, job_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    audit(u, tenant_id, "notification.retry", request, job_id)
    return {"ok": True}
