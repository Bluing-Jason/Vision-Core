"""資料庫層。

Phase 1 使用 SQLite (WAL)，但 DDL 刻意寫成 PostgreSQL 相容形式：
  - 只用 TEXT / INTEGER / REAL
  - 時間一律 ISO-8601 UTC 字串
  - 不使用 SQLite 專屬語法（除 INTEGER PRIMARY KEY 自增，遷移時改 SERIAL）
所有業務表均帶 tenant_id，查詢時必須套用租戶限制。
"""
import os
import json
import sqlite3
import contextlib
import hashlib
import secrets
import threading
from datetime import datetime, timezone

_local = threading.local()
_db_path = None

# 全程序共用的寫入鎖。ingest worker、上行同步、對帳工作都會寫入同一個 SQLite，
# 而 SQLite 同一時間只容許一個 writer。在程序內排隊，勝過各自撞上 SQLITE_BUSY。
write_lock = threading.RLock()


@contextlib.contextmanager
def writing():
    """所有寫入都應該在這個 context 內進行。"""
    with write_lock:
        yield get()


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def ms_to_iso(ms):
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.%f"
        )[:-3] + "Z"
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def init(db_path):
    global _db_path
    _db_path = db_path
    conn = get()
    conn.executescript(SCHEMA)
    conn.commit()
    migrate(conn)
    _seed(conn)


# 已部署的資料庫不會因為 SCHEMA 更新而自動新增欄位，需要逐項補上。
# 每項 = (表, 欄位, DDL)；重複執行安全。
MIGRATIONS = [
    # 第二代大模型的自然語言描述（協議文檔未載，實機接入時發現）
    ("events", "description", "TEXT"),
    ("events", "sync_state", "TEXT NOT NULL DEFAULT 'local'"),
    ("events", "sync_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("events", "synced_at", "TEXT"),
    ("events", "origin_site_key", "TEXT"),
    ("events", "origin_event_id", "INTEGER"),
    ("event_media", "sync_state", "TEXT NOT NULL DEFAULT 'local'"),
    ("event_media", "sync_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("event_media", "synced_at", "TEXT"),
    ("ai_servers", "edge_site_id", "INTEGER"),
    # 相容金鑰：純十六進位、無特殊字元，供 /api/push.php?key= 這類舊式網址使用。
    # 部分設備的 HTTP 客戶端對長路徑或 - _ 等字元處理有問題，這是繞開的手段。
    ("ai_servers", "compat_key", "TEXT"),
    # ── 即時畫面 ──
    # 預設關閉。要用必須逐部主機啟用，並逐個用戶授權。
    ("ai_servers", "live_enabled", "INTEGER NOT NULL DEFAULT 0"),
    # 瀏覽器實際連去的位址（經反向代理後的 HTTPS 網域），與內網位址分開。
    # 協議的 sip 欄位會填這個值，否則公網瀏覽器連不到內網 IP。
    ("ai_servers", "live_base_url", "TEXT"),
    ("ai_servers", "live_sip", "TEXT"),
    # 原廠帳密：只用於後端代取 token，永不經 API 回傳給瀏覽器。
    ("ai_servers", "live_username", "TEXT"),
    ("ai_servers", "live_password", "TEXT"),
    # 逐個用戶授權，預設無權限
    ("users", "can_view_live", "INTEGER NOT NULL DEFAULT 0"),
    # Delegated access to the customer's shared image/video face settings.
    ("users", "face_privacy_access", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "minimax_access", "INTEGER NOT NULL DEFAULT 0"),
]


def migrate(conn):
    _migrate_columns(conn)
    # 補發相容金鑰給尚未有的設備
    rows = conn.execute("SELECT id FROM ai_servers WHERE compat_key IS NULL"
                        " OR compat_key = ''").fetchall()
    for r in rows:
        conn.execute("UPDATE ai_servers SET compat_key=? WHERE id=?",
                     (secrets.token_hex(14), r["id"]))
    if rows:
        conn.commit()


def _migrate_columns(conn):
    for table, col, ddl in MIGRATIONS:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()]
        if not cols:
            continue
        if col not in cols:
            conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, ddl))
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_sync"
                 " ON events (sync_state, event_time_ms)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_media_sync"
                 " ON event_media (sync_state, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_origin"
                 " ON events (origin_site_key, origin_event_id)")
    conn.commit()


