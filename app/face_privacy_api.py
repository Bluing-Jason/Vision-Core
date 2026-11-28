"""Customer-shared settings and authorized privacy job status."""
import json
from fastapi import APIRouter,Request,HTTPException
from fastapi.responses import JSONResponse
from . import auth,db,bus,face_privacy as face

router=APIRouter()


def can_manage(user):
    return user['role'] in auth.ROLE_CAN_ADMIN or (user.get('tenant_id') is not None and bool(user.get('face_privacy_access')))


def _allow_read(user):
    if not user['is_super'] and not can_manage(user):raise HTTPException(403,'未獲授人臉馬賽克設定權限')


def _tenant(user,requested=None):
    if requested is None:
        requested=user.get('tenant_id')
        if requested is None and user['is_super']:
            row=db.get().execute("SELECT id FROM tenants WHERE status='active' ORDER BY id LIMIT 1").fetchone()
            requested=row['id'] if row else None
    if isinstance(requested,bool):raise HTTPException(400,'客戶格式不正確')
    try:
        tid=int(requested)
        if tid<1 or (isinstance(requested,float) and requested!=tid):raise ValueError()
    except (ValueError,TypeError,OverflowError):raise HTTPException(400,'請先選擇客戶') from None
    auth.assert_tenant(user,tid)
    row=db.get().execute("SELECT id,name FROM tenants WHERE id=? AND status='active'",(tid,)).fetchone()
    if row is None:raise HTTPException(404,'找不到客戶')
    return dict(row)


def _public(user,tenant):
    from .main import cfg
    return {**face.settings(tenant['id']),'tenant_name':tenant['name'],'can_edit':can_manage(user),'runtime':face.runtime_state(cfg)}


async def _body(request):
    raw=await request.body()
    if len(raw)>8192:raise HTTPException(400,'設定內容過長')
    try:
        body=json.loads(raw)
        if not isinstance(body,dict):raise ValueError()
        return body
    except (ValueError,UnicodeError,RecursionError):raise HTTPException(400,'設定格式不正確') from None


@router.get('/api/v1/face-privacy/options')
def options(request:Request):
    user=auth.current_user(request);_allow_read(user)
    selected=_tenant(user)
    rows=db.get().execute("SELECT id,name FROM tenants WHERE status='active'"+('' if user['is_super'] else ' AND id=?')+' ORDER BY id',[] if user['is_super'] else [user['tenant_id']]).fetchall()
    return JSONResponse({'tenants':[dict(row) for row in rows],'default_tenant_id':selected['id'],'can_pick_tenant':user['is_super'],'can_edit':can_manage(user)},headers={'Cache-Control':'no-store'})


@router.get('/api/v1/face-privacy')
def read(request:Request,tenant_id:int=None):
    user=auth.current_user(request);_allow_read(user)
    return JSONResponse(_public(user,_tenant(user,tenant_id)),headers={'Cache-Control':'no-store'})


@router.post('/api/v1/face-privacy')
async def save(request:Request):
    user=auth.current_user(request)
    if not can_manage(user):raise HTTPException(403,'未獲授人臉馬賽克設定權限')
    body=await _body(request)
    if set(body)-{'tenant_id','image_enabled','video_enabled','expected_version'}:raise HTTPException(400,'包含不支援的設定')
    tenant=_tenant(user,body.get('tenant_id'))
    for name in ['image_enabled','video_enabled']:
        if not isinstance(body.get(name),bool):raise HTTPException(400,'圖片及影片開關須為 true 或 false')
    version=body.get('expected_version')
    if not isinstance(version,int) or isinstance(version,bool) or version<0:raise HTTPException(400,'設定版本格式不正確')
    with db.writing() as conn:
        previous=face.settings(tenant['id'])
        if version!=previous['version']:raise HTTPException(409,'設定已被其他帳號更新，請重新載入後再儲存')
        changed=any(previous[k]!=body[k] for k in ['image_enabled','video_enabled'])
        if changed:
            activated=db.now_iso()
            conn.execute('INSERT INTO face_privacy_settings(tenant_id,image_enabled,video_enabled,version,updated_at,updated_by) VALUES(?,?,?,?,?,?)'
                         ' ON CONFLICT(tenant_id) DO UPDATE SET image_enabled=excluded.image_enabled,video_enabled=excluded.video_enabled,version=excluded.version,updated_at=excluded.updated_at,updated_by=excluded.updated_by',
                         (tenant['id'],int(body['image_enabled']),int(body['video_enabled']),version+1,activated,user['id']))
            conn.execute('INSERT INTO face_policy_history VALUES(?,?,?,?,?)',(tenant['id'],version+1,int(body['image_enabled']),int(body['video_enabled']),activated))
            conn.commit()
    if changed:
        db.audit(tenant['id'],user['id'],'privacy.settings','tenant',tenant['id'],json.dumps({'image_enabled':body['image_enabled'],'video_enabled':body['video_enabled']}),auth.client_ip(request))
        bus.publish('privacy.settings.changed',tenant['id'],face.settings(tenant['id']))
    return JSONResponse(_public(user,tenant),headers={'Cache-Control':'no-store'})


@router.get('/api/v1/media/{media_id}/privacy')
def media_state(media_id:int,request:Request,t:int=None,e:int=None,s:str=None):
    from .main import cfg,_authorized_media
    row=_authorized_media(media_id,request,t,e,s)
    return JSONResponse(face.request(db.get(),row,cfg),headers={'Cache-Control':'no-store'})


@router.post('/api/v1/media/{media_id}/privacy')
async def media_retry(media_id:int,request:Request,t:int=None,e:int=None,s:str=None):
    from .main import cfg,_authorized_media
    row=_authorized_media(media_id,request,t,e,s)
    body=await _body(request)
    if set(body)!={'retry_failed'} or not isinstance(body['retry_failed'],bool):raise HTTPException(400,'重試設定格式不正確')
    return JSONResponse(face.request(db.get(),row,cfg,retry_failed=body['retry_failed']),headers={'Cache-Control':'no-store'})
