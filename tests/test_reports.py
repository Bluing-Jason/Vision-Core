"""Report statistics, tenant authorization and durable export regressions.

All data and files are synthetic. These tests never open a user's workbook,
production configuration, database or remote server.
"""
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import struct
import threading
import time
import unittest
import zipfile
import zlib
from xml.etree import ElementTree as ET
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config, db, reports


class ReportTest(unittest.TestCase):
    def setUp(self):
        reports.stop()
        self.old = db._local, db._db_path, reports._cfg
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db._local = threading.local()
        db.init(str(self.root / "reports.db"))
        self.conn = db.get()
        self.connections = [self.conn]
        self.lock = threading.Lock()
        original = db.get
        def tracked_get():
            connection = original()
            with self.lock:
                if connection not in self.connections:
                    self.connections.append(connection)
            return connection
        self.track = patch.object(db, "get", side_effect=tracked_get)
        self.track.start()
        self.cfg = copy.deepcopy(config.DEFAULTS)
        self.cfg["storage"]["data_dir"] = str(self.root / "data")
        self.cfg["storage"]["media_dir"] = str(self.root / "data" / "media")
        self.cfg["reports"] = {"max_export_events": 5000, "max_images": 1000}
        reports.init(self.cfg)
        stamp = db.now_iso()
        self.conn.execute("INSERT INTO tenants(id,code,name,created_at) VALUES(2,'other-report','Other tenant',?)", (stamp,))
        for sid, tid, name in ((1, 1, "Device A"), (2, 2, "Device B secret"), (3, 1, "Device C")):
            self.conn.execute("INSERT INTO ai_servers(id,tenant_id,name,device_key,created_at) VALUES(?,?,?,?,?)",
                              (sid, tid, name, "fixture-report-device-%s" % sid, stamp))
        for cid, tid, sid, name in ((1, 1, 1, "Point A"), (2, 2, 2, "Point B secret"), (3, 1, 3, "Point C")):
            self.conn.execute("INSERT INTO cameras(id,tenant_id,ai_server_id,source_vid,display_name,created_at) VALUES(?,?,?,?,?,?)",
                              (cid, tid, sid, str(cid), name, stamp))
        for uid, tid, role in ((2, 1, "viewer"), (3, 2, "viewer"), (4, 1, "auditor"),
                                (5, None, "support"), (6, 1, "operator"), (7, 1, "supervisor"), (8, 1, "customer_admin")):
            self.conn.execute("INSERT INTO users(id,tenant_id,username,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
                              (uid, tid, "fixture-report-user-%s" % uid, "unused", role, stamp))
        for uid in range(1, 9):
            self.conn.execute("INSERT INTO sessions(id,user_id,created_at,expires_at) VALUES(?,?,?,'2099-01-01T00:00:00Z')",
                              ("fixture-report-session-%s" % uid, uid, stamp))
        self.conn.commit()
        app = FastAPI()
        app.include_router(reports.router)
        self.client = TestClient(app)
        self.base = {"tenant_id": 1, "start_date": "2026-10-01", "end_date": "2026-10-02",
                     "time_basis": "recorded", "include_images": True}

    def tearDown(self):
        self.client.close()
        reports.stop()
        self.track.stop()
        for connection in self.connections:
            connection.close()
        db._local, db._db_path, reports._cfg = self.old
        self.tmp.cleanup()

    def req(self, method, suffix="", user=2, **kwargs):
        self.client.cookies.clear()
        if user:
            self.client.cookies.set("aiep_session", "fixture-report-session-%s" % user)
        return self.client.request(method, "/api/v1/reports" + suffix, **kwargs)

    def preview(self, **filters):
        return self.req("POST", "/preview", json={**self.base, **filters})

    def seed(self, eid, stamp="2026-10-01T00:00:00Z", event_ms=1790776800000,
             review="pending", types=None, tid=1, sid=None, cid=None, description="Synthetic AI description"):
        sid = sid or tid
        cid = cid or tid
        self.conn.execute("INSERT INTO events(id,tenant_id,ai_server_id,camera_id,source_uuid,camera_name,"
                          "event_types,description,event_time_ms,review_status,object_count,raw_payload,created_at,updated_at)"
                          " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (eid, tid, sid, cid, "fixture-event-%s" % eid, "Original point", json.dumps(types or ["吸煙"], ensure_ascii=False),
                           description, event_ms, review, 99, '{"unchanged":true}', stamp, stamp))
        self.conn.commit()

    def snapshot(self, eid, mid, tid=1, key=None, mime="image/png", exists=True, upload="stored"):
        key = key or "t%d/s%d/fixture-%s.png" % (tid, tid, mid)
        if exists and ".." not in key:
            path = Path(self.cfg["storage"]["media_dir"]) / key
            path.parent.mkdir(parents=True, exist_ok=True)
            # Signature is enough for backend lookup; writer owns image decode.
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"fixture-snapshot")
        self.conn.execute("INSERT INTO event_media(id,tenant_id,event_id,ai_server_id,media_type,storage_key,mime_type,"
                          "upload_status,created_at) VALUES(?,?,?,?,'snapshot',?,?,?,?)",
                          (mid, tid, eid, tid, key, mime, upload, db.now_iso()))
        self.conn.commit()

    def create(self, **filters):
        response = self.req("POST", json={**self.base, **filters})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def row(self, job_id):
        return self.conn.execute("SELECT * FROM report_jobs WHERE id=?", (job_id,)).fetchone()

    def wait_job(self, job_id, statuses=("ready", "failed")):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            row = self.row(job_id)
            if row["status"] in statuses:
                return row
            time.sleep(0.02)
        self.fail("Report worker did not complete: %s" % dict(self.row(job_id)))

    @staticmethod
    def fake_writer(path, context, events, snapshots, include_images=True, progress=None):
        if progress:
            progress(0, len(events))
            for index, event in enumerate(events):
                progress(index + 1, len(events))
        Path(path).write_bytes(b"PK-test-workbook")

    def test_every_route_requires_login_before_query_or_download(self):
        for method, suffix in (("GET", "/options"), ("GET", ""), ("POST", ""),
                                ("POST", "/preview"), ("GET", "/" + "a" * 32),
                                ("GET", "/" + "a" * 32 + "/download")):
            response = self.req(method, suffix, user=None, json=self.base if method == "POST" else None)
            self.assertEqual(response.status_code, 401, (method, suffix, response.text))

    def test_read_roles_can_preview_and_generate_without_write_privilege(self):
        self.seed(101)
        for user in (1, 2, 4, 5, 6, 7, 8):
            response = self.req("POST", "/preview", user=user, json=self.base)
            self.assertEqual(response.status_code, 200, response.text)
            response = self.req("POST", user=user, json=self.base)
            self.assertEqual(response.status_code, 200, response.text)

    def test_options_are_tenant_scoped_and_never_include_device_credentials(self):
        self.seed(101, types=["Own category"])
        self.seed(201, tid=2, types=["Other secret category"])
        response = self.req("GET", "/options")
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual([tenant["id"] for tenant in result["tenants"]], [1])
        self.assertEqual({device["id"] for device in result["devices"]}, {1, 3})
        self.assertEqual({camera["id"] for camera in result["cameras"]}, {1, 3})
        self.assertEqual(result["event_types"], ["Own category"])
        self.assertNotIn("device_key", response.text)
        self.assertNotIn("live_password", response.text)
        self.assertNotIn("Other secret", response.text)
        self.assertEqual(self.req("GET", "/options?tenant_id=2").status_code, 404)
        other = self.req("GET", "/options?tenant_id=2", user=1).json()
        self.assertEqual(other["event_types"], ["Other secret category"])

    def test_cross_tenant_conditions_are_rejected_not_empty_successes(self):
        for filters in ({"tenant_id": 2}, {"ai_server_id": 2}, {"camera_id": 2}):
            response = self.preview(**filters)
            self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.preview(ai_server_id=1, camera_id=3).status_code, 400)

    def test_super_reports_always_have_one_selected_tenant(self):
        self.seed(101)
        self.seed(201, tid=2)
        response = self.req("POST", "/preview", user=1, json={"start_date": "2026-10-01", "end_date": "2026-10-02"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["filters"]["tenant_id"], 1)
        self.assertEqual(response.json()["summary"]["total"], 1)
        other = self.req("POST", "/preview", user=1, json={**self.base, "tenant_id": 2})
        self.assertEqual(other.json()["summary"]["total"], 1)
        self.assertEqual(other.json()["events"][0]["id"], 201)

    def test_hong_kong_boundaries_include_midnight_and_exclude_following_day(self):
        for eid, stamp in ((101, "2026-09-30T15:59:59.999Z"), (102, "2026-09-30T16:00:00Z"),
                            (103, "2026-10-02T15:59:59.999Z"), (104, "2026-10-02T16:00:00.000Z")):
            self.seed(eid, stamp=stamp)
        result = self.preview().json()
        self.assertEqual(result["summary"]["total"], 2)
        self.assertEqual([event["id"] for event in result["events"]], [103, 102])
        self.assertEqual(result["events"][1]["time"], "2026-10-01T00:00:00+08:00")
        self.assertEqual(result["days"], [{"date": "2026-10-01", "count": 1}, {"date": "2026-10-02", "count": 1}])

    def test_event_time_basis_uses_milliseconds_independently_of_recorded_time(self):
        from datetime import datetime, timezone
        start = int(datetime(2026, 9, 30, 16, tzinfo=timezone.utc).timestamp() * 1000)
        self.seed(101, stamp="2026-11-01T00:00:00Z", event_ms=start)
        self.seed(102, stamp="2026-10-01T00:00:00Z", event_ms=start - 1)
        self.seed(103, stamp="2026-10-01T00:00:00Z", event_ms=start + 2 * 86400000)
        recorded = self.preview().json()
        source = self.preview(time_basis="event").json()
        self.assertEqual(recorded["summary"]["total"], 2)
        self.assertEqual(source["summary"]["total"], 1)
        self.assertEqual(source["events"][0]["id"], 101)

    def test_zero_dates_and_previous_zero_have_no_misleading_percentage(self):
        result = self.preview().json()
        self.assertEqual(result["summary"], {"total": 0, "confirmed": 0, "false_alarm": 0, "pending": 0,
                                             "previous_total": 0, "change_percent": None})
        self.assertEqual(result["days"], [{"date": "2026-10-01", "count": 0}, {"date": "2026-10-02", "count": 0}])

    def test_previous_period_is_immediately_preceding_and_equal_length(self):
        self.seed(101, stamp="2026-09-28T15:59:59Z")
        self.seed(102, stamp="2026-09-28T16:00:00Z")
        self.seed(103, stamp="2026-09-30T15:59:59Z")
        self.seed(104)
        result = self.preview().json()
        self.assertEqual(result["summary"]["previous_total"], 2)
        self.assertEqual(result["summary"]["total"], 1)
        self.assertEqual(result["summary"]["change_percent"], -50.0)

    def test_review_is_from_review_status_not_ai_negation_or_object_count(self):
        for eid, status, description in ((101, "acknowledged", "沒有吸煙"), (102, "resolved", "沒有異常"),
                                          (103, "false_alarm", "有人吸煙"), (104, "pending", "確認有人吸煙")):
            self.seed(eid, review=status, description=description)
        result = self.preview().json()
        self.assertEqual(result["summary"]["total"], 4)
        self.assertEqual([result["summary"][k] for k in ("confirmed", "false_alarm", "pending")], [2, 1, 1])
        self.assertEqual([event["review"] for event in result["events"]], ["pending", "false_alarm", "confirmed", "confirmed"])
        self.assertEqual(self.preview(review_status="confirmed").json()["summary"]["total"], 2)
        self.assertEqual(self.preview(review_status="false_alarm").json()["summary"]["total"], 1)
        self.assertEqual(self.preview(review_status="pending").json()["summary"]["total"], 1)

    def test_multiple_types_are_deduplicated_and_filter_is_exact(self):
        self.seed(101, types=["吸煙", "吸煙", "未戴安全帽"])
        self.seed(102, types=["吸煙區異常"])
        result = self.preview().json()
        totals = {row["name"]: row["total"] for row in result["types"]}
        self.assertEqual(totals, {"吸煙": 1, "未戴安全帽": 1, "吸煙區異常": 1})
        self.assertEqual(result["total_events"], 2)
        self.assertEqual(result["events"][1]["types"], ["吸煙", "未戴安全帽"])
        self.assertEqual(self.preview(event_type="吸煙").json()["summary"]["total"], 1)

    def test_literal_sql_and_html_input_remains_literal_source(self):
        category = "' OR 1=1 -- <img src=x onerror=alert(1)>"
        description = "=HYPERLINK(\"http://example.invalid\") <script>alert(1)</script>"
        self.seed(101, types=[category], description=description)
        self.seed(102)
        result = self.preview(event_type=category).json()
        self.assertEqual(result["summary"]["total"], 1)
        self.assertEqual(result["events"][0]["description"], description)
        self.assertEqual(result["events"][0]["types"], [category])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)

    def test_wrong_tenant_foreign_key_never_leaks_device_point_or_snapshot(self):
        self.seed(101, sid=2, cid=2)
        self.snapshot(101, 201, tid=2)
        result = self.preview().json()
        self.assertNotIn("secret", str(result))
        self.assertEqual(result["events"][0]["device"], "裝置 #2")
        self.assertEqual(result["events"][0]["point"], "Original point")
        self.assertFalse(result["events"][0]["has_snapshot"])

    def test_invalid_dates_ids_json_and_filter_types_have_explicit_errors(self):
        for filters in ({"start_date": "2026-02-30"}, {"end_date": "2026-09-30"},
                        {"start_date": "2025-01-01"}, {"time_basis": "danger"},
                        {"review_status": "resolved"}, {"include_images": "true"},
                        {"ai_server_id": True}, {"camera_id": "1;drop table events"},
                        {"tenant_id": 10 ** 30}, {"event_type": ["吸煙"]},
                        {"start_date": "0001-01-02", "end_date": "0001-01-02"}, {"unknown": 1}):
            response = self.preview(**filters)
            self.assertEqual(response.status_code, 400, (filters, response.text))
        self.assertEqual(self.req("POST", "/preview", content="{oops").status_code, 400)
        self.assertEqual(self.req("POST", "/preview", json=[]).status_code, 400)
        self.assertEqual(self.req("POST", "/preview", content=b" " * 8193).status_code, 400)

    def test_export_limit_is_not_silent_truncation_and_does_not_limit_previous_total(self):
        self.cfg["reports"]["max_export_events"] = 2
        for eid in (101, 102, 103):
            self.seed(eid)
        response = self.preview()
        self.assertEqual(response.status_code, 400)
        self.assertIn("2 筆", response.text)
        self.conn.execute("UPDATE events SET created_at='2026-09-29T00:00:00Z'")
        self.conn.commit()
        self.seed(104)
        result = self.preview().json()
        self.assertEqual(result["summary"]["total"], 1)
        self.assertEqual(result["summary"]["previous_total"], 3)

    def test_image_limit_can_be_resolved_by_disabling_images(self):
        self.cfg["reports"]["max_images"] = 1
        self.seed(101)
        self.seed(102)
        self.snapshot(101, 201)
        self.snapshot(102, 202)
        self.assertEqual(self.preview().status_code, 400)
        self.assertEqual(self.preview(include_images=False).json()["summary"]["total"], 2)

    def test_preview_does_not_change_events_payload_media_or_review(self):
        self.seed(101, review="resolved")
        self.snapshot(101, 201)
        before_event = dict(self.conn.execute("SELECT * FROM events WHERE id=101").fetchone())
        before_media = dict(self.conn.execute("SELECT * FROM event_media WHERE id=201").fetchone())
        for basis in ("recorded", "event"):
            self.assertEqual(self.preview(time_basis=basis).status_code, 200)
        self.assertEqual(dict(self.conn.execute("SELECT * FROM events WHERE id=101").fetchone()), before_event)
        self.assertEqual(dict(self.conn.execute("SELECT * FROM event_media WHERE id=201").fetchone()), before_media)

    def test_job_history_details_and_download_cannot_cross_tenants(self):
        own = self.create()
        for suffix in ("/" + own["id"], "/" + own["id"] + "/download"):
            self.assertEqual(self.req("GET", suffix, user=3).status_code, 404)
        self.assertEqual(self.req("GET", "?tenant_id=1", user=3).status_code, 404)
        self.assertEqual(self.req("GET", "?tenant_id=2", user=1).json(), {"jobs": []})
        self.assertEqual(self.req("GET", "/" + own["id"] + "/download").status_code, 409)
        history = self.req("GET").json()["jobs"]
        self.assertEqual([job["id"] for job in history], [own["id"]])

    def test_queue_and_user_bounds_are_atomic_and_explicit(self):
        for _ in range(3):
            self.create()
        response = self.req("POST", json=self.base)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM report_jobs").fetchone()[0], 3)
        with patch.object(reports, "MAX_QUEUE", 3):
            self.assertEqual(self.req("POST", user=4, json=self.base).status_code, 429)
        self.conn.execute("UPDATE report_jobs SET status='failed'")
        self.conn.commit()
        with patch.object(reports, "MAX_JOBS", 3):
            self.assertEqual(self.req("POST", user=4, json=self.base).status_code, 429)

    def test_worker_reads_current_rows_exports_atomically_and_preserves_original(self):
        self.seed(101, types=["吸煙"], review="acknowledged")
        self.snapshot(101, 201)
        source = dict(self.conn.execute("SELECT * FROM events WHERE id=101").fetchone())
        job = self.create()
        self.seed(102, review="false_alarm")
        captured = {}
        def writer(path, context, events, snapshots, **kwargs):
            captured.update(context=context, events=events, snapshots=snapshots)
            self.assertTrue(path.endswith(".part.xlsx"))
            self.fake_writer(path, context, events, snapshots, **kwargs)
        with patch("app.report_workbook.write_report", side_effect=writer):
            reports.start(self.cfg)
            row = self.wait_job(job["id"])
            reports.stop()
        self.assertEqual(row["status"], "ready", row["error"])
        self.assertEqual(row["completed"], 2)
        self.assertEqual(captured["context"]["summary"]["total"], 2)
        self.assertEqual([event["id"] for event in captured["events"]], [102, 101])
        self.assertEqual(set(captured["snapshots"]), {101})
        self.assertEqual(dict(self.conn.execute("SELECT * FROM events WHERE id=101").fetchone()), source)
        response = self.req("GET", "/" + job["id"] + "/download")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"PK-test-workbook")
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertFalse(reports._job_path(1, job["id"], temporary=True).exists())

    def test_snapshot_file_scope_mime_and_missing_file_are_not_fallbacks(self):
        for eid in (101, 102, 103, 104, 105):
            self.seed(eid)
        self.snapshot(101, 201)
        self.snapshot(102, 202, key="t2/private.png")
        self.snapshot(103, 203, key="../../outside.png", exists=False)
        self.snapshot(104, 204, exists=False)
        self.snapshot(105, 205, mime="image/jpeg")  # actual signature is PNG
        filters, tenant = reports.filters_for({"tenant_id": 1, "is_super": False}, self.base)
        _, events = reports.build_preview(filters, tenant)
        snapshots = reports._snapshots(1, events)
        self.assertEqual(set(snapshots), {101})
        self.assertEqual(snapshots[101]["mime"], "image/png")

    def test_restart_recovers_processing_and_cleans_only_matching_temp(self):
        job = self.create()
        self.conn.execute("UPDATE report_jobs SET status='processing',phase='writing',completed=5 WHERE id=?", (job["id"],))
        self.conn.commit()
        path = reports._job_path(1, job["id"], temporary=True)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"unfinished")
        writing = Path(str(path) + ".writing")
        writing.write_bytes(b"unfinished ZIP")
        unrelated = path.parent / ".unrelated.part.xlsx"
        unrelated.write_bytes(b"leave this file alone")
        reports.init(self.cfg)
        self.assertEqual(self.row(job["id"])["status"], "queued")
        self.assertEqual(self.row(job["id"])["completed"], 0)
        self.assertFalse(path.exists())
        self.assertFalse(writing.exists())
        self.assertTrue(unrelated.exists())

    def test_expiry_removes_only_owned_output_and_expired_download_is_gone(self):
        job = self.create()
        path = reports._job_path(1, job["id"])
        path.parent.mkdir(parents=True)
        path.write_bytes(b"old report")
        unrelated = path.parent / "unrelated.xlsx"
        unrelated.write_bytes(b"do not remove")
        self.conn.execute("UPDATE report_jobs SET status='ready',file_size=?,expires_at='2026-01-01T00:00:00Z' WHERE id=?",
                          (path.stat().st_size, job["id"]))
        self.conn.commit()
        # Keep expiry newer than the historical-row prune window.
        from datetime import datetime, timedelta, timezone
        expires = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        self.conn.execute("UPDATE report_jobs SET expires_at=? WHERE id=?", (expires, job["id"]))
        self.conn.commit()
        reports.cleanup()
        self.assertEqual(self.row(job["id"])["status"], "expired")
        self.assertFalse(path.exists())
        self.assertTrue(unrelated.exists())
        self.assertEqual(self.req("GET", "/" + job["id"] + "/download").status_code, 410)

    def test_unsafe_identity_or_redirected_path_never_leaves_report_root(self):
        for job_id in ("../other", "g" * 32, "a" * 31, "a" * 33):
            with self.assertRaises(ValueError):
                reports._job_path(1, job_id)
        job = self.create()
        tenant_dir = reports._root() / "t1"
        tenant_dir.parent.mkdir(parents=True)
        outside = self.root / "outside"
        outside.mkdir()
        try:
            tenant_dir.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("OS does not permit synthetic symlinks")
        untouched = outside / (job["id"] + ".xlsx")
        untouched.write_bytes(b"outside")
        with self.assertRaises(ValueError):
            reports._job_path(1, job["id"])
        reports._remove_output(self.row(job["id"]))
        self.assertEqual(untouched.read_bytes(), b"outside")

    def test_missing_ready_file_is_a_clear_gone_error(self):
        job = self.create()
        self.conn.execute("UPDATE report_jobs SET status='ready',file_size=10 WHERE id=?", (job["id"],))
        self.conn.commit()
        self.assertEqual(self.req("GET", "/" + job["id"] + "/download").status_code, 410)

    def test_worker_error_is_safe_and_partial_output_is_removed(self):
        job = self.create()
        def writer(path, *args, **kwargs):
            Path(path).write_bytes(b"partial")
            Path(path + ".writing").write_bytes(b"unfinished ZIP")
            raise RuntimeError("Private source secret should not be returned")
        with patch("app.report_workbook.write_report", side_effect=writer):
            reports.start(self.cfg)
            row = self.wait_job(job["id"])
            reports.stop()
        self.assertEqual(row["status"], "failed")
        self.assertNotIn("secret", row["error"])
        self.assertFalse(reports._job_path(1, job["id"], temporary=True).exists())
        self.assertFalse(Path(str(reports._job_path(1, job["id"], temporary=True)) + ".writing").exists())
        self.assertFalse(reports._job_path(1, job["id"]).exists())

    def test_stop_cooperates_with_writer_and_leaves_job_queued_for_restart(self):
        job = self.create()
        started = threading.Event()
        def writer(path, context, events, snapshots, progress=None, **kwargs):
            Path(path).write_bytes(b"partial")
            started.set()
            reports._stop.wait(3)
            progress(0, 0)
        with patch("app.report_workbook.write_report", side_effect=writer):
            reports.start(self.cfg)
            self.assertTrue(started.wait(3))
            reports.stop()
        self.assertEqual(self.row(job["id"])["status"], "queued")
        self.assertFalse(reports._job_path(1, job["id"], temporary=True).exists())

    def test_worker_rechecks_limits_and_removed_scope_before_export(self):
        self.seed(101)
        job = self.create()
        self.cfg["reports"]["max_export_events"] = 1
        self.seed(102)
        with patch("app.report_workbook.write_report", side_effect=self.fake_writer) as writer:
            reports.start(self.cfg)
            row = self.wait_job(job["id"])
            reports.stop()
        self.assertEqual(row["status"], "failed")
        self.assertIn("1 筆", row["error"])
        writer.assert_not_called()

    def test_real_excel_worker_and_download_preserve_literal_source_and_embed_image(self):
        category = "=DANGEROUS_LITERAL()"
        description = '=HYPERLINK("https://example.invalid") <script>literal</script>'
        self.seed(101, types=[category], review="acknowledged", description=description)
        self.snapshot(101, 201)
        snapshot_path = Path(self.cfg["storage"]["media_dir"]) / "t1/s1/fixture-201.png"
        def png_chunk(kind, data):
            return (struct.pack(">I", len(data)) + kind + data +
                    struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
        png = (b"\x89PNG\r\n\x1a\n" +
               png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)) +
               png_chunk(b"IDAT", zlib.compress(b"\x00\x00\xdc\xff\xff")) +
               png_chunk(b"IEND", b""))
        snapshot_path.write_bytes(png)
        before = dict(self.conn.execute("SELECT * FROM events WHERE id=101").fetchone())
        job = self.create()
        reports.start(self.cfg)
        row = self.wait_job(job["id"])
        reports.stop()
        self.assertEqual(row["status"], "ready", row["error"])
        response = self.req("GET", "/" + job["id"] + "/download")
        self.assertEqual(response.status_code, 200)
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertIsNone(archive.testzip())
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            self.assertEqual([sheet.get("name") for sheet in workbook.findall("s:sheets/s:sheet", ns)], ["報表總覽", "事件詳細記錄"])
            detail = ET.fromstring(archive.read("xl/worksheets/sheet2.xml"))
            cells = {cell.get("r"): cell for cell in detail.findall(".//s:c", ns)}
            self.assertEqual(cells["I9"].get("t"), "inlineStr")
            self.assertEqual(cells["I9"].find("s:is/s:t", ns).text, description)
            self.assertIsNone(cells["I9"].find("s:f", ns))
            self.assertEqual(cells["E9"].find("s:is/s:t", ns).text, category)
            self.assertEqual(cells["F9"].find("s:is/s:t", ns).text, "已確認")
            self.assertEqual(cells["G9"].find("s:v", ns).text, "1")
            self.assertEqual(archive.read("xl/media/image1.png"), png)
        self.assertEqual(dict(self.conn.execute("SELECT * FROM events WHERE id=101").fetchone()), before)
        self.assertEqual(snapshot_path.read_bytes(), png)

    def test_timeout_is_cooperative_and_returns_an_actionable_safe_message(self):
        job = self.create()
        with patch.object(reports, "_timeout", return_value=0), patch("app.report_workbook.write_report", side_effect=self.fake_writer) as writer:
            reports.start(self.cfg)
            row = self.wait_job(job["id"])
            reports.stop()
        self.assertEqual(row["status"], "failed")
        self.assertIn("逾時", row["error"])
        writer.assert_not_called()

    def test_same_named_devices_and_points_remain_distinct_in_point_statistics(self):
        self.conn.execute("UPDATE ai_servers SET name='Same device' WHERE tenant_id=1")
        self.conn.execute("UPDATE cameras SET display_name='Same point' WHERE tenant_id=1")
        self.conn.commit()
        self.seed(101, sid=1, cid=1, review="pending")
        self.seed(102, sid=3, cid=3, review="resolved")
        result = self.preview().json()
        self.assertEqual(len(result["points"]), 2)
        points = {item["ai_server_id"]: item for item in result["points"]}
        self.assertEqual((points[1]["count"], points[1]["pending"]), (1, 1))
        self.assertEqual((points[3]["count"], points[3]["pending"]), (1, 0))
        self.assertEqual(points[1]["device"], points[3]["device"])
        self.assertEqual(points[1]["point"], points[3]["point"])

    def test_detail_is_newest_first_by_actual_instant_and_preserves_vid_leading_zeroes(self):
        self.seed(101, stamp="2026-10-01T00:00:00Z")
        self.seed(102, stamp="2026-10-01T00:00:00.001Z")
        self.seed(103, stamp="2026-10-01T08:00:01+08:00")
        self.seed(104, stamp="2026-10-01T00:00:01.000Z")
        self.conn.execute("UPDATE events SET camera_id=NULL,camera_name='',source_vid='0021' WHERE id=104")
        self.conn.commit()
        result = self.preview().json()
        self.assertEqual([event["id"] for event in result["events"]], [104, 103, 102, 101])
        event = result["events"][0]
        self.assertEqual(event["source_vid"], "0021")
        self.assertEqual(event["point"], "0021")


    def english_cache(self, eid, types, description):
        from app import event_translation as mt
        mt.init()
        row = self.conn.execute('SELECT * FROM events WHERE id=?', (eid,)).fetchone()
        self.conn.execute("INSERT OR REPLACE INTO event_english_cache(tenant_id,event_id,source_hash,status,english_json,updated_at) VALUES(?,?,?,'ready',?,?)",
                          (row['tenant_id'], eid, mt._source(row)[1], json.dumps({'event_types': types, 'description': description}), db.now_iso()))
        self.conn.commit()

    def build_sync(self, job):
        reports._stop.clear()
        self.conn.execute("UPDATE report_jobs SET status='processing' WHERE id=?", (job['id'],))
        self.conn.commit()
        reports._build(self.row(job['id']))
        return self.row(job['id'])

    def test_report_language_validation_and_legacy_default(self):
        for language in ('zh', 'zh-HK', 'zh-Hant', 'en'):
            result = self.preview(language=language)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()['export_language'], 'en' if language == 'en' else 'zh-Hant')
        for language in (None, [], {}, 7, 'fr', 'EN'):
            self.assertEqual(self.preview(language=language).status_code, 400)
        self.assertEqual(self.preview().json()['export_language'], 'zh-Hant')

    def test_real_english_export_has_english_sheets_formulas_and_filename(self):
        self.seed(101, types=['吸煙'], review='resolved', description='A person is smoking.')
        source = dict(self.conn.execute('SELECT * FROM events WHERE id=101').fetchone())
        job = self.create(language='en', include_images=False)
        row = self.build_sync(job)
        self.assertEqual(row['status'], 'ready', row['error'])
        response = self.req('GET', '/' + job['id'] + '/download')
        self.assertIn('_en.xlsx', response.headers['content-disposition'])
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            workbook = archive.read('xl/workbook.xml').decode()
            detail = archive.read('xl/worksheets/sheet2.xml').decode()
            overview = archive.read('xl/worksheets/sheet1.xml').decode()
            self.assertIn('Report Overview', workbook)
            self.assertIn('Event Details', workbook)
            self.assertIn('Smoking', detail)
            self.assertIn('A person is smoking.', detail)
            self.assertIn('Confirmed', detail)
            self.assertIn("'Event Details'!", overview)
            self.assertNotIn('事件詳細記錄', overview)
        self.assertEqual(dict(self.conn.execute('SELECT * FROM events WHERE id=101').fetchone()), source)

    def test_cached_custom_type_and_description_are_used_without_new_model_call(self):
        self.seed(101, types=['自訂警報'], description='有人靠近大門。')
        self.english_cache(101, ['Custom alert'], 'A person approaches the gate.')
        job = self.create(language='en')
        with patch.object(reports.event_translation, 'request', side_effect=AssertionError('Already translated')):
            row = self.build_sync(job)
        self.assertEqual(row['status'], 'ready', row['error'])
        with zipfile.ZipFile(reports._job_path(1, job['id'])) as archive:
            text = archive.read('xl/worksheets/sheet1.xml') + archive.read('xl/worksheets/sheet2.xml')
            self.assertIn(b'Custom alert', text)
            self.assertIn(b'A person approaches the gate.', text)
            self.assertNotIn('自訂警報'.encode(), text)
            self.assertNotIn('有人靠近大門'.encode(), text)

    def test_english_preview_never_enqueues_and_unavailable_translation_fails_closed(self):
        self.seed(101, description='有人吸煙。')
        with patch.object(reports.event_translation, 'request') as request:
            preview = self.preview(language='en').json()
            self.assertIsNone(preview['events'][0]['description_en'])
            request.assert_not_called()
        job = self.create(language='en')
        with patch.object(reports.event_translation, 'request', return_value={'status': 'unavailable'}), patch('app.report_workbook.write_report') as writer:
            row = self.build_sync(job)
            writer.assert_not_called()
        self.assertEqual(row['status'], 'failed')
        self.assertIn('翻譯', row['error'])
        self.assertFalse(reports._job_path(1, job['id']).exists())

    def test_export_waits_for_translation_and_uses_fixed_job_language(self):
        self.seed(101, description='有人吸煙。')
        job = self.create(language='en', include_images=False)
        requests = []
        def translation(conn, row):
            requests.append(row['id'])
            if len(requests) == 1:
                return {'status': 'pending'}
            return {'status': 'ready', 'event_types': ['Smoking'], 'description': 'A person is smoking.'}
        with patch.object(reports.event_translation, 'request', side_effect=translation):
            row = self.build_sync(job)
        self.assertEqual(requests, [101, 101])
        self.assertEqual(row['status'], 'ready', row['error'])
        self.assertEqual(json.loads(row['filters'])['language'], 'en')

    def test_source_change_during_translation_prevents_mixed_export(self):
        self.seed(101, description='有人吸煙。')
        job = self.create(language='en')
        def change(conn, row):
            conn.execute("UPDATE events SET description='Changed after query' WHERE id=101")
            conn.commit()
            return {'status': 'pending'}
        with patch.object(reports.event_translation, 'request', side_effect=change):
            row = self.build_sync(job)
        self.assertEqual(row['status'], 'failed')
        self.assertIn('內容已變更', row['error'])

    def test_minimax_saved_english_is_reused_without_new_cloud_analysis(self):
        self.seed(101, description='中文原文')
        analysis = {'status': 'ready', 'zh': '中文分析', 'en': 'A person is smoking.'}
        with patch.object(reports.minimax, 'brief', return_value=analysis), patch.object(reports.event_translation, 'request', side_effect=AssertionError('Not needed')):
            job = self.create(language='en')
            row = self.build_sync(job)
        self.assertEqual(row['status'], 'ready', row['error'])
        with zipfile.ZipFile(reports._job_path(1, job['id'])) as archive:
            self.assertIn(b'A person is smoking.', archive.read('xl/worksheets/sheet2.xml'))

    def test_english_scope_is_authorized_before_translation_reads(self):
        self.seed(201, tid=2, description='Secret tenant description')
        with patch.object(reports.event_translation, 'brief', side_effect=AssertionError('Forbidden read')):
            self.assertEqual(self.preview(tenant_id=2, language='en').status_code, 404)
            self.assertEqual(self.preview(camera_id=2, language='en').status_code, 404)

    def test_legacy_ready_chinese_report_is_unchanged_after_english_export(self):
        self.seed(101, description='A person is smoking.')
        old = self.create()
        self.assertEqual(self.build_sync(old)['status'], 'ready')
        before = reports._job_path(1, old['id']).read_bytes()
        self.assertEqual(self.build_sync(self.create(language='en'))['status'], 'ready')
        self.assertEqual(reports._job_path(1, old['id']).read_bytes(), before)
        self.assertIn('_zh.xlsx', self.req('GET', '/' + old['id'] + '/download').headers['content-disposition'])

if __name__ == "__main__":
    unittest.main()
