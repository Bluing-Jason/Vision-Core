"""Tenant-owned, on-demand face-only derivatives. Never serves a raw fallback.

The web app uses only the standard library. CPU inference runs in an isolated
runtime, outside database locks and request threads. Source media is immutable.
"""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime,timezone
from bisect import bisect_right

from . import bus, db, media
from .config import get_config

BASE=Path(__file__).resolve().parents[1]
MODEL_SHA256='8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'
POLICY='visioncore-yunet-soft-v2-captured'
MAX_QUEUE=200
log=logging.getLogger('aiep.face_privacy')
_cfg=None
_stop=threading.Event()
_wake=threading.Event()
_cancel_active=threading.Event()
_thread=None
_child=None
_child_lock=threading.Lock()
_active_media=None
_active_tenant=None

SCHEMA="""
CREATE TABLE IF NOT EXISTS face_privacy_settings(
 tenant_id INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
 image_enabled INTEGER NOT NULL DEFAULT 0,
 video_enabled INTEGER NOT NULL DEFAULT 0,
 version INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL,
 updated_by INTEGER
);
CREATE TABLE IF NOT EXISTS event_face_privacy(
 media_id INTEGER PRIMARY KEY REFERENCES event_media(id) ON DELETE CASCADE,
 tenant_id INTEGER NOT NULL,
 source_key TEXT NOT NULL,
 policy_version INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending',
 storage_key TEXT,
 file_size INTEGER,
 faces INTEGER NOT NULL DEFAULT 0,
 frames INTEGER NOT NULL DEFAULT 0,
 last_error TEXT,
 available_at REAL NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_face_privacy_jobs ON event_face_privacy(status,available_at,media_id);
CREATE TABLE IF NOT EXISTS face_policy_history(
 tenant_id INTEGER NOT NULL,version INTEGER NOT NULL,image_enabled INTEGER NOT NULL,
 video_enabled INTEGER NOT NULL,activated_at TEXT NOT NULL,
 PRIMARY KEY(tenant_id,version)
);
CREATE INDEX IF NOT EXISTS idx_face_policy_time ON face_policy_history(tenant_id,activated_at);
CREATE TABLE IF NOT EXISTS event_face_policy(
 event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
 tenant_id INTEGER NOT NULL,image_enabled INTEGER NOT NULL,video_enabled INTEGER NOT NULL,
 version INTEGER NOT NULL,captured_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orphan_face_policy(
 media_id INTEGER PRIMARY KEY REFERENCES event_media(id) ON DELETE CASCADE,
 tenant_id INTEGER NOT NULL,image_enabled INTEGER NOT NULL,video_enabled INTEGER NOT NULL,
 version INTEGER NOT NULL,captured_at TEXT NOT NULL
);
"""


class FacePrivacyError(Exception):
    def __init__(self,reason):
        super().__init__(reason)
        self.reason=reason


def _data(cfg=None):
    value=cfg if cfg is not None else _cfg if _cfg is not None else get_config()
    return getattr(value,'data',value)


def _has_table(conn,name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None


def settings(tenant_id):
    tid=int(tenant_id)
    conn=db.get()
    row=conn.execute('SELECT * FROM face_privacy_settings WHERE tenant_id=?',(tid,)).fetchone() if _has_table(conn,'face_privacy_settings') else None
    return {'tenant_id':tid,'image_enabled':bool(row['image_enabled']) if row else False,
            'video_enabled':bool(row['video_enabled']) if row else False,'version':row['version'] if row else 0}


def _off(tenant_id):
    return {'tenant_id':int(tenant_id),'image_enabled':False,'video_enabled':False,'version':0}


def _stamp(value):
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError,ValueError,OverflowError):return float('-inf')


