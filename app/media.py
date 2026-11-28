"""媒體儲存層。

架構書 8.4：原廠 path 只作事件配對參考，本地檔名一律自行產生。
所有存取都經 storage_key 抽象，日後換 MinIO / S3 只需改這個檔。
"""
import os
import hmac
import time
import shutil
import hashlib
import base64
from datetime import datetime, timezone

MAGIC = (
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
)
EXT_BY_MIME = {"image/jpeg": ".jpg", "image/png": ".png", "video/mp4": ".mp4"}


def sniff_mime(head):
    """以 magic bytes 判斷實際格式，不信任副檔名或 Content-Type。"""
    if not head:
        return None
    for magic, mime, _ in MAGIC:
        if head.startswith(magic):
            return mime
    # MP4 / MOV: 位元組 4..8 為 'ftyp'
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand[:3] in (b"iso", b"mp4", b"avc", b"M4V") or brand in (b"isom", b"mp42", b"qt  "):
            return "video/mp4"
        return "video/mp4"
    return None


def media_type_for(mime):
    if mime == "video/mp4":
        return "video"
    if mime in ("image/jpeg", "image/png"):
        return "snapshot"
    return None


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def build_storage_key(tenant_id, ai_server_id, media_type, checksum, mime, when_ms=None):
    """本地儲存鍵完全由平台產生，不含任何原廠路徑內容。"""
    ts = datetime.fromtimestamp((when_ms or int(time.time() * 1000)) / 1000.0,
                                tz=timezone.utc)
    ext = EXT_BY_MIME.get(mime, ".bin")
    return "t%d/s%d/%s/%s/%s%s" % (
        int(tenant_id), int(ai_server_id), ts.strftime("%Y/%m"), ts.strftime("%d"),
        "%s-%s" % (media_type, checksum[:24]), ext,
    )


def abs_path(media_dir, storage_key):
    root = os.path.realpath(os.path.abspath(media_dir))
    full = os.path.realpath(os.path.join(root, storage_key))
    try:
        inside = os.path.commonpath([os.path.normcase(root), os.path.normcase(full)]) == os.path.normcase(root)
    except ValueError:
        inside = False
    if not inside:
        raise ValueError("storage_key 越界: %r" % storage_key)
    return full


def commit_file(media_dir, tmp_path, tenant_id, ai_server_id, allowed_mime, max_bytes):
    """驗證並把暫存檔搬入媒體庫。回傳 dict，或 (None, reason)。"""
    size = os.path.getsize(tmp_path)
    if size == 0:
        return None, "檔案為空"
    if size > max_bytes:
        return None, "檔案超過上限 (%d bytes)" % size
    with open(tmp_path, "rb") as f:
        head = f.read(64)
    mime = sniff_mime(head)
    if mime is None:
        return None, "無法辨識檔案格式"
    if mime not in allowed_mime:
        return None, "不接受的格式: %s" % mime
    mtype = media_type_for(mime)
    checksum = sha256_file(tmp_path)
    key = build_storage_key(tenant_id, ai_server_id, mtype, checksum, mime)
    dest = abs_path(media_dir, key)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest):
        os.remove(tmp_path)          # 內容相同，去重
    else:
        shutil.move(tmp_path, dest)
        os.chmod(dest, 0o640)        # 儲存的檔案永不可執行
    return {"storage_key": key, "mime_type": mime, "media_type": mtype,
            "file_size": size, "checksum": checksum}, None


def store_base64(media_dir, b64, tenant_id, ai_server_id, media_type, max_bytes):
    """熱力圖以 base64 內嵌在 start 消息，落檔後與其他媒體一樣管理。"""
    try:
        raw = base64.b64decode(b64, validate=False)
    except (ValueError, TypeError):
        return None, "base64 解碼失敗"
    if not raw or len(raw) > max_bytes:
        return None, "熱力圖大小不合法"
    mime = sniff_mime(raw[:64]) or "image/png"
    if mime not in ("image/jpeg", "image/png"):
        return None, "熱力圖格式不合法"
    checksum = hashlib.sha256(raw).hexdigest()
    key = build_storage_key(tenant_id, ai_server_id, media_type, checksum, mime)
    dest = abs_path(media_dir, key)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if not os.path.exists(dest):
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, dest)
        os.chmod(dest, 0o640)
    return {"storage_key": key, "mime_type": mime, "media_type": media_type,
            "file_size": len(raw), "checksum": checksum}, None


# ---------------------------------------------------------------- 簽名連結

def sign_media(secret, media_id, tenant_id, ttl):
    exp = int(time.time()) + int(ttl)
    msg = "%d.%d.%d" % (int(media_id), int(tenant_id), exp)
    sig = hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return exp, sig


def verify_media_sig(secret, media_id, tenant_id, exp, sig):
    try:
        exp = int(exp)
    except (ValueError, TypeError):
        return False
    if exp < int(time.time()):
        return False
    msg = "%d.%d.%d" % (int(media_id), int(tenant_id), exp)
    good = hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(good, str(sig or ""))
