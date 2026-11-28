"""即時畫面。

依《前端實時視頻接口協議 20210322》與《對接登入協議 20201225》。

安全設計上有三道關卡，因為即時畫面是整個平台唯一會把原廠系統暴露給瀏覽器
的功能：

  1. 逐部主機啟用（ai_servers.live_enabled），預設關閉
  2. 逐個用戶授權（users.can_view_live），預設無權限
  3. 原廠帳密只存在後端，由後端代取 token，永不經 API 回傳給瀏覽器

第 3 點特別重要：協議的登入方式是 `/login?token=xxx`，若讓前端自行登入，
等於把原廠系統的帳密交給每一個操作員。改為後端代取之後，瀏覽器只會拿到
一個短效 token，關掉分頁即失效。
"""
import json
import logging
import urllib.error
import urllib.request

from . import db

log = logging.getLogger("aiep.live")

SIGNIN_PATH = "/api/users/signin"
TIMEOUT = 10


class LiveError(Exception):
    pass


def _post_json(url, payload, timeout=TIMEOUT):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(65536).decode("utf-8", "replace"))


def fetch_token(server):
    """向原廠取 accessToken。帳密只在這裡用到，不會離開後端。"""
    base = (server["live_base_url"] or "").rstrip("/")
    if not base:
        raise LiveError("未設定即時畫面位址")
    user = (server["live_username"] or "").strip()
    pwd = server["live_password"] or ""
    if not user:
        raise LiveError("未設定原廠帳號")
    try:
        res = _post_json(base + SIGNIN_PATH, {"name": user, "pass": pwd})
    except urllib.error.HTTPError as exc:
        raise LiveError("原廠登入被拒（HTTP %s）" % exc.code)
    except Exception as exc:
        raise LiveError("連線不到原廠系統：%s" % str(exc)[:120])

    token = (res.get("accessToken") or res.get("token")
             or (res.get("data") or {}).get("accessToken"))
    if not token:
        raise LiveError("原廠未回傳 accessToken")
    return str(token)


def build_session(server, cameras, opts=None):
    """組出前端要用的 iframe 網址與 postMessage payload。

    iframe 參數依協議 1.1.2：showToolbar=1 為手動載入並顯示控制列。
    sip 一定要填代理後的位址 —— 播放器會直接連 sip 取得串流，填內網 IP 的話
    公網瀏覽器只會見到黑畫面。
    """
    opts = opts or {}
    base = (server["live_base_url"] or "").rstrip("/")
    token = fetch_token(server)
    sip = (server["live_sip"] or "").strip()
    if not sip:
        # 未另行指定時，由 live_base_url 推導（去掉 scheme）
        sip = base.split("://", 1)[-1]

    params = ["showToolbar=1"]
    if opts.get("auto"):
        params = ["autoUpdateVideos=1", "autoSwitch=1",
                  "autoSwitchToNewEvent=1", "autoScale=1"]
    frame_url = "%s/m4?%s" % (base, "&".join(params))

    sid = (server["source_sid"] or "").strip()
    videos = []
    for i, c in enumerate(cameras):
        videos.append({
            "id": str(c["source_vid"]),
            "name": c.get("display_name") or c.get("source_name") or str(c["source_vid"]),
            "mid": i if i < 4 else -1,          # -1 = 由原廠自行安排視窗
            "sid": sid,
            "sip": sip,
        })
    return {
        "login_url": "%s/login?token=%s" % (base, token),
        "frame_url": frame_url,
        # 依協議 2.2：預覽用 updateVideos；2.1：預警用 enableVideos
        "update_message": {"event": "updateVideos", "data": {"videos": videos}},
        "enable_message": {"event": "enableVideos",
                           "data": {"videos": [{"id": v["id"], "sid": v["sid"]}
                                               for v in videos]}},
    }


def can_view(user, server):
    """三道關卡都要通過。"""
    if not server["live_enabled"]:
        return False, "這部主機未啟用即時畫面"
    if not user.get("can_view_live") and user["role"] not in ("super_admin", "support"):
        return False, "你的帳號未獲授權查看即時畫面"
    if not (server["live_base_url"] or "").strip():
        return False, "未設定即時畫面位址"
    return True, None