def policy_at(tenant_id,when,conn=None):
    conn=conn or db.get()
    if not _has_table(conn,'face_policy_history'):return _off(tenant_id)
    rows=conn.execute('SELECT * FROM face_policy_history WHERE tenant_id=?',(tenant_id,)).fetchall()
    eligible=[r for r in rows if _stamp(r['activated_at'])<=_stamp(when)]
    if not eligible:return _off(tenant_id)
    row=max(eligible,key=lambda r:(_stamp(r['activated_at']),r['version']))
    return {k:bool(row[k]) if k.endswith('_enabled') else row[k] for k in ('tenant_id','image_enabled','video_enabled','version')}


def event_policy(event_id,tenant_id,conn=None):
    conn=conn or db.get()
    row=conn.execute('SELECT * FROM event_face_policy WHERE event_id=? AND tenant_id=?',(event_id,tenant_id)).fetchone() if _has_table(conn,'event_face_policy') else None
    return {k:bool(row[k]) if k.endswith('_enabled') else row[k] for k in ('tenant_id','image_enabled','video_enabled','version')} if row else _off(tenant_id)


def media_policy(row,conn=None):
    conn=conn or db.get()
    if row['event_id'] is not None:return event_policy(row['event_id'],row['tenant_id'],conn)
    p=conn.execute('SELECT * FROM orphan_face_policy WHERE media_id=? AND tenant_id=?',(row['id'],row['tenant_id'])).fetchone() if _has_table(conn,'orphan_face_policy') else None
    return {k:bool(p[k]) if k.endswith('_enabled') else p[k] for k in ('tenant_id','image_enabled','video_enabled','version')} if p else _off(row['tenant_id'])


def capture_event(conn,event_id,tenant_id,when=None):
    if not _has_table(conn,'event_face_policy'):return
    p=policy_at(tenant_id,when,conn) if when is not None else settings(tenant_id)
    conn.execute('INSERT OR IGNORE INTO event_face_policy(event_id,tenant_id,image_enabled,video_enabled,version,captured_at) VALUES(?,?,?,?,?,?)',
                 (event_id,tenant_id,int(p['image_enabled']),int(p['video_enabled']),p['version'],when or db.now_iso()))


def capture_media(conn,row,when=None):
    if row is None or row['event_id'] is not None or not _has_table(conn,'orphan_face_policy'):return
    p=policy_at(row['tenant_id'],when,conn) if when is not None else settings(row['tenant_id'])
    conn.execute('INSERT OR IGNORE INTO orphan_face_policy(media_id,tenant_id,image_enabled,video_enabled,version,captured_at) VALUES(?,?,?,?,?,?)',
                 (row['id'],row['tenant_id'],int(p['image_enabled']),int(p['video_enabled']),p['version'],when or db.now_iso()))


def _backfill_policies(conn):
    # One-time recovery from actual settings-change timestamps, never from the
    # current switch. Events before the feature existed retain unmasked originals.
    if db.get_meta('face-captured-policy-v1')=='done':return
    history={}
    for r in conn.execute("SELECT tenant_id,detail,created_at FROM audit_logs WHERE action='privacy.settings' ORDER BY id"):
        p=db.jload(r['detail'],{})
        if not isinstance(p,dict) or not all(isinstance(p.get(k),bool) for k in ('image_enabled','video_enabled')):continue
        history.setdefault(r['tenant_id'],[]).append((r['created_at'],p))
    for tid,changes in history.items():
        for version,(when,p) in enumerate(changes,1):
            conn.execute('INSERT OR IGNORE INTO face_policy_history VALUES(?,?,?,?,?)',(tid,version,int(p['image_enabled']),int(p['video_enabled']),when))
    for r in conn.execute('SELECT * FROM face_privacy_settings').fetchall():
        conn.execute('INSERT OR REPLACE INTO face_policy_history VALUES(?,?,?,?,?)',(r['tenant_id'],r['version'],r['image_enabled'],r['video_enabled'],r['updated_at']))
    timelines={}
    for r in conn.execute('SELECT * FROM face_policy_history'):
        timelines.setdefault(r['tenant_id'],[]).append((_stamp(r['activated_at']),dict(r)))
    for rows in timelines.values():rows.sort(key=lambda x:(x[0],x[1]['version']))
    for table,key,target,condition,stamp in [
            ('events','id','event_face_policy','1=1','created_at'),
            ('event_media','id','orphan_face_policy','event_id IS NULL','COALESCE(received_at,created_at)')]:
        cur=conn.execute(f'SELECT id,tenant_id,{stamp} AS stamp FROM {table} WHERE {condition}')
        for rows in iter(lambda:cur.fetchmany(500),[]):
            values=[]
            for r in rows:
                timeline=timelines.get(r['tenant_id'],[])
                index=bisect_right([item[0] for item in timeline],_stamp(r['stamp']))-1
                p=timeline[index][1] if index>=0 else _off(r['tenant_id'])
                values.append((r['id'],r['tenant_id'],int(p['image_enabled']),int(p['video_enabled']),p['version'],r['stamp']))
            conn.executemany(f'INSERT OR IGNORE INTO {target} VALUES(?,?,?,?,?,?)',values)
    conn.execute("INSERT INTO meta(key,value) VALUES('face-captured-policy-v1','done') ON CONFLICT(key) DO UPDATE SET value='done'")


