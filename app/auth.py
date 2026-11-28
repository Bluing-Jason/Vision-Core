"""平台認證與租戶範圍控制。

架構書 15 的角色表：super_admin / support / customer_admin / supervisor /
operator / viewer / auditor。Phase 1 只實作「能否寫入」與「能看到哪些租戶」
兩個維度，欄位齊備，Phase 3 再加場地級授權。
"""
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request

from . import db

COOKIE = "aiep_session"

ROLE_SUPER = ("super_admin", "support")
ROLE_CAN_WRITE = ("super_admin", "customer_admin", "supervisor", "operator")
ROLE_CAN_ADMIN = ("super_admin", "customer_admin")

MAX_FAILED = 8
LOCK_MINUTES = 15


def _utcnow():
    return datetime.now(timezone.utc)


def client_ip(request: Request):
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def login(username, password, ip, ttl_hours):
    conn = db.get()
    row = conn.execute("SELECT * FROM users WHERE username=?", (username or "",)).fetchone()
    now = _utcnow()
    if row is None:
        raise HTTPException(status_code=401, detail="帳號或密碼錯誤")
    if row["status"] != "active":
        raise HTTPException(status_code=403, detail="帳號已停用")
    if row["locked_until"]:
        try:
            until = datetime.fromisoformat(row["locked_until"].replace("Z", "+00:00"))
            if until > now:
                raise HTTPException(status_code=429, detail="嘗試次數過多，請稍後再試")
        except ValueError:
            pass
    if not db.verify_password(password or "", row["password_hash"]):
        failed = (row["failed_attempts"] or 0) + 1
        locked = ((now + timedelta(minutes=LOCK_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
                  if failed >= MAX_FAILED else None)
        conn.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                     (failed, locked, row["id"]))
        conn.commit()
        raise HTTPException(status_code=401, detail="帳號或密碼錯誤")

    sid = secrets.token_urlsafe(32)
    expires = (now + timedelta(hours=ttl_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("INSERT INTO sessions (id, user_id, remote_ip, created_at, expires_at)"
                 " VALUES (?,?,?,?,?)", (sid, row["id"], ip, db.now_iso(), expires))
    conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL, last_login_at=?"
                 " WHERE id=?", (db.now_iso(), row["id"]))
    conn.commit()
    db.audit(row["tenant_id"], row["id"], "auth.login", "user", row["id"], None, ip)
    return sid, dict(row)


def logout(sid):
    if sid:
        db.get().execute("DELETE FROM sessions WHERE id=?", (sid,))
        db.get().commit()


def current_user(request: Request, required=True):
    sid = request.cookies.get(COOKIE)
    if not sid:
        if required:
            raise HTTPException(status_code=401, detail="未登入")
        return None
    row = db.get().execute(
        "SELECT u.*, s.id AS sid, s.expires_at FROM sessions s JOIN users u ON u.id=s.user_id"
        " WHERE s.id=?", (sid,)).fetchone()
    if row is None:
        if required:
            raise HTTPException(status_code=401, detail="登入已失效")
        return None
    try:
        if datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00")) < _utcnow():
            db.get().execute("DELETE FROM sessions WHERE id=?", (sid,))
            db.get().commit()
            if required:
                raise HTTPException(status_code=401, detail="登入已過期")
            return None
    except ValueError:
        pass
    if row["status"] != "active":
        raise HTTPException(status_code=403, detail="帳號已停用")
    u = dict(row)
    u["is_super"] = u["role"] in ROLE_SUPER
    return u


def require_write(user):
    if user["role"] not in ROLE_CAN_WRITE:
        raise HTTPException(status_code=403, detail="沒有操作權限")


def require_admin(user):
    if user["role"] not in ROLE_CAN_ADMIN:
        raise HTTPException(status_code=403, detail="需要管理員權限")


def tenant_filter(user, alias=""):
    """回傳 (sql_fragment, params)，所有業務查詢都必須套用。"""
    p = (alias + ".") if alias else ""
    if user["is_super"]:
        return "1=1", []
    if user["tenant_id"] is None:
        return "1=0", []
    return "%stenant_id = ?" % p, [user["tenant_id"]]


def assert_tenant(user, tenant_id):
    if not user["is_super"] and user["tenant_id"] != tenant_id:
        raise HTTPException(status_code=404, detail="找不到資料")


# 誰可以建立哪些角色。客戶管理員絕對不可以建立 super_admin / support，
# 否則等於讓客戶自己升級成可以看到所有其他客戶的資料。
ASSIGNABLE_ROLES = {
    "super_admin": ["super_admin", "support", "customer_admin", "supervisor",
                    "operator", "viewer", "auditor"],
    "customer_admin": ["supervisor", "operator", "viewer", "auditor"],
}
ROLE_LABELS = {
    "super_admin": "系統管理員（可見所有客戶）",
    "support": "技術支援（可見所有客戶）",
    "customer_admin": "客戶管理員",
    "supervisor": "主管",
    "operator": "操作員",
    "viewer": "只可檢視",
    "auditor": "稽核",
}


def assignable_roles(user):
    return ASSIGNABLE_ROLES.get(user["role"], [])


def check_role_assignable(user, role):
    if role not in assignable_roles(user):
        raise HTTPException(status_code=403, detail="沒有權限指派這個角色")


def resolve_tenant(user, requested):
    """決定新資料歸屬哪個租戶，並確認該租戶真的存在。"""
    tid = requested if requested not in (None, "", 0) else user["tenant_id"]
    if tid is None:
        row = db.get().execute(
            "SELECT id FROM tenants WHERE status='active' ORDER BY id LIMIT 1").fetchone()
        if row is None:
            raise HTTPException(status_code=400, detail="尚未建立任何客戶")
        tid = row["id"]
    tid = int(tid)
    if db.get().execute("SELECT 1 FROM tenants WHERE id=?", (tid,)).fetchone() is None:
        raise HTTPException(status_code=400, detail="客戶不存在")
    assert_tenant(user, tid)
    return tid
