"""事件標準化服務。

架構書第 13 節列出的協議差異，全部在這裡吸收：
  - 消息推送協議 types 是字串陣列  ['闯入']
  - 前端動態事件協議 types 是物件陣列 [{'display':'show','text':'闯入'}]
  - objects 內用 types（消息推送）或 analysors（前端動態事件）
  - sid / vid 樣本中同時出現字串和數字
  - bbox 為抓拍圖片的比例，不是像素
下游一律拿到 list[str] 的 types 和 str 的 sid/vid。
"""
import re

_CTRL = re.compile(r"[\x00-\x1f\x7f]")

VALID_EVENTS = ("keepalive", "start", "snap", "video", "end")


def as_id(v):
    """sid / vid 統一轉字串；0 是合法 ID，不能當 falsy 處理。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return s or None


def as_ms(v):
    try:
        n = int(v)
    except (ValueError, TypeError):
        return None
    # 10 位數是秒，13 位數是毫秒；容忍兩種
    if 0 < n < 100000000000:
        n *= 1000
    return n if 0 < n < 100000000000000 else None


def as_float(v):
    try:
        f = float(v)
    except (ValueError, TypeError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def norm_types(raw):
    """['闯入'] 或 [{'display':'show','text':'闯入'}] 或 '闯入' → ['闯入']"""
    if raw is None:
        return []
    if isinstance(raw, (str, bytes)):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for item in raw:
        text = None
        if isinstance(item, dict):
            # display 為 'hide' 時原廠前端不顯示，但我們仍然保留記錄
            text = item.get("text") or item.get("name") or item.get("type")
        elif isinstance(item, bytes):
            text = item.decode("utf-8", "replace")
        elif item is not None:
            text = str(item)
        if text:
            text = _CTRL.sub("", text).strip()[:120]
            if text and text not in out:
                out.append(text)
    return out


def norm_bbox(raw):
    if not isinstance(raw, dict):
        return (None, None, None, None)
    return (as_float(raw.get("x")), as_float(raw.get("y")),
            as_float(raw.get("w")), as_float(raw.get("h")))


def norm_objects(raw):
    """回傳標準化後的目標清單。heatmap 的 base64 原樣帶出，由 media 層另行落檔。"""
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for idx, o in enumerate(raw):
        if not isinstance(o, dict):
            continue
        x, y, w, h = norm_bbox(o.get("bbox"))
        heat = o.get("heatmap") if isinstance(o.get("heatmap"), dict) else {}
        meta = o.get("meta") if isinstance(o.get("meta"), dict) else {}
        out.append({
            "object_index": idx,
            "object_id": as_id(o.get("id")),
            # 前端動態事件協議用 type: 'pose'；消息推送協議沒有這個欄位
            "object_type": (str(o.get("type")).strip()[:60] if o.get("type") else None),
            "confidence_score": as_float(o.get("score")),
            "bbox_x": x, "bbox_y": y, "bbox_width": w, "bbox_height": h,
            # 消息推送用 types，前端動態事件用 analysors
            "triggered_types": norm_types(o.get("types") or o.get("analysors")),
            "heatmap_density": heat.get("density") if isinstance(heat.get("density"), str) else None,
            "heatmap_feature": heat.get("feature") if isinstance(heat.get("feature"), str) else None,
            "metadata": meta or None,
        })
    return out


def norm_desc(payload):
    """抽取第二代大模型的自然語言描述。

    實機格式：{"data": {"desc": "尾隨警告: 畫面中有一名男子正在攀爬金屬欄杆…"}}
    協議文檔未提及此欄位，但它是第二代相對第一代最核心的分別，必須接收。
    描述通常帶有規則名前綴及尾隨換行，兩者都會清走。
    """
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    for key in ("desc", "description", "text", "summary"):
        v = data.get(key)
        if isinstance(v, str) and v.strip():
            return _CTRL.sub(" ", v).strip()[:2000]
    return None


def strip_prefix(desc, types):
    """描述前綴通常重複了規則名（「尾隨警告: 畫面中…」），顯示時去掉較清爽。"""
    if not desc:
        return desc
    for t in types or []:
        for sep in ("：", ":"):
            head = t + sep
            if desc.startswith(head):
                return desc[len(head):].strip()
    return desc


def norm_source_path(p):
    """原廠檔案路徑只作事件配對用，絕不可用來組成本地檔名。

    這裡只做「配對鍵」的正規化：去控制字符、統一斜線、去掉 ..、加前導斜線。
    """
    if not isinstance(p, str):
        return None
    p = _CTRL.sub("", p).strip().replace("\\", "/")
    if not p:
        return None
    parts = [seg for seg in p.split("/") if seg not in ("", ".", "..")]
    if not parts:
        return None
    return "/" + "/".join(parts)


def norm_message(payload):
    """把任何一條推送消息標準化。回傳 (ok, result_or_error)。"""
    if not isinstance(payload, dict):
        return False, "payload 不是 JSON 物件"

    ev = payload.get("event")
    ev = str(ev).strip().lower() if ev is not None else None
    if ev not in VALID_EVENTS:
        return False, "未知 event 類型: %r" % (payload.get("event"),)

    sid = as_id(payload.get("sid"))
    time_ms = as_ms(payload.get("time"))

    if ev == "keepalive":
        return True, {"event": ev, "sid": sid, "time_ms": time_ms}

    uuid = payload.get("uuid")
    uuid = _CTRL.sub("", str(uuid)).strip()[:200] if uuid is not None else None
    if not uuid:
        return False, "%s 消息缺少 uuid" % ev

    return True, {
        "event": ev,
        "sid": sid,
        "uuid": uuid,
        "vid": as_id(payload.get("vid")),
        "vname": (_CTRL.sub("", str(payload.get("vname"))).strip()[:200]
                  if payload.get("vname") is not None else None),
        "vtags": norm_types(payload.get("vtags")),
        "time_ms": time_ms,
        "types": norm_types(payload.get("types")),
        "objects": norm_objects(payload.get("objects")),
        "snap_path": norm_source_path(payload.get("snap")),
        "video_path": norm_source_path(payload.get("video")),
        "description": norm_desc(payload),
    }