def enabled(row):
    policy=media_policy(row)
    mime=str(row['mime_type'] or '').lower()
    # Historic rows can lack MIME metadata. Known image kinds must never become
    # an original-download bypass merely because that optional field is empty.
    if mime.startswith('image/') or row['media_type'] in ('snapshot','image','face','thumbnail','heatmap_density','heatmap_feature'):
        return policy['image_enabled']
    return policy['video_enabled'] if row['media_type']=='video' or mime.startswith('video/') else False


def _root(cfg=None):
    return Path(_data(cfg)['storage']['media_dir']).resolve()


def _source(row,cfg):
    if row['upload_status']!='stored' or not row['storage_key']:
        raise FacePrivacyError('source_missing')
    root=_root(cfg)
    try:
        key=row['storage_key']
        if Path(key.replace('\\','/')).parts[0]!='t%d'%row['tenant_id']:
            raise ValueError()
        path=Path(media.abs_path(str(root),key))
        tenant=root/('t%d'%row['tenant_id'])
        if tenant not in path.parents or not path.is_file():raise ValueError()
        size=path.stat().st_size
        cap=314572800 if row['media_type']=='video' else 20971520
        if size<1 or size>cap or (row['file_size'] and int(row['file_size'])!=size):raise ValueError()
        return path
    except (OSError,ValueError,IndexError,TypeError,RuntimeError):
        raise FacePrivacyError('source_missing') from None


def _hash_file(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1048576),b''):digest.update(chunk)
    return digest.hexdigest()


def fingerprint(row,cfg):
    path=_source(row,cfg)
    stat=path.stat()
    values=[POLICY,row['id'],row['tenant_id'],row['storage_key'],row['checksum'] or '',stat.st_size,stat.st_mtime_ns,media_policy(row)['version']]
    return hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def _key(row,digest):
    return 't%d/face-privacy/%d-%s.%s'%(row['tenant_id'],row['id'],digest,'mp4' if row['media_type']=='video' else 'jpg')


def _path(cfg,key):
    if not isinstance(key,str) or not re.fullmatch(r't[1-9]\d*/face-privacy/[1-9]\d*-[0-9a-f]{64}\.(?:jpg|mp4)',key):
        raise FacePrivacyError('invalid_cache_path')
    root=_root(cfg)
    expected=root/key
    if expected.resolve()!=expected or root not in expected.parents:
        raise FacePrivacyError('invalid_cache_path')
    return expected


def _partial(path):
    # Exact names can be recovered after a crash, without traversing other jobs.
    part=path.with_name('.'+path.stem+'.part'+path.suffix)
    if part.resolve()!=part:raise FacePrivacyError('invalid_cache_path')
    return part


