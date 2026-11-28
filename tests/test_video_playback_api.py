"""Offline media-playback API permission and transport regressions.

Run from the project root with requirements.txt and httpx installed:
  python -m unittest discover -s tests -p test_video_playback_api.py -v

The conversion worker is mocked here; its real FFmpeg regressions live in
test_video_playback.py. No user's database, credentials or live server is used.
"""
import copy
import hashlib
import importlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from app import config, db, media


class VideoPlaybackAPITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Avoid opening the application's real log file during module import.
        with patch.object(config, "get_config", return_value=copy.deepcopy(config.DEFAULTS)), \
                patch.object(logging, "FileHandler", return_value=logging.NullHandler()):
            cls.main = importlib.import_module("app.main")
        cls.vp = importlib.import_module("app.video_playback")

    def setUp(self):
        self.vp.stop()
        self.old = db._local, db._db_path, self.main.cfg
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db._local = threading.local()
        db.init(str(self.root / "playback.db"))
        self.conn = db.get()
        self.connections = [self.conn]
        self.lock = threading.Lock()
        get = db.get

        def tracked_get():
            conn = get()
            with self.lock:
                if conn not in self.connections:
                    self.connections.append(conn)
            return conn

        self.get_patch = patch.object(db, "get", side_effect=tracked_get)
        self.get_patch.start()
        self.cfg = copy.deepcopy(config.DEFAULTS)
        self.cfg["security"]["session_secret"] = "fixture-only-playback-signature-key"
        self.cfg["storage"]["media_dir"] = str(self.root / "media")
        self.cfg["video_playback"] = {**self.cfg.get("video_playback", {}), "enabled": True}
        self.main.cfg = self.cfg
        self.vp.init()
        stamp = db.now_iso()
        self.conn.execute("INSERT INTO tenants(id,code,name,created_at) VALUES(2,'playback-other','Other',?)", (stamp,))
        for tid in (1, 2):
            self.conn.execute("INSERT INTO ai_servers(id,tenant_id,name,device_key,created_at) VALUES(?,?,?,?,?)",
                              (tid, tid, "Fixture", "playback-device-" + str(tid), stamp))
        for uid, tid, role in ((2, 1, "viewer"), (3, 2, "viewer"), (4, 1, "customer_admin")):
            self.conn.execute("INSERT INTO users(id,tenant_id,username,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
                              (uid, tid, "playback-user-" + str(uid), "unused", role, stamp))
        for uid in (1, 2, 3, 4):
            self.conn.execute("INSERT INTO sessions(id,user_id,created_at,expires_at) VALUES(?,?,?,'2099-01-01T00:00:00Z')",
                              ("playback-session-" + str(uid), uid, stamp))
        self.original = b"original-hevc-fixture-do-not-replace" * 64
        self.compatible = b"compatible-h264-transport-fixture" * 64
        self.seed(101, 201, 1)
        self.seed(102, 202, 2)
        self.client = TestClient(self.main.app)

    def tearDown(self):
        self.client.close()
        self.vp.stop()
        self.get_patch.stop()
        for conn in self.connections:
            conn.close()
        db._local, db._db_path, self.main.cfg = self.old
        self.tmp.cleanup()

    def seed(self, eid, mid, tid, media_type="video", status="stored"):
        stamp = db.now_iso()
        self.conn.execute("INSERT INTO events(id,tenant_id,ai_server_id,source_uuid,event_types,description,"
                          "video_status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (eid, tid, tid, "video-event-" + str(eid), '["吸煙"]', "原始事件描述", "ready", stamp, stamp))
        key = "t%d/original-%d.mp4" % (tid, mid)
        original = Path(media.abs_path(self.cfg["storage"]["media_dir"], key))
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(self.original)
        self.conn.execute("INSERT INTO event_media(id,tenant_id,event_id,ai_server_id,media_type,storage_key,"
                          "mime_type,file_size,checksum,upload_status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (mid, tid, eid, tid, media_type, key, "video/mp4", len(self.original),
                           hashlib.sha256(self.original).hexdigest(), status, stamp))
        self.conn.commit()

    def req(self, method, path, user=2, **kwargs):
        self.client.cookies.clear()
        if user:
            self.client.cookies.set("aiep_session", "playback-session-" + str(user))
        return self.client.request(method, path, **kwargs)

    def signed(self, mid=201, tid=1, ttl=900):
        expires, signature = media.sign_media(self.cfg["security"]["session_secret"], mid, tid, ttl)
        return "?t=%d&e=%d&s=%s" % (tid, expires, signature)

    def state(self, status="pending", reason=None, retry=2):
        return {"media_id": 201, "status": status, "reason": reason, "retry_after_seconds": retry}

    def ready_file(self):
        path = self.root / "media" / "playback" / "t1" / "compatible-201.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.compatible)
        return str(path)

    def cached_file(self, mid=201, tid=1, key=None, status="ready"):
        row = self.conn.execute("SELECT * FROM event_media WHERE id=?", (mid,)).fetchone()
        digest = self.vp.fingerprint(row)
        key = key or "t%d/playback/%d-%s.mp4" % (tid, mid, digest)
        if ".." not in key:
            target = self.root / "media" / key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.compatible)
        self.conn.execute("INSERT OR REPLACE INTO event_video_playback"
                          "(media_id,tenant_id,source_key,status,storage_key,file_size,updated_at) VALUES(?,?,?,?,?,?,?)",
                          (mid, tid, digest, status, key, len(self.compatible), db.now_iso()))
        self.conn.commit()
        return self.root / "media" / key

    def test_authentication_precedes_conversion_requests(self):
        with patch.object(self.vp, "request", return_value=self.state()) as worker:
            for suffix in ("", self.signed(tid=2), self.signed()[:-1] + "x", self.signed(ttl=-60)):
                response = self.req("GET", "/api/v1/media/201/playback" + suffix, user=None)
                self.assertEqual(response.status_code, 401, response.text)
            worker.assert_not_called()

    def test_cross_tenant_cookie_is_blocked_on_every_media_route(self):
        with patch.object(self.vp, "request", return_value=self.state()) as worker:
            for method, path in (("GET", "/api/v1/media/202/playback"),
                                 ("POST", "/api/v1/media/202/playback"),
                                 ("GET", "/media/202/play"), ("HEAD", "/media/202/play"),
                                 ("GET", "/video/202"), ("GET", "/media/202?download=1")):
                response = self.req(method, path, json={"retry_failed": True} if method == "POST" else None)
                self.assertEqual(response.status_code, 404, path)
            worker.assert_not_called()

    def test_valid_signed_url_works_without_cookie_and_invalid_signature_uses_valid_cookie(self):
        with patch.object(self.vp, "request", return_value=self.state()) as worker:
            self.assertEqual(self.req("GET", "/api/v1/media/201/playback" + self.signed(), user=None).status_code, 200)
            # Expiry/tampering cannot grant access; an independently valid own-
            # tenant login may still authenticate, as with the original route.
            for suffix in (self.signed(ttl=-60), self.signed()[:-1] + "x"):
                self.assertEqual(self.req("GET", "/api/v1/media/201/playback" + suffix).status_code, 200)
            self.assertEqual(worker.call_count, 3)

    def test_signed_pending_response_preserves_signature_on_followup_urls(self):
        suffix = self.signed()
        with patch.object(self.vp, "request", return_value=self.state()):
            response = self.req("GET", "/api/v1/media/201/playback" + suffix, user=None)
        body = response.json()
        self.assertEqual(body["status"], "pending")
        self.assertFalse(body.get("playback_url"))
        for name, prefix in (("original_url", "/media/201"), ("viewer_url", "/video/201")):
            parsed = urlsplit(body[name])
            self.assertEqual(parsed.path, prefix)
            params = parse_qs(parsed.query)
            self.assertEqual(params["t"], ["1"])
            self.assertTrue(media.verify_media_sig(self.cfg["security"]["session_secret"], 201, 1,
                                                   int(params["e"][0]), params["s"][0]))

    def test_ready_response_uses_compatible_route_and_retains_original_download(self):
        with patch.object(self.vp, "request", return_value=self.state("ready", retry=0)):
            response = self.req("GET", "/api/v1/media/201/playback")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(urlsplit(body["playback_url"]).path, "/media/201/play")
        self.assertEqual(urlsplit(body["original_url"]).path, "/media/201")
        # original_url remains the source resource; the UI explicitly appends
        # download=1 when offering its original-file download action.
        self.assertNotEqual(body["playback_url"], body["original_url"])
        self.assertNotIn(str(self.root), response.text)

    def test_retry_flag_is_explicit_and_worker_cooldown_is_preserved(self):
        with patch.object(self.vp, "request", return_value=self.state("failed", "conversion_failed", 299)) as worker:
            response = self.req("POST", "/api/v1/media/201/playback", json={"retry_failed": True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["retry_after_seconds"], 299)
        self.assertTrue(worker.call_args.kwargs.get("retry_failed") is True)
        with patch.object(self.vp, "request", return_value=self.state()) as worker:
            response = self.req("POST", "/api/v1/media/201/playback", json={"retry_failed": False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(worker.call_args.kwargs.get("retry_failed", False))

    def test_retry_rejects_malformed_or_non_boolean_body(self):
        with patch.object(self.vp, "request") as worker:
            for payload in ("not-json", "[]", '{"retry_failed":"true"}', "x" * 65537):
                response = self.req("POST", "/api/v1/media/201/playback", content=payload)
                self.assertIn(response.status_code, (400, 413, 422), response.text)
            worker.assert_not_called()

    def test_snapshot_unstored_and_missing_files_never_enqueue(self):
        with patch.object(self.vp, "request") as worker:
            for updates in ({"media_type": "snapshot"}, {"upload_status": "rejected"}):
                self.conn.execute("UPDATE event_media SET media_type='video',upload_status='stored',"
                                  "storage_key='t1/original-201.mp4' WHERE id=201")
                fields = ",".join(key + "=?" for key in updates)
                self.conn.execute("UPDATE event_media SET " + fields + " WHERE id=201", tuple(updates.values()))
                self.conn.commit()
                response = self.req("GET", "/api/v1/media/201/playback")
                self.assertIn(response.status_code, (404, 400), response.text)
            worker.assert_not_called()
        self.conn.execute("UPDATE event_media SET media_type='video',upload_status='stored',"
                          "storage_key='t1/no-such-file.mp4' WHERE id=201")
        self.conn.commit()
        # The status endpoint may explain a missing file as an unavailable
        # result rather than a transport 404; either way no conversion is queued.
        with patch.object(self.vp, "_options", return_value=({"root": self.root / "media"}, None)):
            response = self.req("GET", "/api/v1/media/201/playback")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "unavailable")
        self.assertEqual(response.json()["reason"], "source_missing")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_video_playback").fetchone()[0], 0)

    def test_original_download_is_original_bytes_and_attachment(self):
        response = self.req("GET", "/media/201?download=1")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, self.original)
        self.assertIn("attachment", response.headers.get("content-disposition", ""))

    def test_pending_play_route_does_not_serve_the_original(self):
        with patch.object(self.vp, "ready_path", return_value=None):
            response = self.req("GET", "/media/201/play")
        self.assertIn(response.status_code, (404, 409, 425))
        self.assertNotEqual(response.content, self.original)

    def test_compatible_video_range_suffix_head_and_unsatisfiable_range(self):
        with patch.object(self.vp, "ready_path", return_value=self.ready_file()):
            first = self.req("GET", "/media/201/play", headers={"Range": "bytes=0-15"})
            self.assertEqual(first.status_code, 206, first.text)
            self.assertEqual(first.content, self.compatible[:16])
            self.assertEqual(first.headers["content-range"], "bytes 0-15/%d" % len(self.compatible))
            tail = self.req("GET", "/media/201/play", headers={"Range": "bytes=-19"})
            self.assertEqual(tail.status_code, 206)
            self.assertEqual(tail.content, self.compatible[-19:])
            head = self.req("HEAD", "/media/201/play")
            self.assertEqual(head.status_code, 200)
            self.assertEqual(head.content, b"")
            self.assertEqual(int(head.headers["content-length"]), len(self.compatible))
            bad = self.req("GET", "/media/201/play", headers={"Range": "bytes=999999-"})
            self.assertEqual(bad.status_code, 416)
            self.assertEqual(bad.headers["content-range"], "bytes */%d" % len(self.compatible))

    def test_corrupt_cache_path_and_wrong_tenant_never_serve_derivative(self):
        outside = self.root / "private.txt"
        outside.write_bytes(b"OUTSIDE-PRIVATE-CONTENT")
        for key in ("../private.txt", "t2/playback/another-tenant.mp4", "t1/arbitrary-file.mp4"):
            with self.subTest(key=key):
                self.cached_file(key=key)
                response = self.req("GET", "/media/201/play")
                self.assertEqual(response.status_code, 409)
                self.assertNotIn(outside.read_bytes(), response.content)
        self.cached_file(tid=2)
        self.assertEqual(self.req("GET", "/media/201/play").status_code, 409)

    def test_changed_source_identity_invalidates_ready_derivative(self):
        self.cached_file()
        ready = self.req("GET", "/media/201/play")
        self.assertEqual(ready.status_code, 200, ready.text)
        self.assertEqual(ready.content, self.compatible)
        self.conn.execute("UPDATE event_media SET checksum='changed-source' WHERE id=201")
        self.conn.commit()
        self.assertEqual(self.req("GET", "/media/201/play").status_code, 409)

    def test_missing_derivative_does_not_fallback_to_original(self):
        cached = self.cached_file()
        cached.unlink()
        response = self.req("GET", "/media/201/play")
        self.assertEqual(response.status_code, 409)
        self.assertNotEqual(response.content, self.original)

    def test_delete_removes_original_derivative_and_job_for_authorized_event_only(self):
        first = self.cached_file()
        other = self.cached_file(202, 2)
        response = self.req("DELETE", "/api/v1/events/101", user=4)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(first.exists())
        self.assertFalse((self.root / "media" / "t1/original-201.mp4").exists())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_video_playback WHERE media_id=201").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_media WHERE id=201").fetchone()[0], 0)
        self.assertTrue(other.exists())
        self.assertEqual(self.req("GET", "/api/v1/events/102", user=4).status_code, 404)
        self.assertEqual(self.req("GET", "/media/201/play").status_code, 404)

    def test_delete_cannot_remove_a_path_outside_the_media_directory(self):
        outside = self.root / "private.txt"
        outside.write_bytes(b"PRIVATE-OUTSIDE-MEDIA")
        self.cached_file(key="t1/playback/../../../private.txt")
        response = self.req("DELETE", "/api/v1/events/101", user=4)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(outside.read_bytes(), b"PRIVATE-OUTSIDE-MEDIA")

    def test_device_purge_cleans_playback_after_confirmation_and_preserves_other_tenant(self):
        first = self.cached_file()
        other = self.cached_file(202, 2)
        self.assertEqual(self.req("DELETE", "/api/v1/devices/2?purge=1", user=4).status_code, 404)
        self.assertTrue(other.exists())
        # The existing device confirmation flow must remain effective even
        # though playback copies now require extra cleanup after approval.
        preview = self.req("DELETE", "/api/v1/devices/1", user=4)
        self.assertEqual(preview.status_code, 409)
        self.assertTrue(first.exists())
        deleted = self.req("DELETE", "/api/v1/devices/1?purge=1", user=4)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertFalse(first.exists())
        self.assertFalse((self.root / "media" / "t1/original-201.mp4").exists())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_video_playback WHERE media_id=201").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_servers WHERE id=1").fetchone()[0], 0)
        self.assertTrue(other.exists())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_servers WHERE id=2").fetchone()[0], 1)

    def share_original(self):
        self.seed(103, 203, 1)
        self.conn.execute("UPDATE event_media SET storage_key='t1/original-201.mp4' WHERE id=203")
        self.conn.commit()

    def test_delete_preserves_shared_original_until_last_reference_is_removed(self):
        self.share_original()
        first = self.cached_file()
        shared = self.cached_file(203, 1)
        source = self.root / "media" / "t1/original-201.mp4"
        response = self.req("DELETE", "/api/v1/events/101", user=4)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(first.exists())
        self.assertTrue(source.exists())
        self.assertTrue(shared.exists())
        self.assertEqual(self.req("GET", "/media/203").content, self.original)
        self.assertEqual(self.req("DELETE", "/api/v1/events/103", user=4).status_code, 200)
        self.assertFalse(source.exists())
        self.assertFalse(shared.exists())

    def test_retention_removes_derivative_and_retires_source_without_touching_other_tenant(self):
        from app import reconciler
        first = self.cached_file()
        other = self.cached_file(202, 2)
        self.conn.execute("UPDATE tenants SET media_retention_days=1 WHERE id=1")
        self.conn.execute("UPDATE event_media SET created_at='2000-01-01T00:00:00Z' WHERE id=201")
        self.conn.commit()
        reconciler.purge_expired_media(self.cfg["storage"]["media_dir"], self.cfg)
        self.assertFalse(first.exists())
        self.assertFalse((self.root / "media" / "t1/original-201.mp4").exists())
        self.assertTrue(other.exists())
        row = self.conn.execute("SELECT * FROM event_media WHERE id=201").fetchone()
        self.assertEqual((row["upload_status"], row["storage_key"]), ("purged", ""))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_video_playback WHERE media_id=201").fetchone()[0], 0)
        self.assertEqual(self.req("GET", "/media/201/play").status_code, 404)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_logs WHERE action='media.purge'").fetchone()[0], 1)

    def test_retention_preserves_shared_original_with_a_current_reference(self):
        from app import reconciler
        self.share_original()
        first = self.cached_file()
        shared = self.cached_file(203, 1)
        self.conn.execute("UPDATE tenants SET media_retention_days=1 WHERE id=1")
        self.conn.execute("UPDATE event_media SET created_at='2000-01-01T00:00:00Z' WHERE id=201")
        self.conn.commit()
        reconciler.purge_expired_media(self.cfg["storage"]["media_dir"], self.cfg)
        self.assertFalse(first.exists())
        self.assertTrue(shared.exists())
        self.assertTrue((self.root / "media" / "t1/original-201.mp4").exists())
        self.assertEqual(self.req("GET", "/media/203").content, self.original)

    def test_deletion_cancels_conversion_before_cache_cleanup_under_promotion_lock(self):
        first = self.cached_file(status="processing")
        observations = []

        def cancel(ids):
            # A concurrently finishing converter must acquire this same lock
            # before file promotion. Deletion claims it before cancellation and
            # cleanup, so completion cannot race an orphan back onto disk.
            acquired = []
            def contender():
                got = db.write_lock.acquire(blocking=False)
                acquired.append(got)
                if got:
                    db.write_lock.release()
            thread = threading.Thread(target=contender)
            thread.start(); thread.join()
            observations.append((ids, acquired))

        with patch.object(self.vp, "cancel", side_effect=cancel):
            response = self.req("DELETE", "/api/v1/events/101", user=4)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(observations, [([201], [False])])
        self.assertFalse(first.exists())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_video_playback WHERE media_id=201").fetchone()[0], 0)

    @unittest.skipUnless(os.environ.get("VISIONCORE_REAL_VIDEO_TEST") == "1",
                         "Set VISIONCORE_REAL_VIDEO_TEST=1 to exercise actual FFmpeg and the 360 sample")
    def test_real_hevc_api_conversion_retains_original_and_serves_decodable_h264(self):
        project = Path(__file__).resolve().parents[1]
        tools = project / "tools" / "media-diagnostics" / "toolchain"
        original = Path(os.environ.get("VISIONCORE_REAL_VIDEO_SOURCE", "C:/Users/Sen/Downloads/360.mp4"))
        ffmpeg = os.environ.get("VISIONCORE_FFMPEG", str(tools / "ffmpeg.exe") if os.name == "nt" else shutil.which("ffmpeg"))
        ffprobe = os.environ.get("VISIONCORE_FFPROBE", str(tools / "ffprobe.exe") if os.name == "nt" else shutil.which("ffprobe"))
        self.assertTrue(original.is_file(), "Provide the actual HEVC fixture using VISIONCORE_REAL_VIDEO_SOURCE")
        self.cfg["video_playback"].update(ffmpeg_path=ffmpeg, ffprobe_path=ffprobe, timeout_seconds=180)
        original_hash = hashlib.sha256(original.read_bytes()).hexdigest()
        source = self.root / "media" / "t1/original-201.mp4"
        shutil.copyfile(original, source)
        self.conn.execute("UPDATE event_media SET file_size=?,checksum=? WHERE id=201", (source.stat().st_size, original_hash))
        self.conn.commit()
        self.vp._stop.clear()
        self.vp._cancel_active.clear()
        pending = self.req("GET", "/api/v1/media/201/playback" + self.signed(), user=None)
        self.assertEqual(pending.status_code, 200, pending.text)
        self.assertEqual(pending.json()["status"], "pending")
        with patch.object(self.vp.bus, "publish") as publish:
            self.assertTrue(self.vp.process_one(201, self.cfg))
        publish.assert_called_once_with("video.playback.ready", 1, {"event_id": 101, "media_id": 201})
        state = self.req("GET", "/api/v1/media/201/playback").json()
        self.assertEqual(state["status"], "ready", state)
        compatible = self.req("GET", state["playback_url"], user=None)
        self.assertEqual(compatible.status_code, 200)
        row = self.conn.execute("SELECT * FROM event_media WHERE id=201").fetchone()
        output = self.vp.ready_path(self.conn, row, self.cfg)
        self.assertNotEqual(output, str(source))
        info = json.loads(subprocess.run([ffprobe, "-v", "error", "-show_entries",
                                         "stream=codec_name,pix_fmt:format=duration", "-of", "json", output],
                                        capture_output=True, check=True, timeout=30).stdout)
        self.assertEqual(info["streams"][0]["codec_name"], "h264")
        self.assertEqual(info["streams"][0]["pix_fmt"], "yuv420p")
        self.assertAlmostEqual(float(info["format"]["duration"]), 15.03, delta=.1)
        decoded = subprocess.run([ffmpeg, "-v", "error", "-xerror", "-i", output, "-f", "null", "-"],
                                 capture_output=True, timeout=30)
        self.assertEqual(decoded.returncode, 0, "The complete output must decode")
        original_bytes = self.req("GET", "/media/201?download=1").content
        self.assertEqual(hashlib.sha256(original_bytes).hexdigest(), original_hash)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), original_hash)
        self.assertEqual(compatible.content, Path(output).read_bytes())
        # Explicit opt-in export lets the browser regression consume the exact
        # bytes returned by this API, rather than a separately transcoded copy.
        export = os.environ.get("VISIONCORE_REAL_VIDEO_OUTPUT")
        if export:
            destination = Path(export)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(compatible.content)

    def test_viewer_is_authenticated_and_has_no_inline_original_video(self):
        self.assertEqual(self.req("GET", "/video/201", user=None).status_code, 401)
        response = self.req("GET", "/video/201" + self.signed(), user=None)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertNotIn('src="/media/201', response.text)
        self.assertNotIn(self.original.decode(), response.text)

    def test_event_detail_retains_original_url_and_adds_playback_metadata(self):
        with patch.object(self.vp, "request", return_value=self.state("pending")):
            response = self.req("GET", "/api/v1/events/101")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["description"], "原始事件描述")
        video = body["media"][0]
        self.assertEqual(urlsplit(video["url"]).path, "/media/201")
        self.assertEqual(video["playback"]["status"], "pending")
        self.assertEqual(urlsplit(video["viewer_url"]).path, "/video/201")
        self.assertNotEqual(video.get("playback_url"), video["url"])


if __name__ == "__main__":
    unittest.main()
