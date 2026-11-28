#!/usr/bin/env python3
"""原廠 AI Server 模擬器。

用途：在真實設備接上之前，先用文檔中的樣本驗證接收端。也可以在現場當作
「如果原廠這樣送，我們接不接得住」的對照組。

覆蓋架構書第 13 節列出的所有實機測試情境：
  - keepalive
  - 正常次序 start → snap → 檔案 → video → 檔案 → end
  - 亂序：檔案先到、消息後到
  - 亂序：end 先於 video 到達
  - 重複推送同一條消息
  - types 兩種格式（字串陣列 / {display,text} 物件陣列）
  - objects 用 types 或 analysors
  - sid / vid 字串與數字混用
  - 只有 snap 沒有 start
  - 不合法檔案格式（應被拒收）

用法：
  python3 tools/simulate_vlm.py --base https://aiep.bluing.tech --key <deviceKey>
  python3 tools/simulate_vlm.py --base http://127.0.0.1:8700 --key <deviceKey> --case all
"""
import io
import sys
import json
import time
import uuid as uuidlib
import struct
import argparse
import urllib.error
import urllib.request

JPEG = (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        + b"\x00" * 400 + b"\xff\xd9")
MP4 = (b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
       + b"\x00" * 900)
GARBAGE = b"MZ\x90\x00" + b"\x00" * 200          # PE 檔頭，必須被拒收


def post(url, data, headers=None, timeout=15):
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(400).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(400).decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