def get():
    """每個 thread 一個連線。"""
    if getattr(_local, "conn", None) is None:
        conn = sqlite3.connect(_db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        _local.conn = conn
    return _local.conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  media_retention_days INTEGER NOT NULL DEFAULT 90,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sites (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  address TEXT,
  timezone TEXT NOT NULL DEFAULT 'Asia/Hong_Kong',
  created_at TEXT NOT NULL,
  UNIQUE (tenant_id, code)
);

CREATE TABLE IF NOT EXISTS ai_servers (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  site_id INTEGER,
  name TEXT NOT NULL,
  vendor TEXT NOT NULL DEFAULT 'vlm',
  model TEXT,
  source_sid TEXT,
  device_key TEXT NOT NULL UNIQUE,
  device_key_rotated_at TEXT,
  ip_allowlist TEXT,
  admin_base_url TEXT,
  media_base_url TEXT,
  status TEXT NOT NULL DEFAULT 'unknown',
  last_keepalive_at TEXT,
  last_event_at TEXT,
  last_file_at TEXT,
  note TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cameras (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  site_id INTEGER,
  ai_server_id INTEGER NOT NULL,
  source_vid TEXT NOT NULL,
  source_name TEXT,
  display_name TEXT,
  tags TEXT,
  auto_created INTEGER NOT NULL DEFAULT 1,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_event_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (ai_server_id, source_vid)
);

CREATE TABLE IF NOT EXISTS event_types (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  label_zh TEXT,
  label_en TEXT,
  severity TEXT NOT NULL DEFAULT 'normal',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  site_id INTEGER,
  ai_server_id INTEGER NOT NULL,
  camera_id INTEGER,
  source_uuid TEXT NOT NULL,
  source_sid TEXT,
  source_vid TEXT,
  camera_name TEXT,
  camera_tags TEXT,
  event_types TEXT,
  event_time TEXT,
  event_time_ms INTEGER,
  start_time TEXT,
  end_time TEXT,
  status TEXT NOT NULL DEFAULT 'triggered',
  review_status TEXT NOT NULL DEFAULT 'pending',
  severity TEXT NOT NULL DEFAULT 'normal',
  snapshot_status TEXT NOT NULL DEFAULT 'none',
  video_status TEXT NOT NULL DEFAULT 'none',
  snapshot_source_path TEXT,
  video_source_path TEXT,
  object_count INTEGER NOT NULL DEFAULT 0,
  max_score REAL,
  description TEXT,
  msg_flags TEXT,
  acknowledged_by INTEGER,
  acknowledged_at TEXT,
  resolved_by INTEGER,
  resolved_at TEXT,
  resolution TEXT,
  raw_payload TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (tenant_id, ai_server_id, source_uuid)
);
CREATE INDEX IF NOT EXISTS idx_events_tenant_time ON events (tenant_id, event_time_ms);
CREATE INDEX IF NOT EXISTS idx_events_camera_time ON events (camera_id, event_time_ms);
CREATE INDEX IF NOT EXISTS idx_events_status ON events (tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_events_review ON events (tenant_id, review_status);
CREATE INDEX IF NOT EXISTS idx_events_server ON events (ai_server_id, event_time_ms);

CREATE TABLE IF NOT EXISTS event_objects (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  event_id INTEGER NOT NULL,
  source_msg TEXT,
  object_index INTEGER,
  object_id TEXT,
  object_type TEXT,
  confidence_score REAL,
  bbox_x REAL,
  bbox_y REAL,
  bbox_width REAL,
  bbox_height REAL,
  triggered_types TEXT,
  heatmap_density_media_id INTEGER,
  heatmap_feature_media_id INTEGER,
  metadata TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_objects_event ON event_objects (event_id);

CREATE TABLE IF NOT EXISTS event_media (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  event_id INTEGER,
  ai_server_id INTEGER NOT NULL,
  media_type TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  original_path TEXT,
  original_path_norm TEXT,
  mime_type TEXT,
  file_size INTEGER,
  checksum TEXT,
  upload_status TEXT NOT NULL DEFAULT 'stored',
  reject_reason TEXT,
  received_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_match ON event_media (ai_server_id, original_path_norm);
CREATE INDEX IF NOT EXISTS idx_media_event ON event_media (event_id);
CREATE INDEX IF NOT EXISTS idx_media_status ON event_media (upload_status);

CREATE TABLE IF NOT EXISTS event_actions (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  event_id INTEGER NOT NULL,
  user_id INTEGER,
  action TEXT NOT NULL,
  comment TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_actions_event ON event_actions (event_id);

CREATE TABLE IF NOT EXISTS device_heartbeats (
  id INTEGER PRIMARY KEY,
  ai_server_id INTEGER NOT NULL,
  tenant_id INTEGER,
  source_sid TEXT,
  msg_time_ms INTEGER,
  remote_ip TEXT,
  received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hb_server ON device_heartbeats (ai_server_id, id);

CREATE TABLE IF NOT EXISTS device_status_log (
  id INTEGER PRIMARY KEY,
  ai_server_id INTEGER NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  changed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dsl_server ON device_status_log (ai_server_id, id);

CREATE TABLE IF NOT EXISTS ingest_raw_log (
  id INTEGER PRIMARY KEY,
  ai_server_id INTEGER,
  device_key_prefix TEXT,
  channel TEXT NOT NULL,
  remote_ip TEXT,
  method TEXT,
  request_path TEXT,
  headers TEXT,
  content_type TEXT,
  content_length INTEGER,
  body_text TEXT,
  body_file TEXT,
  parse_ok INTEGER,
  parse_error TEXT,
  http_status INTEGER,
  received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_raw_time ON ingest_raw_log (id);
CREATE INDEX IF NOT EXISTS idx_raw_server ON ingest_raw_log (ai_server_id, id);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT,
  role TEXT NOT NULL DEFAULT 'operator',
  status TEXT NOT NULL DEFAULT 'active',
  must_change_password INTEGER NOT NULL DEFAULT 0,
  failed_attempts INTEGER NOT NULL DEFAULT 0,
  locked_until TEXT,
  last_login_at TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  remote_ip TEXT,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER,
  user_id INTEGER,
  action TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  detail TEXT,
  remote_ip TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs (id);

-- 雲端用：登記各現場本地機（edge），site_key 是它們上傳時的憑證
CREATE TABLE IF NOT EXISTS edge_sites (
  id INTEGER PRIMARY KEY,
  tenant_id INTEGER NOT NULL,
  site_id INTEGER,
  name TEXT NOT NULL,
  site_key TEXT NOT NULL UNIQUE,
  note TEXT,
  status TEXT NOT NULL DEFAULT 'unknown',
  last_sync_at TEXT,
  last_remote_ip TEXT,
  events_received INTEGER NOT NULL DEFAULT 0,
  media_received INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

-- 現場機用：記錄上行同步的嘗試，方便診斷何時中斷、補傳了多少
CREATE TABLE IF NOT EXISTS sync_log (
  id INTEGER PRIMARY KEY,
  direction TEXT NOT NULL,
  ok INTEGER NOT NULL,
  events_sent INTEGER NOT NULL DEFAULT 0,
  media_sent INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER,
  detail TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_synclog_time ON sync_log (id);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
"""


# ---------------------------------------------------------------- 密碼 / 種子

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200000)
    return "pbkdf2_sha256$200000$%s$%s" % (salt, dk.hex())


def verify_password(password, stored):
    try:
        algo, iters, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iters))
        return secrets.compare_digest(dk.hex(), digest)
    except (ValueError, AttributeError):
        return False


def _seed(conn):
    ts = now_iso()
    cur = conn.execute("SELECT COUNT(*) c FROM tenants")
    if cur.fetchone()["c"] == 0:
        conn.execute(
            "INSERT INTO tenants (code, name, status, media_retention_days, created_at)"
            " VALUES (?,?,?,?,?)",
            ("bluing", "Bluing Security Consultants", "active", 365, ts),
        )
        conn.execute(
            "INSERT INTO sites (tenant_id, code, name, timezone, created_at) VALUES (?,?,?,?,?)",
            (1, "default", "預設場地", "Asia/Hong_Kong", ts),
        )
    cur = conn.execute("SELECT COUNT(*) c FROM users")
    if cur.fetchone()["c"] == 0:
        conn.execute(
            "INSERT INTO users (tenant_id, username, password_hash, display_name, role,"
            " status, must_change_password, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (None, "admin", hash_password("admin123"), "系統管理員", "super_admin",
             "active", 1, ts),
        )
    conn.commit()


# ---------------------------------------------------------------- 小工具

def jdump(v):
    return None if v is None else json.dumps(v, ensure_ascii=False)


def jload(v, default=None):
    if not v:
        return default
    try:
        return json.loads(v)
    except (ValueError, TypeError):
        return default


def row_to_dict(row):
    return dict(row) if row is not None else None


def set_meta(key, value):
    conn = get()
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?,?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()


def get_meta(key, default=None):
    row = get().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def audit(tenant_id, user_id, action, target_type=None, target_id=None,
          detail=None, remote_ip=None):
    conn = get()
    conn.execute(
        "INSERT INTO audit_logs (tenant_id, user_id, action, target_type, target_id,"
        " detail, remote_ip, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (tenant_id, user_id, action, target_type,
         str(target_id) if target_id is not None else None,
         detail if isinstance(detail, str) else jdump(detail), remote_ip, now_iso()),
    )
    conn.commit()