def _job(conn,row):
    if not _has_table(conn,'event_face_privacy'):return None
    return conn.execute('SELECT * FROM event_face_privacy WHERE media_id=? AND tenant_id=?',(row['id'],row['tenant_id'])).fetchone()


def runtime_state(cfg=None):
    data=_data(cfg)
    section=data.get('face_privacy',{})
    try:
        python=Path(section.get('local_python') or BASE/('.privacy-venv/Scripts/python.exe' if os.name=='nt' else '.privacy-venv/bin/python'))
        model=Path(section.get('model_path') or BASE/'app/privacy_assets/face_detection_yunet_2023mar.onnx')
        if not python.is_absolute():python=BASE/python
        if not model.is_absolute():model=BASE/model
        if not python.is_file():return {'ready':False,'video_ready':False,'reason':'face_runtime_missing'}
        if not model.is_file() or model.stat().st_size>1000000 or hashlib.sha256(model.read_bytes()).hexdigest()!=MODEL_SHA256:
            return {'ready':False,'video_ready':False,'reason':'face_model_missing_or_invalid'}
        marker=python.parent.parent/'visioncore-face-ready.json'
        if not marker.is_file() or marker.stat().st_size>16384:return {'ready':False,'video_ready':False,'reason':'face_runtime_not_ready'}
        info=json.loads(marker.read_text(encoding='utf-8'))
        if info.get('ready') is not True or info.get('model_sha256')!=MODEL_SHA256:
            return {'ready':False,'video_ready':False,'reason':'face_runtime_not_ready'}
        video=data.get('video_playback',{})
        tools=[shutil.which(str(section.get(n+'_path') or video.get(n+'_path') or n)) for n in ['ffmpeg','ffprobe']]
        return {'ready':True,'video_ready':all(tools),'reason':None if all(tools) else 'face_ffmpeg_missing'}
    except (OSError,ValueError,TypeError,AttributeError):
        return {'ready':False,'video_ready':False,'reason':'face_configuration_invalid'}


def _options(cfg,is_video):
    state=runtime_state(cfg)
    if not state['ready'] or (is_video and not state['video_ready']):
        raise FacePrivacyError(state['reason'])
    data=_data(cfg);section=data.get('face_privacy',{});video=data.get('video_playback',{})
    def bounded(key,default,maximum):
        try:return min(maximum,max(5,float(section.get(key,default))))
        except (ValueError,TypeError):return default
    return {'python':str(section.get('local_python') or BASE/('.privacy-venv/Scripts/python.exe' if os.name=='nt' else '.privacy-venv/bin/python')),
            'model':str(section.get('model_path') or BASE/'app/privacy_assets/face_detection_yunet_2023mar.onnx'),
            'ffmpeg':shutil.which(str(section.get('ffmpeg_path') or video.get('ffmpeg_path') or 'ffmpeg')),
            'ffprobe':shutil.which(str(section.get('ffprobe_path') or video.get('ffprobe_path') or 'ffprobe')),
            'timeout':bounded('video_timeout_seconds',600,600) if is_video else bounded('image_timeout_seconds',60,120)}


def ready_path(conn,row,cfg):
    if not enabled(row):return None
    try:
        digest=fingerprint(row,cfg);job=_job(conn,row)
        if not job or job['status']!='ready' or job['source_key']!=digest or job['storage_key']!=_key(row,digest):return None
        path=_path(cfg,job['storage_key'])
        if path.is_file() and path.stat().st_size==job['file_size'] and job['file_size']>0:return str(path)
    except (FacePrivacyError,OSError,ValueError,TypeError):pass
    return None


def _brief(job,version):
    result={'enabled':True,'version':version,'status':job['status']}
    if job['last_error']:result['reason']=job['last_error']
    if job['status']=='failed':result['retry_after_seconds']=max(0,int(job['available_at']-time.time()+.999))
    if job['status']=='ready':result['faces']=job['faces'];result['frames']=job['frames']
    return result


