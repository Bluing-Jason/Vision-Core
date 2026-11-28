"""接入層：落盤 + 佇列 + worker 池。

架構書 3.3 的處理次序在這裡實作：
  1. 驗證來源設備身份（device_key / IP 白名單）
  2. 驗證請求大小、格式及必要欄位
  3. 將原始請求記錄至接收日誌（spool 落盤即等同接收日誌，worker 再寫 DB）
  4. 將事件寫入可靠消息佇列（spool 目錄 + 記憶體佇列）
  5. 盡快回傳 HTTP 200
  6. 交由背景服務完成標準化、配對、通知

spool 用「先寫 .bin，再原子 rename 出 .json 信封」的方式落盤，因此只要
.json 存在就代表內容完整；程序中途被 kill 也可以在啟動時重播。
"""
import os
import io
import json
import time
import queue
import logging
import secrets
import threading

log = logging.getLogger("aiep.ingest")

_q = queue.Queue(maxsize=20000)
_workers = []
_stop = threading.Event()
_rate = {}
_rate_lock = threading.Lock()


# ---------------------------------------------------------------- 限流

def rate_ok(server_id, limit_per_min):
    if not limit_per_min:
        return True
    now = int(time.time() // 60)
    with _rate_lock:
        slot, count = _rate.get(server_id, (now, 0))
        if slot != now:
            slot, count = now, 0
        count += 1
        _rate[server_id] = (slot, count)
        return count <= limit_per_min


# ---------------------------------------------------------------- spool

def _new_id():
    return "%d-%s" % (int(time.time() * 1000), secrets.token_hex(6))


def spool_event(spool_dir, envelope):
    """事件消息：body 直接內嵌信封。"""
    sid = _new_id()
    env_path = os.path.join(spool_dir, sid + ".json")
    tmp = env_path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(envelope, f, ensure_ascii=False)
    os.replace(tmp, env_path)
    _enqueue(env_path)
    return env_path


def open_file_spool(spool_dir):
    """檔案通道：先開一個 .bin 串流寫入，收完再寫信封。"""
    sid = _new_id()
    bin_path = os.path.join(spool_dir, sid + ".bin")
    return sid, bin_path, open(bin_path, "wb", buffering=io.DEFAULT_BUFFER_SIZE)


def finish_file_spool(spool_dir, sid, bin_path, envelope):
    envelope["body_file"] = bin_path
    env_path = os.path.join(spool_dir, sid + ".json")
    tmp = env_path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(envelope, f, ensure_ascii=False)
    os.replace(tmp, env_path)
    _enqueue(env_path)
    return env_path


def abort_file_spool(bin_path, fh):
    try:
        fh.close()
    except OSError:
        pass
    if os.path.exists(bin_path):
        try:
            os.remove(bin_path)
        except OSError:
            pass


def _enqueue(env_path):
    try:
        _q.put_nowait(env_path)
    except queue.Full:
        # 佇列滿了不丟資料：檔案仍在 spool，啟動重播或 sweeper 會補處理
        log.error("接入佇列已滿，%s 留待重播", os.path.basename(env_path))


def queue_depth():
    return _q.qsize()


# ---------------------------------------------------------------- worker

def start_workers(processor, spool_dir, count=2):
    replay(spool_dir)
    for i in range(max(1, count)):
        t = threading.Thread(target=_loop, args=(processor,), name="ingest-worker-%d" % i,
                             daemon=True)
        t.start()
        _workers.append(t)
    sweeper = threading.Thread(target=_sweep_loop, args=(spool_dir,),
                               name="spool-sweeper", daemon=True)
    sweeper.start()
    _workers.append(sweeper)


def _loop(processor):
    while not _stop.is_set():
        try:
            env_path = _q.get(timeout=1.0)
        except queue.Empty:
            continue
        try:
            if os.path.exists(env_path):
                processor.process_envelope_file(env_path)
        except Exception:
            log.exception("worker 處理失敗: %s", env_path)
        finally:
            _q.task_done()


def replay(spool_dir):
    """啟動時把上次未處理完的 spool 重新排隊。"""
    n = 0
    for name in sorted(os.listdir(spool_dir)):
        if name.endswith(".json"):
            _enqueue(os.path.join(spool_dir, name))
            n += 1
        elif name.endswith(".part"):
            try:
                os.remove(os.path.join(spool_dir, name))   # 寫到一半的信封
            except OSError:
                pass
    if n:
        log.info("重播 %d 條未處理的 spool 消息", n)


def _sweep_loop(spool_dir):
    """撿回佇列滿時被略過、或孤兒 .bin 檔案。"""
    while not _stop.wait(60):
        try:
            now = time.time()
            for name in os.listdir(spool_dir):
                path = os.path.join(spool_dir, name)
                try:
                    age = now - os.path.getmtime(path)
                except OSError:
                    continue
                if name.endswith(".json") and age > 30:
                    _enqueue(path)
                elif name.endswith(".bin") and age > 3600:
                    # 對應信封從未寫出（上傳中斷），安全刪除
                    if not os.path.exists(path[:-4] + ".json"):
                        try:
                            os.remove(path)
                        except OSError:
                            pass
        except Exception:
            log.exception("spool sweeper 出錯")


def stop():
    _stop.set()