class Sim:
    def __init__(self, base, key, verbose=True):
        self.ev_url = "%s/api/v1/ingest/events/%s" % (base.rstrip("/"), key)
        self.f_url = "%s/api/v1/ingest/files/%s" % (base.rstrip("/"), key)
        self.test_url = "%s/api/v1/ingest/test/%s" % (base.rstrip("/"), key)
        self.v = verbose
        self.fails = 0

    def say(self, ok, what, detail=""):
        mark = "  ok " if ok else " FAIL"
        if not ok:
            self.fails += 1
        if self.v:
            print("%s  %-46s %s" % (mark, what, detail))

    def msg(self, payload, label):
        st, body = post(self.ev_url, json.dumps(payload).encode("utf-8"),
                        {"Content-Type": "application/json"})
        self.say(st == 200, label, "HTTP %s" % st)

    def file(self, path, blob, label, expect=200):
        st, body = post(self.f_url, blob,
                        {"Content-Type": "application/octet-stream", "path": path})
        self.say(st == expect, label, "HTTP %s" % st)

    # ------------------------------------------------------------ 情境

    def case_connectivity(self):
        print("\n[1] 連通性與金鑰")
        try:
            with urllib.request.urlopen(self.test_url, timeout=10) as r:
                d = json.loads(r.read())
            self.say(True, "測試接口", "AI Server = %s" % d.get("ai_server"))
        except Exception as e:
            self.say(False, "測試接口", str(e))

    def case_keepalive(self):
        print("\n[2] Keepalive（協議：30 秒一次，失敗即停推）")
        self.msg({"event": "keepalive", "sid": "4", "time": int(time.time() * 1000)},
                 "keepalive 字串 sid")
        self.msg({"event": "keepalive", "sid": 4, "time": int(time.time() * 1000)},
                 "keepalive 數字 sid")

    def case_normal(self):
        print("\n[3] 正常次序 start → snap → 檔案 → video → 檔案 → end")
        u = "1." + str(uuidlib.uuid4())
        t = int(time.time() * 1000)
        snap_p = "/4/67/%s/event.jpg" % time.strftime("%Y/%m/%d/%H/%M.%S.000")
        vid_p = snap_p.replace("event.jpg", "event.mp4")
        base = {"uuid": u, "sid": "4", "vid": "67", "vname": "192.168.110.73",
                "vtags": ["自定義標籤"], "time": t, "types": ["闯入"]}
        objs = [{"score": 0.913574, "types": ["闯入"],
                 "bbox": {"x": 0.714063, "y": 0.386111, "w": 0.128125, "h": 0.541667}},
                {"score": 0.639648, "types": ["闯入"],
                 "bbox": {"x": 0.803125, "y": 0.133333, "w": 0.035937, "h": 0.163889}}]
        self.msg(dict(base, event="start", objects=objs[:1]), "start")
        self.msg(dict(base, event="snap", objects=objs, snap=snap_p), "snap")
        self.file(snap_p, JPEG, "圖片檔案")
        self.msg(dict(base, event="video", objects=objs, video=vid_p), "video")
        self.file(vid_p, MP4, "影片檔案")
        self.msg(dict(base, event="end"), "end")
        return u

    def case_out_of_order(self):
        print("\n[4] 亂序：檔案先到、end 早於 video")
        u = "1." + str(uuidlib.uuid4())
        t = int(time.time() * 1000)
        snap_p = "/6/12/%s/oo.jpg" % time.strftime("%Y/%m/%d/%H/%M.%S.111")
        vid_p = snap_p.replace("oo.jpg", "oo.mp4")
        base = {"uuid": u, "sid": 6, "vid": 12, "vname": "亂序測試機",
                "time": t, "types": ["吸煙"]}
        self.file(snap_p, JPEG, "圖片檔案（早於 snap 消息）")
        self.msg(dict(base, event="start",
                      objects=[{"score": 0.71, "analysors": ["吸煙"],
                                "type": "pose",
                                "bbox": {"x": .2, "y": .2, "w": .2, "h": .3}}]),
                 "start（objects 用 analysors）")
        self.msg(dict(base, event="snap", snap=snap_p), "snap（檔案已在等）")
        self.msg(dict(base, event="end"), "end（先於 video）")
        time.sleep(0.3)
        self.msg(dict(base, event="video", video=vid_p), "video（遲於 end）")
        self.file(vid_p, MP4, "影片檔案")
        return u

    def case_variants(self):
        print("\n[5] 格式變體與重複推送")
        u = "1." + str(uuidlib.uuid4())
        t = int(time.time() * 1000)
        base = {"uuid": u, "sid": "4", "vid": 38, "vname": "192.168.110.44", "time": t}
        # 前端動態事件協議的 types 格式
        self.msg(dict(base, event="start",
                      types=[{"display": "show", "text": "闯入"}],
                      objects=[{"id": "", "type": "pose", "score": 0.9, "meta": {},
                                "bbox": {"x": 0.1, "y": 0.2, "w": 0.2, "h": 0.1},
                                "analysors": ["闯入"]}]),
                 "start（types 為物件陣列）")
        self.msg(dict(base, event="start", types=["闯入"]), "重複 start（不應建立第二宗）")
        self.msg(dict(base, event="end", types=["闯入"]), "end")
        return u

    def case_snap_only(self):
        print("\n[6] 只有 snap，沒有 start")
        u = "1." + str(uuidlib.uuid4())
        p = "/4/99/%s/lonely.jpg" % time.strftime("%Y/%m/%d/%H/%M.%S.222")
        self.msg({"event": "snap", "uuid": u, "sid": "4", "vid": "99",
                  "vname": "孤兒事件機", "time": int(time.time() * 1000),
                  "types": ["跌倒"], "snap": p}, "snap（無 start）")
        self.file(p, JPEG, "圖片檔案")
        return u

    def case_gen2(self):
        """第二代大模型格式（照抄現場實機，協議文檔未載）。

        三個與文檔不符之處：
          - 多了 data.desc 自然語言描述，是第二代最核心的輸出
          - objects 為空陣列，沒有 bbox 與信心分數
          - 文件端點實際收到的是 JSON 消息，而非二進位檔案
        """
        print("\n[9] 第二代大模型格式（實機實況）")
        u = "7." + str(uuidlib.uuid4())
        t = int(time.time() * 1000)
        desc = ("尾隨警告: 畫面中有一名男子正在攀爬金屬欄杆，"
                "身體已部分跨越欄杆頂部，符合攀爬、翻越或跨越欄杆的觸發條件。\n")
        base = {"uuid": u, "sid": "213", "vid": "1", "vname": "192.168.2.79",
                "vtags": [], "time": t, "types": ["尾隨警告"], "objects": []}
        p = "/213/1/%s/event" % time.strftime("%Y/%m/%d/%H/%M.%S.843")
        self.msg(dict(base, event="start", data={"desc": desc}), "start（帶 data.desc）")
        self.msg(dict(base, event="snap", data={"desc": desc}, snap=p + ".jpg"), "snap")
        self.msg(dict(base, event="video", data={"desc": desc}, video=p + ".mp4"), "video")
        self.msg(dict(base, event="end"), "end（無 data，描述不可被清空）")
        # 實機會把消息誤送到文件端點，平台須安全拒收而不可當機
        st, _ = post(self.f_url, json.dumps({"event": "keepalive", "sid": "213",
                                             "time": t}).encode("utf-8"),
                     {"Content-Type": "application/json"})
        self.say(st == 200, "文件端點收到 JSON 消息（實機行為）", "HTTP %s" % st)
        return u

    def case_bad_input(self):
        print("\n[7] 惡意與異常輸入（全部應被安全處理）")
        st, _ = post(self.ev_url, b"{not json", {"Content-Type": "application/json"})
        self.say(st == 200, "壞 JSON 仍回 200（保住 keepalive 通道）", "HTTP %s" % st)
        self.msg({"event": "unknown_type", "sid": "4"}, "未知 event 類型")
        self.msg({"event": "start", "sid": "4"}, "缺少 uuid 的 start")
        self.file("/../../etc/passwd", JPEG, "路徑穿越嘗試（應存為安全檔名）")
        self.file("/4/67/x/bad.jpg", GARBAGE, "偽裝成 jpg 的執行檔（應拒收）")
        st, _ = post(self.ev_url + "WRONG", b"{}", {"Content-Type": "application/json"})
        self.say(st == 404, "錯誤金鑰", "HTTP %s" % st)

    def case_orphan_file(self):
        print("\n[8] 配對不到任何事件的檔案")
        self.file("/9/9/never/matched.jpg", JPEG, "孤兒檔案（應標為 pending → orphan）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--case", default="all")
    a = ap.parse_args()
    s = Sim(a.base, a.key)
    cases = {
        "connectivity": s.case_connectivity, "keepalive": s.case_keepalive,
        "normal": s.case_normal, "ooo": s.case_out_of_order,
        "variants": s.case_variants, "snaponly": s.case_snap_only,
        "gen2": s.case_gen2,
        "bad": s.case_bad_input, "orphan": s.case_orphan_file,
    }
    if a.case == "all":
        for fn in cases.values():
            fn()
    elif a.case in cases:
        cases[a.case]()
    else:
        print("可選 case:", ", ".join(cases) or "all")
        return 2
    print("\n完成，失敗 %d 項。" % s.fails)
    return 1 if s.fails else 0


if __name__ == "__main__":
    sys.exit(main())
