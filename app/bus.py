"""即時事件匯流排。

架構書 6.2：前端透過 Bluing 後端接收事件，不讓每個瀏覽器直連每部 AI Server。
Phase 1 用 SSE（比 WebSocket 少一層 nginx 設定），頻道名稱與架構書 10.3 一致。
"""
import json
import asyncio

_subscribers = []
_lock = asyncio.Lock()
MAX_QUEUE = 200


class Subscriber:
    def __init__(self, tenant_id, is_super):
        self.tenant_id = tenant_id
        self.is_super = is_super
        self.queue = asyncio.Queue(maxsize=MAX_QUEUE)
        self.dropped = 0


async def subscribe(tenant_id, is_super):
    sub = Subscriber(tenant_id, is_super)
    async with _lock:
        _subscribers.append(sub)
    return sub


async def unsubscribe(sub):
    async with _lock:
        if sub in _subscribers:
            _subscribers.remove(sub)


def publish(event_type, tenant_id, data):
    """由任何 thread 呼叫都安全：只做 put_nowait，滿了就丟最舊的。"""
    payload = json.dumps({"type": event_type, "data": data}, ensure_ascii=False)
    for sub in list(_subscribers):
        if not sub.is_super and sub.tenant_id != tenant_id:
            continue
        try:
            sub.queue.put_nowait(payload)
        except asyncio.QueueFull:
            sub.dropped += 1
            try:
                sub.queue.get_nowait()
                sub.queue.put_nowait(payload)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass


def subscriber_count():
    return len(_subscribers)