def request(conn,row,cfg,retry_failed=False):
    version=media_policy(row)['version']
    if not enabled(row):return {'enabled':False,'version':version,'status':'disabled'}
    try:
        digest=fingerprint(row,cfg)
        cached=ready_path(conn,row,cfg)
        if cached:return _brief(_job(conn,row),version)
        _options(cfg,row['media_type']=='video')
        if not _has_table(conn,'event_face_privacy'):raise FacePrivacyError('face_schema_missing')
    except (FacePrivacyError,OSError) as exc:
        return {'enabled':True,'version':version,'status':'unavailable','reason':getattr(exc,'reason','source_missing')}
    with db.writing() as write:
        current=write.execute('SELECT * FROM event_media WHERE id=? AND tenant_id=?',(row['id'],row['tenant_id'])).fetchone()
        if not current or not enabled(current) or fingerprint(current,cfg)!=digest:
            return {'enabled':True,'version':version,'status':'unavailable','reason':'source_changed'}
        job=_job(write,current)
        if job and job['source_key']==digest:
            if job['status'] in ('pending','processing'):_wake.set();return _brief(job,version)
            if job['status']=='failed' and (not retry_failed or job['available_at']>time.time()):return _brief(job,version)
        if write.execute("SELECT COUNT(*) FROM event_face_privacy WHERE status IN ('pending','processing')").fetchone()[0]>=MAX_QUEUE:
            return {'enabled':True,'version':version,'status':'unavailable','reason':'face_queue_full','retry_after_seconds':5}
        if job:
            cancel([row['id']])
            for old in cleanup_paths(write,[row['id']],cfg):
                try:Path(old).unlink(missing_ok=True)
                except OSError:pass
        write.execute("INSERT INTO event_face_privacy(media_id,tenant_id,source_key,policy_version,status,updated_at)"
                      " VALUES(?,?,?,?,'pending',?) ON CONFLICT(media_id) DO UPDATE SET tenant_id=excluded.tenant_id,"
                      "source_key=excluded.source_key,policy_version=excluded.policy_version,status='pending',storage_key=NULL,"
                      "file_size=NULL,faces=0,frames=0,last_error=NULL,available_at=0,updated_at=excluded.updated_at",
                      (row['id'],row['tenant_id'],digest,version,db.now_iso()))
        write.commit()
    _wake.set()
    return {'enabled':True,'version':version,'status':'pending'}


def wait_path(row,cfg,timeout=25,cancel=None):
    deadline=time.monotonic()+max(0,timeout)
    while True:
        if cancel:cancel()
        if not enabled(row):raise FacePrivacyError('face_policy_changed')
        state=request(db.get(),row,cfg)
        if state['status']=='ready':
            path=ready_path(db.get(),row,cfg)
            if path:return path
        if state['status'] in ('failed','unavailable'):raise FacePrivacyError(state.get('reason','face_processing_failed'))
        if time.monotonic()>=deadline:raise FacePrivacyError('face_processing_pending')
        _stop.wait(.1)
        if _stop.is_set():raise FacePrivacyError('cancelled')


def _terminate(process):
    if process is None or process.poll() is not None:return
    try:
        if os.name=='nt':
            subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        else:os.killpg(process.pid,signal.SIGTERM)
        process.wait(timeout=3)
    except (OSError,subprocess.SubprocessError):
        try:
            if os.name!='nt':os.killpg(process.pid,signal.SIGKILL)
            else:process.kill()
            process.wait(timeout=3)
        except (OSError,subprocess.SubprocessError):pass


def cancel(media_ids):
    with _child_lock:
        if _active_media in set(media_ids):
            _cancel_active.set();_terminate(_child)


def cancel_tenant(tenant_id):
    with _child_lock:
        if _active_tenant==tenant_id:
            _cancel_active.set();_terminate(_child)


