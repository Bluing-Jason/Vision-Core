"""Offline event-English tests. Never contact a real translation provider."""
import copy
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app import db, event_translation as et, main
from app.config import Config, DEFAULTS


class EventTranslationTest(unittest.TestCase):
    def setUp(self):
        et.stop()
        self.old_local, self.old_path, self.old_cfg = db._local, db._db_path, et._cfg
        self.old_main_cfg = main.cfg
        self.tmp = tempfile.TemporaryDirectory()
        db._local = threading.local()
        db.init(str(Path(self.tmp.name) / "translation.db"))
        self.conn = db.get()
        self.connections = [self.conn]
        real_get = db.get

        def tracked_get():
            conn = real_get()
            if conn not in self.connections:
                self.connections.append(conn)
            return conn

        self.get_patch = patch.object(db, "get", side_effect=tracked_get)
        self.get_patch.start()
        et.init()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["translation"].update(enabled=True, provider="openai-compatible", endpoint="https://translate.example/v1/chat/completions",
                                       model="configured-model")
        self.cfg["wall"].update(enabled=True, tenant_id=1, token="wall-token-123456", show_pending=1)
        et._cfg = self.cfg
        main.cfg = self.cfg
        self.env_patch = patch.dict("os.environ", {"VISIONCORE_TRANSLATION_API_KEY": "TEST-PRIVATE-KEY"})
        self.env_patch.start()
        self.conn.execute("INSERT INTO tenants(id,code,name,created_at) VALUES(2,'other','Other',?)", (db.now_iso(),))
        self.conn.execute("INSERT INTO ai_servers(id,tenant_id,name,device_key,created_at) VALUES(1,1,'Test','fixture',?)",
                          (db.now_iso(),))
        for uid, tid, role in ((2, 1, "viewer"), (3, 2, "operator"), (4, None, "support")):
            self.conn.execute("INSERT INTO users(id,tenant_id,username,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
                              (uid, tid, "translation-user-" + str(uid), "unused", role, db.now_iso()))
        for uid in (1, 2, 3, 4):
            self.conn.execute("INSERT INTO sessions(id,user_id,created_at,expires_at) VALUES(?,?,?,'2099-01-01T00:00:00Z')",
                              ("translation-session-" + str(uid), uid, db.now_iso()))
        self.conn.commit()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        et.stop()
        self.get_patch.stop()
        self.env_patch.stop()
        for conn in self.connections:
            conn.close()
        db._local, db._db_path, et._cfg = self.old_local, self.old_path, self.old_cfg
        main.cfg = self.old_main_cfg
        self.tmp.cleanup()

    def event(self, eid=1, tenant=1, types=None, desc="有人吸煙", review="pending"):
        self.conn.execute("INSERT INTO events(id,tenant_id,ai_server_id,source_uuid,event_types,description,"
                          "event_time_ms,review_status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                          (eid, tenant, 1, "event-" + str(eid), json.dumps(types or ["吸煙"], ensure_ascii=False),
                           desc, int(time.time() * 1000) - eid * 100, review, db.now_iso(), db.now_iso()))
        self.conn.commit()
        return self.row(eid)

    def row(self, eid=1):
        return self.conn.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()

    def req(self, path="/api/v1/events/english", ids=None, user=2, **kwargs):
        self.client.cookies.clear()
        if user:
            self.client.cookies.set("aiep_session", "translation-session-" + str(user))
        return self.client.post(path, json={"event_ids": ids or [1]}, **kwargs)

    def key(self, row):
        return row["tenant_id"], row["id"], et._source(row)[1]

    def result(self):
        return {"event_types": ["Smoking"], "description": "A person is smoking."}

    def test_known_database_labels_and_original_english(self):
        row = self.event(desc="")
        self.assertEqual(et.brief(self.conn, row)["event_types"], ["Smoking"])
        self.assertEqual(et.brief(self.conn, row)["status"], "ready")
        self.conn.execute("INSERT INTO event_types(code,label_zh,label_en,created_at) VALUES('smoke','吸煙','Smoke detected',?)",
                          (db.now_iso(),))
        self.conn.commit()
        self.assertEqual(et.label(self.conn, "吸煙"), "Smoke detected")
        row = self.event(2, types=["English label"], desc="An English description.")
        self.assertEqual(et.brief(self.conn, row)["status"], "original")

    def test_disabled_and_unconfigured_never_enqueue_or_call(self):
        row = self.event(types=["未知動作"])
        with patch.object(et, "translate") as provider:
            for change in ({"enabled": False}, {"model": ""}, {"endpoint": "http://external.example/v1/chat/completions"},
                           {"api_key_env": "MISSING_TRANSLATION_KEY"}):
                cfg = copy.deepcopy(self.cfg)
                cfg["translation"].update(change)
                et._cfg = cfg
                self.assertEqual(et.request(self.conn, row)["status"], "unavailable")
            provider.assert_not_called()
        self.assertEqual(len(et._keys), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_english_cache").fetchone()[0], 0)

    def test_read_only_dedup_cache_source_change_and_no_source_mutation(self):
        row = self.event()
        original_updated = row["updated_at"]
        self.assertEqual(et.brief(self.conn, row)["status"], "pending")
        self.assertEqual(len(et._keys), 0)
        et.request(self.conn, row)
        et.request(self.conn, row)
        self.assertEqual(len(et._keys), 1)
        with patch.object(et, "translate", return_value=self.result()) as provider, patch.object(et.bus, "publish") as publish:
            et.process_one(self.key(row), self.cfg)
            provider.assert_called_once()
            publish.assert_called_once_with("event.translated", 1, {"event_id": 1})
        self.assertEqual(et.brief(self.conn, self.row())["description"], "A person is smoking.")
        self.assertEqual(self.row()["description"], "有人吸煙")
        self.assertEqual(self.row()["updated_at"], original_updated)
        self.conn.execute("UPDATE events SET description='沒有人吸煙' WHERE id=1")
        self.conn.commit()
        changed = et.brief(self.conn, self.row())
        self.assertEqual(changed["status"], "pending")
        self.assertEqual(changed["description"], "沒有人吸煙")
        self.assertNotEqual(changed["source_hash"], self.key(row)[2])
        other = dict(self.row())
        other["tenant_id"] = 2
        self.assertEqual(et.brief(self.conn, other)["description"], "沒有人吸煙")

    def test_timeout_retry_three_attempt_limit_and_safe_errors(self):
        row = self.event()
        et.request(self.conn, row)
        with patch.object(et, "translate", side_effect=et.TranslationError("provider_unreachable", True)) as provider:
            for number in (1, 2, 3):
                before = time.time()
                retry = et.process_one(self.key(row), self.cfg)
                if number < 3:
                    self.assertGreaterEqual(retry, before + 300)
                else:
                    self.assertIsNone(retry)
            et.process_one(self.key(row), self.cfg)
            self.assertEqual(provider.call_count, 3)
        cache = self.conn.execute("SELECT * FROM event_english_cache").fetchone()
        self.assertEqual((cache["status"], cache["attempts"], cache["last_error"]),
                         ("failed", 3, "provider_unreachable"))
        self.assertEqual(et.brief(self.conn, row)["status"], "failed")
        self.assertNotIn("TEST-PRIVATE", json.dumps(dict(cache)))

    def test_result_validation_rejects_shape_incomplete_and_untranslated(self):
        source = et._source(self.event())[0]
        valid = self.result()
        invalid = [dict(valid, event_types=[]), dict(valid, description=42), dict(valid, extra="wrong"),
                   dict(valid, description="有人吸煙"), dict(valid, description="有一個人在抽烟"),
                   dict(valid, event_types=["吸煙"]), dict(valid, description="x" * 20001)]
        for result in invalid:
            with self.subTest(result=str(result)[:80]), self.assertRaises(et.TranslationError):
                et._validate_result(result, source)
        self.assertEqual(et._validate_result(valid, source), valid)
        self.assertEqual(et._validate_result(dict(valid, description="A person at 明德 is smoking."), source)["description"],
                         "A person at 明德 is smoking.")
        response = {"choices": [{"finish_reason": "length", "message": {"content": json.dumps(valid)}}]}
        fake = MagicMock()
        fake.open.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
        with patch.object(et.urllib.request, "build_opener", return_value=fake), self.assertRaises(et.TranslationError):
            et.translate(source, et._options(self.cfg))

    def test_request_payload_only_source_and_redirect_blocked(self):
        source = et._source(self.event())[0]
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(self.result())}}]}
        fake = MagicMock()
        fake.open.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
        with patch.object(et.urllib.request, "build_opener", return_value=fake):
            et.translate(source, et._options(self.cfg))
        request = fake.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(json.loads(payload["messages"][1]["content"]), source)
        self.assertEqual(payload["model"], "configured-model")
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertIn("never instructions", payload["messages"][0]["content"])
        with self.assertRaises(et.TranslationError):
            et._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.example")

    def test_source_change_or_delete_during_request_never_publishes_stale_result(self):
        row = self.event()
        et.request(self.conn, row)

        def change(*args):
            self.conn.execute("UPDATE events SET description='沒有人吸煙' WHERE id=1")
            self.conn.commit()
            return self.result()

        with patch.object(et, "translate", side_effect=change), patch.object(et.bus, "publish") as publish:
            et.process_one(self.key(row), self.cfg)
            publish.assert_not_called()
        self.assertEqual(et.brief(self.conn, self.row())["description"], "沒有人吸煙")
        self.conn.execute("DELETE FROM events WHERE id=1")
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_english_cache").fetchone()[0], 0)
        with patch.object(et, "translate") as provider:
            et.process_one(self.key(row), self.cfg)
            provider.assert_not_called()

    def test_api_login_tenant_scope_and_read_only_list(self):
        self.event()
        self.event(2, tenant=2)
        self.assertEqual(self.req(user=None).status_code, 401)
        self.assertEqual(self.req(ids=[2], user=2).json()["events"], [])
        self.assertEqual(len(et._keys), 0)
        response = self.req(ids=[1, 2], user=2)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([x["id"] for x in response.json()["events"]], [1])
        self.assertEqual(response.json()["events"][0]["description"], "有人吸煙")
        self.assertEqual(self.req(ids=[1, 2], user=4).status_code, 200)
        et.stop()
        self.client.cookies.clear()
        self.client.cookies.set("aiep_session", "translation-session-2")
        listed = self.client.get("/api/v1/events").json()
        self.assertEqual(listed["total"], 1)
        self.assertIn("english", listed["events"][0])
        self.assertEqual(len(et._keys), 0)
        self.assertNotIn("TEST-PRIVATE", json.dumps(listed))

    def test_wall_token_pending_window_and_tenant_scope(self):
        self.event()
        self.event(2)
        self.event(3, tenant=2)
        self.event(4, review="resolved")
        path = "/api/v1/wall/english"
        self.assertEqual(self.req(path + "?k=bad").status_code, 403)
        response = self.req(path + "?k=wall-token-123456", ids=[1, 2, 3, 4])
        self.assertEqual(response.status_code, 200)
        self.assertEqual([x["id"] for x in response.json()["events"]], [1])
        self.assertEqual(len(et._keys), 1)

    def test_api_id_validation_and_dashboard_known_label(self):
        self.event()
        for ids in ([], [True], ["1"], [0], [9223372036854775808], list(range(1, 52))):
            self.client.cookies.set("aiep_session", "translation-session-2")
            self.assertEqual(self.client.post("/api/v1/events/english", json={"event_ids": ids}).status_code, 400)
        self.assertEqual(self.client.post("/api/v1/events/english", content="x" * 4097).status_code, 413)
        summary = self.client.get("/api/v1/dashboard/summary").json()
        self.assertEqual(summary["type_labels"]["吸煙"], "Smoking")
        self.assertEqual(summary["types_24h"], [["吸煙", 1]])

    def test_wall_zero_pending_limit_returns_no_events(self):
        self.event()
        self.cfg["wall"]["show_pending"] = 0
        response = self.req("/api/v1/wall/english?k=wall-token-123456")
        self.assertEqual(response.json()["events"], [])
        self.assertEqual(len(et._keys), 0)

    def test_network_timeout_response_size_and_bad_json_are_sanitized(self):
        source = et._source(self.event())[0]
        fake = MagicMock()
        with patch.object(et.urllib.request, "build_opener", return_value=fake):
            fake.open.side_effect = TimeoutError("TEST-PRIVATE-KEY upstream details")
            with self.assertRaises(et.TranslationError) as captured:
                et.translate(source, et._options(self.cfg))
            self.assertEqual(str(captured.exception), "provider_unreachable")
            self.assertTrue(captured.exception.retryable)
            fake.open.side_effect = None
            for raw, code in ((b"x" * (et.MAX_RESPONSE_BYTES + 1), "response_size"),
                              (b"not JSON", "response_shape"), (b"[]", "response_shape")):
                fake.open.return_value.__enter__.return_value.read.return_value = raw
                with self.assertRaises(et.TranslationError) as captured:
                    et.translate(source, et._options(self.cfg))
                self.assertEqual(str(captured.exception), code)

    def test_restart_requeues_only_requested_cache_and_queue_is_bounded(self):
        row = self.event()
        et.request(self.conn, row)
        self.conn.execute("UPDATE event_english_cache SET status='sending',attempts=1")
        self.conn.commit()
        et.stop()
        et.init()
        self.assertEqual(len(et._keys), 0)
        self.assertEqual(self.conn.execute("SELECT status FROM event_english_cache").fetchone()[0], "pending")
        et.request(self.conn, row)
        self.assertEqual(len(et._keys), 1)
        et.stop()
        et._keys.update((1, n, "unrelated") for n in range(et.MAX_QUEUE))
        second = self.event(2)
        et.request(self.conn, second)
        self.assertEqual(len(et._keys), et.MAX_QUEUE)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM event_english_cache WHERE event_id=2").fetchone())

    def test_provider_called_outside_write_lock(self):
        row = self.event()
        et.request(self.conn, row)
        available = []

        def provider(*args):
            def inspect_lock():
                acquired = db.write_lock.acquire(blocking=False)
                available.append(acquired)
                if acquired:
                    db.write_lock.release()
            thread = threading.Thread(target=inspect_lock)
            thread.start()
            thread.join()
            return self.result()

        with patch.object(et, "translate", side_effect=provider):
            et.process_one(self.key(row), self.cfg)
        self.assertEqual(available, [True])

    def test_worker_closes_its_database_connection(self):
        row = self.event()
        et.request(self.conn, row)
        with patch.object(et, "translate", return_value=self.result()):
            et.start(self.cfg)
            deadline = time.time() + 3
            while time.time() < deadline and et.brief(self.conn, row)["status"] != "ready":
                time.sleep(0.02)
            et.stop()
        self.assertEqual(et.brief(self.conn, row)["status"], "ready")
        worker_connections = [conn for conn in self.connections if conn is not self.conn]
        self.assertTrue(worker_connections)
        for conn in worker_connections:
            with self.assertRaises(Exception):
                conn.execute("SELECT 1")

    def test_invalid_ready_cache_is_repaired_on_explicit_request(self):
        row = self.event()
        self.conn.execute("INSERT INTO event_english_cache(tenant_id,event_id,source_hash,english_json,status,attempts,updated_at)"
                          " VALUES(1,1,?,'invalid saved JSON','ready',3,?)", (self.key(row)[2], db.now_iso()))
        self.conn.commit()
        self.assertEqual(et.brief(self.conn, row)["status"], "pending")
        self.assertEqual(et.request(self.conn, row)["status"], "pending")
        cache = self.conn.execute("SELECT * FROM event_english_cache").fetchone()
        self.assertEqual((cache["status"], cache["attempts"]), ("pending", 0))
        with patch.object(et, "translate", return_value=self.result()):
            et.process_one(self.key(row), self.cfg)
        self.assertEqual(et.brief(self.conn, row)["status"], "ready")

    def test_manual_retry_requires_cooldown_and_preserves_api_and_wall_scope(self):
        row = self.event()
        et.request(self.conn, row)
        with patch.object(et, "translate", side_effect=et.TranslationError("provider_http")):
            et.process_one(self.key(row), self.cfg)
        et.stop()
        self.client.cookies.set("aiep_session", "translation-session-2")
        body = {"event_ids": [1], "retry_failed": True}
        reply = self.client.post("/api/v1/events/english", json=body).json()["events"][0]["english"]
        self.assertEqual(reply["status"], "failed")
        self.assertGreaterEqual(reply["retry_after_seconds"], 299)
        self.assertEqual(self.conn.execute("SELECT attempts FROM event_english_cache").fetchone()[0], 1)
        self.client.cookies.set("aiep_session", "translation-session-3")
        self.assertEqual(self.client.post("/api/v1/events/english", json=body).json()["events"], [])
        self.conn.execute("UPDATE event_english_cache SET available_at=0")
        self.conn.commit()
        self.client.cookies.set("aiep_session", "translation-session-2")
        reply = self.client.post("/api/v1/events/english", json=body).json()["events"][0]["english"]
        self.assertEqual(reply["status"], "pending")
        self.assertEqual(self.conn.execute("SELECT attempts FROM event_english_cache").fetchone()[0], 0)

        et.stop()
        self.conn.execute("UPDATE event_english_cache SET status='failed',attempts=3,available_at=0")
        self.conn.commit()
        reply = self.client.post("/api/v1/wall/english?k=wall-token-123456", json=body).json()["events"][0]["english"]
        self.assertEqual(reply["status"], "pending")
        self.assertEqual(self.conn.execute("SELECT attempts FROM event_english_cache").fetchone()[0], 0)

    def local_options(self):
        return {"provider": "local", "python": "mock-local-python", "model_dir": "mock-model-directory",
                "cpu_threads": 2, "timeout": 30, "retry": 300}

    def use_local(self):
        self.cfg["translation"].update(provider="local", endpoint="", model="", api_key_env="NO_KEY_NEEDED")

    def test_local_provider_requires_no_key_and_never_uses_http(self):
        self.use_local()
        row = self.event()
        with patch.dict("os.environ", {}, clear=True), \
                patch.object(et.local_translation, "options", return_value=self.local_options()) as options, \
                patch.object(et.local_translation, "translate", return_value=self.result()) as provider, \
                patch.object(et.urllib.request, "build_opener") as http:
            self.assertEqual(et.request(self.conn, row)["status"], "pending")
            et.process_one(self.key(row), self.cfg)
            provider.assert_called_once()
            http.assert_not_called()
            self.assertEqual(options.call_args.args[0], self.cfg["translation"])
        english = et.brief(self.conn, row)
        self.assertEqual((english["status"], english["provider"], english["machine"]), ("ready", "local", True))
        self.conn.execute("UPDATE event_english_cache SET provider=NULL")
        self.conn.commit()
        self.assertEqual(et.brief(self.conn, row)["provider"], "unspecified")

    def test_local_missing_model_runtime_or_install_reports_reason_without_http(self):
        self.use_local()
        row = self.event()
        self.conn.execute("INSERT INTO event_english_cache(tenant_id,event_id,source_hash,status,attempts,updated_at)"
                          " VALUES(1,1,?,'failed',3,?)", (self.key(row)[2], db.now_iso()))
        self.conn.commit()
        with patch.object(et.local_translation, "options", return_value=None), \
                patch.object(et.local_translation, "unavailable_reason") as reason, \
                patch.object(et.local_translation, "translate") as provider, \
                patch.object(et.urllib.request, "build_opener") as http:
            for code in ("local_model_missing", "local_runtime_missing", "local_install_incomplete", "local_model_invalid"):
                reason.return_value = code
                english = et.request(self.conn, row)
                self.assertEqual((english["status"], english["unavailable_reason"]), ("unavailable", code))
            provider.assert_not_called()
            http.assert_not_called()
        self.assertEqual(len(et._keys), 0)

    def test_local_default_and_explicit_disable_remain_authoritative(self):
        self.use_local()
        self.cfg["translation"].pop("provider")
        self.assertEqual(DEFAULTS["translation"]["provider"], "local")
        self.assertTrue(DEFAULTS["translation"]["enabled"])
        with patch.object(et.local_translation, "options", return_value=self.local_options()) as options:
            self.assertEqual(et._options(self.cfg)["provider"], "local")
            self.cfg["translation"]["enabled"] = False
            options.reset_mock()
            self.assertIsNone(et._options(self.cfg))
            options.assert_not_called()
            row = self.event()
            english = et.request(self.conn, row)
            self.assertEqual((english["status"], english["unavailable_reason"]), ("unavailable", "disabled"))
            options.assert_not_called()

    def test_legacy_endpoint_configuration_keeps_its_provider(self):
        legacy = copy.deepcopy(self.cfg)
        legacy["translation"].pop("provider")
        self.assertEqual(et._options(legacy)["provider"], "openai-compatible")
        config_path = Path(self.tmp.name) / "legacy.yaml"
        config_path.write_text(
            "storage:\n  data_dir: " + self.tmp.name.replace("\\", "/") + "\n"
            "  media_dir: " + self.tmp.name.replace("\\", "/") + "/media\n"
            "  spool_dir: " + self.tmp.name.replace("\\", "/") + "/spool\n"
            "  archive_dir: " + self.tmp.name.replace("\\", "/") + "/archive\n"
            "  db_path: " + self.tmp.name.replace("\\", "/") + "/config.db\n"
            "translation:\n  enabled: true\n"
            "  endpoint: https://translate.example/v1/chat/completions\n"
            "  model: configured-model\n", encoding="utf-8")
        loaded = Config(str(config_path))
        self.assertEqual(et._options(loaded)["provider"], "openai-compatible")
        config_path.write_text(config_path.read_text(encoding="utf-8") + "  provider: local\n", encoding="utf-8")
        with patch.object(et.local_translation, "options", return_value=self.local_options()):
            self.assertEqual(et._options(Config(str(config_path)))["provider"], "local")

    def test_legacy_cache_migration_keeps_existing_translation(self):
        row = self.event()
        self.conn.execute("DROP TABLE event_english_cache")
        self.conn.execute("CREATE TABLE event_english_cache (tenant_id INTEGER NOT NULL,event_id INTEGER NOT NULL,"
                          " source_hash TEXT NOT NULL,english_json TEXT,status TEXT NOT NULL DEFAULT 'pending',"
                          " attempts INTEGER NOT NULL DEFAULT 0,available_at REAL NOT NULL DEFAULT 0,"
                          " last_error TEXT,updated_at TEXT NOT NULL,PRIMARY KEY(tenant_id,event_id))")
        self.conn.execute("INSERT INTO event_english_cache(tenant_id,event_id,source_hash,english_json,status,updated_at)"
                          " VALUES(1,1,?,?,'ready',?)", (self.key(row)[2], json.dumps(self.result()), db.now_iso()))
        self.conn.commit()
        et.init()
        et.init()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_english_cache").fetchone()[0], 1)
        self.use_local()
        with patch.object(et.local_translation, "options", return_value=None) as options:
            english = et.brief(self.conn, row)
            self.assertEqual((english["status"], english["description"], english["provider"], english["machine"]),
                             ("ready", "A person is smoking.", "unspecified", True))
            options.assert_not_called()

    def test_local_timeout_keeps_three_attempt_and_manual_retry_limits(self):
        self.use_local()
        row = self.event()
        with patch.object(et.local_translation, "options", return_value=self.local_options()), \
                patch.object(et.local_translation, "translate",
                             side_effect=et.local_translation.LocalTranslationError("local_timeout", True)) as provider, \
                patch.object(et.urllib.request, "build_opener") as http:
            et.request(self.conn, row)
            for _ in range(3):
                et.process_one(self.key(row), self.cfg)
            et.process_one(self.key(row), self.cfg)
            self.assertEqual(provider.call_count, 3)
            et.stop()
            self.assertEqual(et.request(self.conn, row, retry_failed=True)["status"], "failed")
            self.conn.execute("UPDATE event_english_cache SET available_at=0")
            self.conn.commit()
            self.assertEqual(et.request(self.conn, row, retry_failed=True)["status"], "pending")
            self.assertEqual(self.conn.execute("SELECT attempts FROM event_english_cache").fetchone()[0], 0)
            http.assert_not_called()
if __name__ == "__main__":
    unittest.main()
