"""Hong Kong customer defaults and recipient overrides, without catch-up."""
import json
import hashlib
import re
from datetime import datetime, timedelta, timezone

HK = timezone(timedelta(hours=8))
OUTSIDE = '不在客戶通知時段內，只保留平台記錄，不補發通知'
CHANGED = '客戶通知時段已更改，取消待發通知；不補發'
EXPIRED = '原通知時段已結束，取消通知；不會在下一時段補發'
RECIPIENT_CHANGED = '收件人通知時段已更改，取消通知；不補發'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS notification_schedules (
 tenant_id INTEGER PRIMARY KEY, settings TEXT NOT NULL,
 version INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notification_schedule_events (
 tenant_id INTEGER NOT NULL, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
 version INTEGER NOT NULL, admitted INTEGER NOT NULL, deadline REAL,
 PRIMARY KEY(tenant_id,event_id)
);
CREATE TABLE IF NOT EXISTS notification_recipient_schedule_events (
 tenant_id INTEGER NOT NULL, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
 channel TEXT NOT NULL, recipient TEXT NOT NULL, version INTEGER NOT NULL, customer_version INTEGER NOT NULL,
 admitted INTEGER NOT NULL, deadline REAL,
 PRIMARY KEY(tenant_id,event_id,channel,recipient)
);
'''


def now():
    return datetime.now(timezone.utc)


def public(conn, tenant_id):
    row = conn.execute('SELECT * FROM notification_schedules WHERE tenant_id=?', (tenant_id,)).fetchone()
    return {**json.loads(row['settings']), 'version':row['version'], 'updated_at':row['updated_at']} if row else {
        'enabled':False, 'timezone':'Asia/Hong_Kong', 'slots':[], 'version':0, 'updated_at':None}


def validate(body):
    if not isinstance(body, dict) or set(body)-{'enabled','timezone','slots','version'}:
        raise ValueError('通知時段設定格式不正確')
    if type(body.get('version')) is not int or body['version'] < 0:
        raise ValueError('請重新載入通知時段設定')
    if type(body.get('enabled')) is not bool or body.get('timezone', 'Asia/Hong_Kong') != 'Asia/Hong_Kong':
        raise ValueError('通知時段須使用香港時間及有效開關')
    rows = body.get('slots', [])
    if not isinstance(rows, list) or len(rows)>21 or (body['enabled'] and not rows):
        raise ValueError('啟用時請設定 1 至 21 個通知時段')
    slots=[]
    for row in rows:
        if not isinstance(row, dict) or set(row)-{'days','start','end','all_day'}:
            raise ValueError('通知時段設定格式不正確')
        days=row.get('days')
        if not isinstance(days,list) or not 1<=len(days)<=7 or any(type(x) is not int or not 0<=x<=6 for x in days):
            raise ValueError('每個通知時段至少選擇一個星期日子')
        all_day=row.get('all_day',False)
        if type(all_day) is not bool:
            raise ValueError('通知時段設定格式不正確')
        start,end=row.get('start'),row.get('end')
        if any(not isinstance(x,str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',x) for x in (start,end)):
            raise ValueError('通知時段時間須為 HH:MM')
        if not all_day and start==end:
            raise ValueError('開始及結束時間不可相同；全日請勾選全日')
        slots.append({'days':sorted(set(days)), 'start':'00:00' if all_day else start,
                      'end':'00:00' if all_day else end,'all_day':all_day})
    return {'enabled':body['enabled'],'timezone':'Asia/Hong_Kong','slots':slots}


def window(policy, stamp):
    """False = closed, None = continuous all hours, float = exclusive window end."""
    if not policy['enabled']:
        return None
    local=stamp.astimezone(HK)
    monday=(local-timedelta(days=local.weekday())).replace(hour=0,minute=0,second=0,microsecond=0)
    intervals=[]
    for week in (-1,0,1):
        for slot in policy['slots']:
            for day in slot['days']:
                base=monday+timedelta(days=week*7+day)
                sh,sm=map(int,slot['start'].split(':'));eh,em=map(int,slot['end'].split(':'))
                start=base+timedelta(hours=sh,minutes=sm)
                end=base+timedelta(hours=eh,minutes=em)
                if slot['all_day'] or end<=start:end+=timedelta(days=1)
                intervals.append((start.timestamp(),end.timestamp()))
    merged=[]
    for start,end in sorted(intervals):
        if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else:merged.append((start,end))
    if any(end-start>=7*86400 for start,end in merged):return None
    moment=stamp.timestamp()
    return next((end for start,end in merged if start<=moment<end),False)


def save(conn, tenant_id, body):
    policy=validate(body)
    old=public(conn,tenant_id)
    if old['version']!=body['version']:raise RuntimeError('通知時段已被其他人修改，請重新載入')
    stamp=now().isoformat(timespec='milliseconds')
    conn.execute('INSERT INTO notification_schedules VALUES(?,?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET settings=excluded.settings,version=excluded.version,updated_at=excluded.updated_at',
                 (tenant_id,json.dumps(policy,ensure_ascii=False),old['version']+1,stamp))
    conn.execute("UPDATE notification_jobs SET status='cancelled',last_error=?,updated_at=? WHERE tenant_id=? AND status IN ('pending','retry')",(CHANGED,stamp,tenant_id))
    return public(conn,tenant_id)


def admit(conn,event):
    policy=public(conn,event['tenant_id'])
    return _admit(conn,event,policy,None)


def recipient_admission(conn,event,config,recipient):
    custom=recipient.get('schedule')
    if custom is None:return admit(conn,event)
    customer=public(conn,event['tenant_id'])
    stamps=[s for s in (config['updated_at'],customer['updated_at']) if s]
    updated=max(stamps,key=lambda s:datetime.fromisoformat(s.replace('Z','+00:00')))
    policy={**custom,'version':config['version'],'updated_at':updated,'customer_version':customer['version']}
    result=_admit(conn,event,policy,(config['channel'],recipient['address'].casefold()))
    if result is not None:
        # The customer version still protects against queued work surviving a
        # customer-wide schedule edit. Actual hours come from this override.
        result['version']=customer['version']
    return result


def _admit(conn,event,policy,recipient):
    table='notification_recipient_schedule_events' if recipient else 'notification_schedule_events'
    where='tenant_id=? AND event_id=?'+(' AND channel=? AND recipient=?' if recipient else '')
    identity=(event['tenant_id'],event['id'])+(recipient or ())
    saved=conn.execute('SELECT * FROM '+table+' WHERE '+where,identity).fetchone()
    if saved:
        if not saved['admitted'] or saved['version']!=policy['version']:return None
        if recipient and saved['customer_version']!=policy['customer_version']:return None
        if window(policy,now()) is False or (saved['deadline'] is not None and now().timestamp()>=saved['deadline']):return None
        return {'version':saved['version'],'deadline':saved['deadline']}
    deadline=window(policy,now())
    allowed=deadline is not False
    if policy['version'] or policy['enabled']:
        try:
            created=datetime.fromisoformat(event['created_at'].replace('Z','+00:00'))
            if created.tzinfo is None:created=created.replace(tzinfo=timezone.utc)
            if policy['updated_at'] and created<datetime.fromisoformat(policy['updated_at']):allowed=False
            source_end=window(policy,created)
            if source_end is False or (source_end is not None and now().timestamp()>=source_end):allowed=False
            if source_end is not False:deadline=source_end
        except (ValueError,TypeError,AttributeError):allowed=False
    values=identity+(policy['version'],)+( (policy['customer_version'],) if recipient else ())+(int(allowed),deadline if deadline is not False else None)
    conn.execute('INSERT INTO '+table+' VALUES('+','.join('?' for _ in values)+')',values)
    return {'version':policy['version'],'deadline':deadline} if allowed else None


def signature(policy):
    return hashlib.sha256(json.dumps(policy,sort_keys=True,separators=(',',':')).encode()).hexdigest() if policy is not None else ''


def job_reason(conn,job):
    policy=public(conn,job['tenant_id'])
    if job['schedule_version']!=policy['version']:return CHANGED
    if job['schedule_override']:
        config=conn.execute('SELECT * FROM notification_settings WHERE tenant_id=? AND channel=?',(job['tenant_id'],job['channel'])).fetchone()
        if config is None:return RECIPIENT_CHANGED
        entry=next((r for r in json.loads(config['settings']).get('recipient_entries',[]) if r['address'].casefold()==job['recipient'].casefold()),None)
        if entry is None or entry.get('schedule') is None:return RECIPIENT_CHANGED
        if signature(entry['schedule'])!=job['schedule_signature']:return RECIPIENT_CHANGED
        policy=entry['schedule']
    if job['schedule_deadline'] is not None and now().timestamp()>=job['schedule_deadline']:return EXPIRED
    if window(policy,now()) is False:return OUTSIDE
    return None