def cleanup_paths(conn,media_ids,cfg):
    result=[]
    if not _has_table(conn,'event_face_privacy'):return result
    for mid in set(media_ids):
        job=conn.execute('SELECT * FROM event_face_privacy WHERE media_id=?',(mid,)).fetchone()
        if not job:continue
        # Only this persisted media identity is eligible, including partial output.
        row=conn.execute('SELECT * FROM event_media WHERE id=? AND tenant_id=?',(mid,job['tenant_id'])).fetchone()
        if not row:continue
        try:
            expected=_path(cfg,_key(row,job['source_key']))
            result.extend([str(expected),str(_partial(expected))])
        except (FacePrivacyError,ValueError,OSError):pass
    return result


def init(cfg=None):
    global _cfg
    if cfg is not None:_cfg=cfg
    with db.writing() as conn:
        conn.executescript(SCHEMA)
        _backfill_policies(conn)
        conn.execute("UPDATE event_face_privacy SET status='pending',updated_at=? WHERE status='processing'",(db.now_iso(),))
        conn.commit()
    for job in db.get().execute("SELECT * FROM event_face_privacy WHERE status='pending'").fetchall():
        for path in cleanup_paths(db.get(),[job['media_id']],cfg):
            if '.part.' in Path(path).name:
                try:Path(path).unlink(missing_ok=True)
                except OSError:pass


def _update(job,status,reason=None,**extra):
    values={'status':status,'last_error':reason,'updated_at':db.now_iso(),**extra}
    with db.writing() as conn:
        conn.execute('UPDATE event_face_privacy SET '+','.join(k+'=?' for k in values)+' WHERE media_id=? AND tenant_id=? AND source_key=?',
                     list(values.values())+[job['media_id'],job['tenant_id'],job['source_key']])
        conn.commit()


