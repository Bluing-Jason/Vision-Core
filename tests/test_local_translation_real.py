"""Opt-in integration checks against the actual bundled CPU translation model.

Install the isolated runtime first, then run from the project root:
  VISIONCORE_LOCAL_MODEL_TEST=1 python -m unittest discover -s tests -p test_local_translation_real.py -v

These checks use a temporary database, real local inference and no HTTP
translation service. They deliberately avoid the full app startup workers.
"""
import copy
import importlib
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
NEGATION = re.compile(r"\b(no|not|none|nobody|never|without)\b", re.I)


@unittest.skipUnless(os.environ.get("VISIONCORE_LOCAL_MODEL_TEST") == "1",
                     "Set VISIONCORE_LOCAL_MODEL_TEST=1 to run the actual CPU model")
class LocalTranslationRealTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import the API with an inert config and logger, never the user's data
        # directory. Ordinary test discovery does not import the application.
        from app import config, db, event_translation, local_translation
        cls.db, cls.et, cls.local = db, event_translation, local_translation
        cls.defaults = config.DEFAULTS
        cls.interpreter = Path(os.environ.get("VISIONCORE_LOCAL_PYTHON", "") or
                               cls.defaults["translation"]["local_python"])
        section = copy.deepcopy(cls.defaults["translation"])
        section.update(enabled=True, provider="local", local_python=str(cls.interpreter),
                       local_model_dir=str(ROOT / "models" / "argos" / "zh_en"))
        reason = local_translation.unavailable_reason(section)
        if reason:
            raise RuntimeError("Actual local-model test requires a completed installation: " + reason)
        safe_cfg = copy.deepcopy(cls.defaults)
        with patch.object(config, "get_config", return_value=safe_cfg), \
                patch.object(logging, "FileHandler", return_value=logging.NullHandler()):
            cls.main = importlib.import_module("app.main")
        from fastapi.testclient import TestClient
        cls.test_client = TestClient

    def setUp(self):
        db, et, main = self.db, self.et, self.main
        et.stop()
        self.saved = (db._local, db._db_path, et._cfg, main.cfg)
        self.tmp = tempfile.TemporaryDirectory()
        db._local = threading.local()
        db.init(str(Path(self.tmp.name) / "local-translation.db"))
        self.conn = db.get()
        self.connections = [self.conn]
        self.connections_lock = threading.Lock()
        real_get = db.get

        def tracked_get():
            connection = real_get()
            with self.connections_lock:
                if connection not in self.connections:
                    self.connections.append(connection)
            return connection

        self.get_patch = patch.object(db, "get", side_effect=tracked_get)
        self.get_patch.start()
        et.init()
        self.cfg = copy.deepcopy(self.defaults)
        self.cfg["translation"].update(enabled=True, provider="local",
                                       local_python=str(self.interpreter),
                                       local_model_dir=str(ROOT / "models" / "argos" / "zh_en"))
        et._cfg, main.cfg = self.cfg, self.cfg
        stamp = db.now_iso()
        self.conn.execute("INSERT INTO tenants(id,code,name,created_at) VALUES(2,'local-other','Other',?)", (stamp,))
        for sid, tid in ((1, 1), (2, 2)):
            self.conn.execute("INSERT INTO ai_servers(id,tenant_id,name,device_key,created_at) VALUES(?,?,?,?,?)",
                              (sid, tid, "Local model fixture", "local-device-" + str(sid), stamp))
        for uid, tid in ((2, 1), (3, 2)):
            self.conn.execute("INSERT INTO users(id,tenant_id,username,password_hash,role,created_at)"
                              " VALUES(?,?,?,'unused','viewer',?)",
                              (uid, tid, "local-viewer-" + str(uid), stamp))
            self.conn.execute("INSERT INTO sessions(id,user_id,created_at,expires_at)"
                              " VALUES(?,?,?,'2099-01-01T00:00:00Z')",
                              ("local-session-" + str(uid), uid, stamp))
        self.conn.commit()
        # Any accidental use of the legacy external translation adapter fails
        # this test. The real local child has no external-provider fallback.
        self.http_patch = patch.object(et.urllib.request, "build_opener",
                                       side_effect=AssertionError("Offline translation attempted HTTP"))
        self.http_mock = self.http_patch.start()
        self.client = self.test_client(main.app)
        et.start(self.cfg)

    def tearDown(self):
        self.client.close()
        self.et.stop()
        self.http_patch.stop()
        self.get_patch.stop()
        for connection in self.connections:
            connection.close()
        self.db._local, self.db._db_path, self.et._cfg, self.main.cfg = self.saved
        self.tmp.cleanup()

    def event(self, eid, types, description, tenant=1):
        stamp = self.db.now_iso()
        raw = json.dumps({"fixture": eid, "原始描述": description}, ensure_ascii=False)
        self.conn.execute("INSERT INTO events(id,tenant_id,ai_server_id,source_uuid,event_types,description,raw_payload,"
                          "event_time_ms,review_status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (eid, tenant, tenant, "local-event-" + str(eid), json.dumps(types, ensure_ascii=False),
                           description, raw, int(time.time() * 1000), "pending", stamp, stamp))
        self.conn.commit()
        return dict(self.row(eid))

    def row(self, eid):
        return self.conn.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()

    def request(self, ids, user=2):
        self.client.cookies.clear()
        if user:
            self.client.cookies.set("aiep_session", "local-session-" + str(user))
        return self.client.post("/api/v1/events/english", json={"event_ids": ids})

    def ready(self, eid):
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            result = self.et.brief(self.conn, self.row(eid))
            if result["status"] == "ready":
                return result
            if result["status"] in ("failed", "unavailable"):
                self.fail("Actual CPU translation did not complete: " + json.dumps(result, ensure_ascii=True))
            time.sleep(0.02)
        self.fail("Actual CPU translation exceeded the integration-test deadline")

    def assert_english(self, result):
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["provider"], "local")
        self.assertTrue(result["machine"])
        self.assertFalse(HAN.search(result["description"]), result["description"])
        self.assertRegex(result["description"], r"[A-Za-z]")
        self.assertNotIn("▁", result["description"])
        self.http_mock.assert_not_called()

    def test_actual_monkey_ladder_and_negation_descriptions_preserve_originals(self):
        originals = [
            self.event(101, ["異常投喂馬騮"], "異常投喂馬騮: 畫面右側人行道上有兩人，其中一名身穿黑衣的男子"
                       "正面向路邊的一隻馬騮，並做出向地面投放食物的動作。"),
            self.event(102, ["不正當使用梯臺"], "不正當使用梯臺: 人物站在頂部平台，但安全橫桿未關閉。"),
            self.event(103, ["跌倒"], "沒有跌倒。沒有人受傷。"),
        ]
        response = self.request([101, 102, 103])
        self.assertEqual(response.status_code, 200)
        self.assertEqual({record["id"] for record in response.json()["events"]}, {101, 102, 103})
        results = [self.ready(eid) for eid in (101, 102, 103)]
        for original, result in zip(originals, results):
            self.assert_english(result)
            row = dict(self.row(original["id"]))
            for field in ("event_types", "description", "raw_payload", "updated_at", "review_status"):
                self.assertEqual(row[field], original[field], "Translation changed original " + field)
        self.assertEqual(results[0]["event_types"], ["Unusual monkey feeding"])
        self.assertRegex(results[0]["description"].lower(), r"\bmonkey(s)?\b")
        self.assertRegex(results[0]["description"].lower(), r"\bfood\b")
        self.assertRegex(results[0]["description"].lower(), r"\b(two|2)\b")
        self.assertRegex(results[1]["description"].lower(), r"\bplatform\b")
        self.assertRegex(results[1]["description"], NEGATION)
        self.assertRegex(results[2]["description"], NEGATION)
        # Repeat the API request: cached English, no extra model attempts.
        self.request([101, 102, 103])
        self.assertEqual([row[0] for row in self.conn.execute("SELECT attempts FROM event_english_cache ORDER BY event_id")],
                         [1, 1, 1])

    def test_actual_simplified_unknown_event_type_and_new_description(self):
        original = self.event(104, ["工人靠近门口"], "两名工人站在门口，其中一人拿着蓝色雨伞。没有人跌倒。")
        self.assertEqual(self.request([104]).status_code, 200)
        result = self.ready(104)
        self.assert_english(result)
        self.assertFalse(HAN.search(result["event_types"][0]))
        self.assertRegex(result["description"].lower(), r"\bumbrella\b")
        self.assertRegex(result["description"], NEGATION)
        self.assertEqual(self.row(104)["description"], original["description"])

    def test_source_change_invalidates_real_cache_and_preserves_negation(self):
        self.event(105, ["吸煙"], "有人吸煙。")
        self.request([105])
        before = self.ready(105)
        self.conn.execute("UPDATE events SET description='沒有人吸煙。' WHERE id=105")
        self.conn.commit()
        changed = self.et.brief(self.conn, self.row(105))
        self.assertEqual(changed["status"], "pending")
        self.assertEqual(changed["description"], "沒有人吸煙。")
        self.assertNotEqual(changed["source_hash"], before["source_hash"])
        self.request([105])
        after = self.ready(105)
        self.assert_english(after)
        self.assertNotEqual(before["description"], after["description"])
        self.assertRegex(after["description"], NEGATION)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_english_cache WHERE event_id=105").fetchone()[0], 1)
        self.assertEqual(self.row(105)["description"], "沒有人吸煙。")

    def test_authenticated_tenant_scope_is_preserved_with_real_model(self):
        self.event(106, ["吸煙"], "有人在門口吸煙。")
        self.event(107, ["吸煙"], "有人在門口吸煙。", tenant=2)
        self.assertEqual(self.request([106], user=None).status_code, 401)
        blocked = self.request([107])
        self.assertEqual(blocked.status_code, 200)
        self.assertEqual(blocked.json()["events"], [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_english_cache").fetchone()[0], 0)
        allowed = self.request([106, 107])
        self.assertEqual([record["id"] for record in allowed.json()["events"]], [106])
        self.assert_english(self.ready(106))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_english_cache WHERE event_id=107").fetchone()[0], 0)
        other = self.request([106, 107], user=3)
        self.assertEqual([record["id"] for record in other.json()["events"]], [107])
        self.assert_english(self.ready(107))
        self.assertEqual([tuple(row) for row in self.conn.execute("SELECT tenant_id,event_id FROM event_english_cache ORDER BY event_id")],
                         [(1, 106), (2, 107)])


if __name__ == "__main__":
    unittest.main()