def _process(job,cfg):
    global _child,_active_media,_active_tenant
    part=None;process=None
    _cancel_active.clear()
    with _child_lock:_active_media=job['media_id'];_active_tenant=job['tenant_id']
    try:
        row=db.get().execute('SELECT * FROM event_media WHERE id=? AND tenant_id=?',(job['media_id'],job['tenant_id'])).fetchone()
        if not row or not enabled(row) or fingerprint(row,cfg)!=job['source_key']:raise FacePrivacyError('source_changed')
        options=_options(cfg,row['media_type']=='video');source=_source(row,cfg)
        original_hash=_hash_file(source)
        if row['checksum'] and re.fullmatch('[0-9a-fA-F]{64}',row['checksum']) and original_hash!=row['checksum'].lower():raise FacePrivacyError('source_changed')
        target=_path(cfg,_key(row,job['source_key']));target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        target=_path(cfg,_key(row,job['source_key']));part=_partial(target)
        if part.exists():part.unlink()
        body={'mode':'video' if row['media_type']=='video' else 'image','source':str(source),'output':str(part),
              'model_path':options['model'],'ffmpeg_path':options['ffmpeg'],'ffprobe_path':options['ffprobe'],'threads':1}
        allowed={'PATH','SYSTEMROOT','WINDIR','TEMP','TMP','TMPDIR','USERPROFILE','HOME','LD_LIBRARY_PATH','DYLD_LIBRARY_PATH'}
        env={k:v for k,v in os.environ.items() if k.upper() in allowed}
        env.update({'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','OPENCV_LOG_LEVEL':'SILENT'})
        kwargs={'start_new_session':True} if os.name!='nt' else {'creationflags':getattr(subprocess,'CREATE_NO_WINDOW',0)}
        with _child_lock:
            if _stop.is_set() or _cancel_active.is_set():raise FacePrivacyError('cancelled')
            process=subprocess.Popen([options['python'],'-I','-u',str(BASE/'app/face_worker.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=str(BASE),env=env,**kwargs)
            _child=process
        payload=json.dumps(body).encode();deadline=time.monotonic()+options['timeout']
        first=True
        while True:
            if _stop.is_set() or _cancel_active.is_set():raise FacePrivacyError('cancelled')
            if time.monotonic()>deadline:raise FacePrivacyError('face_processing_timeout')
            if part.exists() and part.stat().st_size>314572800:raise FacePrivacyError('output_size_limit')
            try:
                out,err=process.communicate(input=payload if first else None,timeout=.2)
                break
            except subprocess.TimeoutExpired:first=False
        if len(out)>16384:raise FacePrivacyError('face_processing_failed')
        try:result=json.loads(out)
        except (ValueError,UnicodeError):raise FacePrivacyError('face_processing_failed') from None
        if process.returncode or result.get('ok') is not True:
            reason=result.get('reason','face_processing_failed')
            if not re.fullmatch('[a-z_]{1,80}',str(reason)):reason='face_processing_failed'
            raise FacePrivacyError(reason)
        if not part.is_file() or part.stat().st_size<1 or part.stat().st_size>314572800:raise FacePrivacyError('invalid_output')
        with part.open('rb') as stream:output_mime=media.sniff_mime(stream.read(64))
        if output_mime!=('video/mp4' if row['media_type']=='video' else 'image/jpeg'):raise FacePrivacyError('invalid_output')
        try:
            faces=int(result.get('faces',0));frames=int(result.get('frames',0))
            if faces<0 or frames<0:raise ValueError()
        except (ValueError,TypeError,OverflowError):raise FacePrivacyError('invalid_output') from None
        if source.stat().st_size>314572800 or _hash_file(source)!=original_hash:raise FacePrivacyError('source_changed')
        os.chmod(part,0o600)
        with db.writing() as conn:
            current=conn.execute('SELECT * FROM event_media WHERE id=? AND tenant_id=?',(row['id'],row['tenant_id'])).fetchone()
            active=_job(conn,row)
            if _stop.is_set() or _cancel_active.is_set() or not current or not enabled(current) or fingerprint(current,cfg)!=job['source_key'] or not active or active['source_key']!=job['source_key']:raise FacePrivacyError('source_changed')
            os.replace(part,target)
            _update(job,'ready',storage_key=_key(row,job['source_key']),file_size=target.stat().st_size,
                    faces=faces,frames=frames,available_at=0)
        bus.publish('media.ready',row['tenant_id'],{'event_id':row['event_id'],'media_id':row['id'],'privacy':True})
    except Exception as exc:
        _terminate(process)
        reason=getattr(exc,'reason','face_processing_failed')
        if _stop.is_set():_update(job,'pending')
        else:_update(job,'failed',reason,available_at=time.time()+300)
        log.info('Face derivative %s %s',job['media_id'],reason)
    finally:
        if part is not None:
            try:part.unlink(missing_ok=True)
            except OSError:pass
        with _child_lock:
            if _child is process:_child=None
            _active_media=None;_active_tenant=None


def _worker():
    try:
        while not _stop.is_set():
            with db.writing() as conn:
                job=conn.execute("SELECT * FROM event_face_privacy WHERE status='pending' ORDER BY updated_at,media_id LIMIT 1").fetchone()
                if job:
                    conn.execute("UPDATE event_face_privacy SET status='processing',updated_at=? WHERE media_id=? AND source_key=?",(db.now_iso(),job['media_id'],job['source_key']))
                    conn.commit()
            if job:_process(job,_cfg)
            else:_wake.wait(2);_wake.clear()
    except Exception as exc:log.error('Face worker stopped (%s)',type(exc).__name__)
    finally:
        conn=getattr(db._local,'conn',None)
        if conn is not None:conn.close();db._local.conn=None


def start(cfg):
    global _cfg,_thread
    if _thread is not None and _thread.is_alive():return
    _cfg=cfg;_stop.clear();_wake.clear()
    _thread=threading.Thread(target=_worker,name='face-privacy',daemon=True);_thread.start()


def stop():
    global _thread
    _stop.set();_wake.set()
    with _child_lock:_cancel_active.set();_terminate(_child)
    if _thread is not None:
        _thread.join(timeout=5)
        if not _thread.is_alive():_thread=None
