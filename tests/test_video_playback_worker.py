"""Offline playback jobs; real HEVC regression is explicitly opt-in."""
import copy
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from app import db, video_playback as vp
from app.config import DEFAULTS


class VideoPlaybackWorkerTest(unittest.TestCase):
    def setUp(self):
        vp.stop()
        vp._stop.clear()
        vp._cancel_active.clear()
        self.old_local, self.old_db = db._local, db._db_path
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'media'
        self.root.mkdir()
        db._local = threading.local()
        db.init(str(Path(self.tmp.name) / 'test.db'))
        self.conn = db.get()
        vp.init()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg['storage']['media_dir'] = str(self.root)
        self.cfg['video_playback'] = {'enabled': True, 'ffmpeg_path': sys.executable,
                                     'ffprobe_path': sys.executable, 'threads': 2,
                                     'timeout_seconds': 30, 'retry_seconds': 300,
                                     'max_output_bytes': 314572800}
        self.source = self.root / 't1' / 'original.mp4'
        self.source.parent.mkdir()
        self.source.write_bytes(b'original-immutable-fixture')
        self.conn.execute("INSERT INTO event_media(id,tenant_id,ai_server_id,media_type,storage_key,"
                          "file_size,checksum,upload_status,created_at) VALUES(1,1,1,'video',?,?,?,?,?)",
                          ('t1/original.mp4', self.source.stat().st_size,
                           hashlib.sha256(self.source.read_bytes()).hexdigest(), 'stored', db.now_iso()))
        self.conn.commit()

    def tearDown(self):
        vp.stop()
        self.conn.close()
        db._local, db._db_path = self.old_local, self.old_db
        self.tmp.cleanup()

    def row(self):
        return self.conn.execute('SELECT * FROM event_media WHERE id=1').fetchone()

    def job(self):
        return self.conn.execute('SELECT * FROM event_video_playback WHERE media_id=1').fetchone()

    def info(self, compatible=True):
        return {'compatible': compatible, 'duration': 15, 'audio': [],
                'video': {'codec_name': 'h264' if compatible else 'hevc',
                          'pix_fmt': 'yuv420p', 'width': 704, 'height': 576}}

    def convert(self, argv, options, deadline, output_path=None, **kwargs):
        if '-version' in argv:
            return 'ffmpeg version 9.0.2'
        self.assertIn('libx264', argv)
        self.assertIn('yuv420p', argv)
        self.assertIn('+faststart', argv)
        self.assertIn('passthrough', argv)
        self.assertEqual(argv[argv.index('-threads') + 1], '2')
        self.assertFalse(argv[0] == 'sh')
        output_path.write_bytes(b'h264-compatible-fixture')

    def test_durable_dedup_scoped_source_and_no_read_side_enqueue(self):
        self.assertIsNone(vp.ready_path(self.conn, self.row(), self.cfg))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_video_playback').fetchone()[0], 0)
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg), {'status': 'pending'})
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg), {'status': 'pending'})
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_video_playback').fetchone()[0], 1)
        changed_scope = dict(self.row())
        changed_scope['tenant_id'] = 2
        self.assertEqual(vp.request(self.conn, changed_scope, self.cfg)['reason'], 'source_changed')
        self.assertEqual(self.job()['tenant_id'], 1)

    def test_missing_dependencies_source_and_disabled_are_explicit(self):
        with patch.object(vp.shutil, 'which', return_value=None):
            self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['reason'], 'ffmpeg_missing')
        self.cfg['video_playback']['enabled'] = False
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['status'], 'disabled')
        self.cfg['video_playback']['enabled'] = True
        self.source.unlink()
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['reason'], 'source_missing')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_video_playback').fetchone()[0], 0)

    def test_no_schema_diagnostic_is_safe(self):
        self.conn.execute('DROP TABLE event_video_playback')
        self.conn.commit()
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['reason'], 'schema_missing')
        self.assertEqual(vp.cleanup_paths(self.conn, [1], self.cfg), [])
        self.assertIsNone(vp.ready_path(self.conn, self.row(), self.cfg))

    def test_compatible_original_reused_only_after_full_decode(self):
        original = self.source.read_bytes()
        vp.request(self.conn, self.row(), self.cfg)
        with patch.object(vp, '_probe', return_value=self.info()), patch.object(vp, '_decode') as decode, \
                patch.object(vp, '_run') as encoder, patch.object(vp.bus, 'publish') as publish:
            self.assertTrue(vp.process_one(1, self.cfg))
            decode.assert_called_once()
            encoder.assert_not_called()
            publish.assert_called_once_with('video.playback.ready', 1, {'event_id': None, 'media_id': 1})
        self.assertEqual(vp.ready_path(self.conn, self.row(), self.cfg), str(self.source))
        self.assertEqual(vp.cleanup_paths(self.conn, [1], self.cfg), [])
        self.assertEqual(self.source.read_bytes(), original)
        with patch.object(vp.shutil, 'which', return_value=None):
            self.assertEqual(vp.request(self.conn, self.row(), self.cfg), {'status': 'ready'})

    def test_hevc_copy_atomic_output_and_original_immutable(self):
        original = hashlib.sha256(self.source.read_bytes()).hexdigest()
        vp.request(self.conn, self.row(), self.cfg)
        with patch.object(vp, '_probe', side_effect=[self.info(False), self.info()]), \
                patch.object(vp, '_run', side_effect=self.convert), patch.object(vp, '_decode') as decode:
            self.assertTrue(vp.process_one(1, self.cfg))
            decode.assert_called_once()
        playable = vp.ready_path(self.conn, self.row(), self.cfg)
        self.assertIn('t1/playback/1-', playable.replace('\\', '/'))
        self.assertTrue(Path(playable).is_file())
        self.assertEqual(vp.cleanup_paths(self.conn, [1], self.cfg), [playable])
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), original)
        self.assertFalse(list(self.root.rglob('*.part.mp4')))

    def test_missing_ready_file_requeues_and_source_replacement_invalidates(self):
        vp.request(self.conn, self.row(), self.cfg)
        with patch.object(vp, '_probe', side_effect=[self.info(False), self.info()]), \
                patch.object(vp, '_run', side_effect=self.convert), patch.object(vp, '_decode'):
            vp.process_one(1, self.cfg)
        Path(vp.ready_path(self.conn, self.row(), self.cfg)).unlink()
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['status'], 'pending')
        old_digest = self.job()['source_key']
        self.conn.execute("UPDATE event_media SET checksum='new-identity' WHERE id=1")
        self.conn.commit()
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['status'], 'pending')
        self.assertNotEqual(self.job()['source_key'], old_digest)

    def test_corrupt_original_fails_without_promoting(self):
        vp.request(self.conn, self.row(), self.cfg)
        self.source.write_bytes(b'X' * self.source.stat().st_size)
        with patch.object(vp, '_probe') as probe:
            self.assertFalse(vp.process_one(1, self.cfg))
            probe.assert_not_called()
        self.assertEqual(self.job()['last_error'], 'source_changed')
        self.assertEqual(self.job()['status'], 'failed')

    def test_failure_cooldown_and_explicit_retry(self):
        vp.request(self.conn, self.row(), self.cfg)
        with patch.object(vp, '_probe', side_effect=vp.PlaybackError('conversion_timeout')):
            self.assertFalse(vp.process_one(1, self.cfg))
        failed = vp.request(self.conn, self.row(), self.cfg, retry_failed=True)
        self.assertEqual(failed['status'], 'failed')
        self.assertGreater(failed['retry_after_seconds'], 290)
        self.conn.execute('UPDATE event_video_playback SET available_at=0 WHERE media_id=1')
        self.conn.commit()
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['status'], 'failed')
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg, retry_failed=True)['status'], 'pending')

    def test_deletion_during_conversion_discards_output(self):
        vp.request(self.conn, self.row(), self.cfg)
        def deleting(*args, **kwargs):
            result = self.convert(*args, **kwargs)
            if kwargs.get('output_path'):
                self.conn.execute('DELETE FROM event_media WHERE id=1')
                self.conn.commit()
            return result
        with patch.object(vp, '_probe', side_effect=[self.info(False), self.info()]), \
                patch.object(vp, '_run', side_effect=deleting), patch.object(vp, '_decode'), \
                patch.object(vp.bus, 'publish') as publish:
            self.assertFalse(vp.process_one(1, self.cfg))
            self.assertFalse(any(call.args[0] == 'video.playback.ready' for call in publish.call_args_list))
        self.assertIsNone(self.job())
        self.assertFalse(list(self.root.rglob('*.part.mp4')))
        self.assertFalse(list(self.root.rglob('*-*.mp4')))

    def test_source_replacement_during_conversion_discards_old_job(self):
        vp.request(self.conn, self.row(), self.cfg)
        def changing(*args, **kwargs):
            result = self.convert(*args, **kwargs)
            if kwargs.get('output_path'):
                self.conn.execute("UPDATE event_media SET checksum='new-identity' WHERE id=1")
                self.conn.commit()
            return result
        with patch.object(vp, '_probe', side_effect=[self.info(False), self.info()]), \
                patch.object(vp, '_run', side_effect=changing), patch.object(vp, '_decode'):
            self.assertFalse(vp.process_one(1, self.cfg))
        self.assertIsNone(self.job())
        self.assertFalse(list(self.root.rglob('*.part.mp4')))

    def test_restart_recovers_durable_processing_only(self):
        vp.request(self.conn, self.row(), self.cfg)
        self.conn.execute("UPDATE event_video_playback SET status='processing',attempts=1")
        self.conn.commit()
        vp.init()
        self.assertEqual(self.job()['status'], 'pending')
        self.assertEqual(self.job()['attempts'], 1)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM event_video_playback').fetchone()[0], 1)

    def test_tampered_cache_cannot_serve_or_delete_another_file(self):
        vp.request(self.conn, self.row(), self.cfg)
        with patch.object(vp, '_probe', return_value=self.info()), patch.object(vp, '_decode'):
            self.assertTrue(vp.process_one(1, self.cfg))
        other = self.root / 't2' / 'private.mp4'
        other.parent.mkdir()
        other.write_bytes(self.source.read_bytes())
        self.conn.execute("UPDATE event_video_playback SET storage_key='t2/private.mp4' WHERE media_id=1")
        self.conn.commit()
        self.assertIsNone(vp.ready_path(self.conn, self.row(), self.cfg))
        self.assertEqual(vp.cleanup_paths(self.conn, [1], self.cfg), [])
        self.assertTrue(other.exists())
        self.conn.execute("UPDATE event_video_playback SET storage_key=? WHERE media_id=1",
                          ('t1/playback/999-' + self.job()['source_key'] + '.mp4',))
        self.conn.commit()
        self.assertEqual(vp.cleanup_paths(self.conn, [1], self.cfg), [])

    def test_claim_is_visible_to_cancel_before_first_probe(self):
        vp.request(self.conn, self.row(), self.cfg)
        def cancelled_probe(*args):
            self.assertEqual(vp._active_media, 1)
            with db.write_lock:
                vp.cancel([1])
                self.conn.execute('DELETE FROM event_media WHERE id=1')
                self.conn.commit()
            self.assertTrue(vp._cancel_active.is_set())
            return self.info()
        with patch.object(vp, '_probe', side_effect=cancelled_probe), patch.object(vp, '_decode'), \
                patch.object(vp.bus, 'publish') as publish:
            self.assertFalse(vp.process_one(1, self.cfg))
            publish.assert_not_called()
        self.assertIsNone(self.job())
        self.assertIsNone(vp._active_media)

    def test_short_output_is_rejected_before_promotion(self):
        vp.request(self.conn, self.row(), self.cfg)
        short = self.info()
        short['duration'] = 12
        with patch.object(vp, '_probe', side_effect=[self.info(False), short]), \
                patch.object(vp, '_run', side_effect=self.convert), patch.object(vp, '_decode') as decode:
            self.assertFalse(vp.process_one(1, self.cfg))
            decode.assert_not_called()
        self.assertEqual(self.job()['last_error'], 'invalid_output')
        self.assertFalse(list(self.root.rglob('*.part.mp4')))

    def test_timestamp_arguments_support_ffmpeg_4_and_9(self):
        with patch.object(vp, '_run', return_value='ffmpeg version 4.4.2-0ubuntu'):
            self.assertEqual(vp._timing_args({'ffmpeg': 'ffmpeg'}, 100), ['-vsync', 'vfr'])
        with patch.object(vp, '_run', return_value='ffmpeg version 9.0.2-essentials_build'):
            self.assertEqual(vp._timing_args({'ffmpeg': 'ffmpeg'}, 100), ['-fps_mode', 'passthrough'])
        with patch.object(vp, '_run', return_value='unexpected output'):
            with self.assertRaisesRegex(vp.PlaybackError, 'engine_unavailable'):
                vp._timing_args({'ffmpeg': 'ffmpeg'}, 100)

    def test_untrusted_probe_structure_is_rejected(self):
        options, _ = vp._options(self.cfg)
        for bad in ({'streams': ['bad']}, {'streams': 'bad'},
                    {'streams': [{'codec_type': 'video', 'width': 10, 'height': 10}], 'format': []}):
            with patch.object(vp, '_run', return_value=bad):
                with self.assertRaisesRegex(vp.PlaybackError, 'invalid_video'):
                    vp._probe(self.source, options, time.monotonic() + 5)

    def test_hard_kill_recovery_cleans_only_this_exact_job_parts(self):
        vp.request(self.conn, self.row(), self.cfg)
        digest = self.job()['source_key']
        target = self.root / 't1' / 'playback' / ('1-' + digest + '.mp4')
        target.parent.mkdir(parents=True)
        stale = target.parent / (target.stem + '-old.part.mp4')
        stale.write_bytes(b'left by a hard-killed worker')
        another_job = target.parent / ('2-' + digest + '-old.part.mp4')
        another_job.write_bytes(b'another job')
        another_source = target.parent / ('1-' + 'f' * 64 + '-old.part.mp4')
        another_source.write_bytes(b'another source fingerprint')
        directory = target.parent / (target.stem + '-directory.part.mp4')
        directory.mkdir()
        nested = directory / 'do-not-delete.txt'
        nested.write_bytes(b'no recursive cleanup')
        target.write_bytes(b'previous complete output')
        original = self.source.read_bytes()
        def encoded(*args, **kwargs):
            if kwargs.get('output_path'):
                self.assertFalse(stale.exists())
                self.assertTrue(another_job.exists())
                self.assertTrue(another_source.exists())
                self.assertTrue(nested.exists())
                self.assertEqual(target.read_bytes(), b'previous complete output')
            return self.convert(*args, **kwargs)
        with patch.object(vp, '_probe', side_effect=[self.info(False), self.info()]), \
                patch.object(vp, '_run', side_effect=encoded), patch.object(vp, '_decode'):
            self.assertTrue(vp.process_one(1, self.cfg))
        self.assertFalse(stale.exists())
        self.assertTrue(another_job.exists())
        self.assertTrue(another_source.exists())
        self.assertTrue(nested.exists())
        self.assertEqual(self.source.read_bytes(), original)

    def test_stale_part_symlinks_cannot_delete_outside_or_another_job(self):
        digest = vp.fingerprint(self.row())
        target = self.root / 't1' / 'playback' / ('1-' + digest + '.mp4')
        target.parent.mkdir(parents=True)
        outside = Path(self.tmp.name) / 'private.txt'
        outside.write_bytes(b'outside media root')
        other_job = target.parent / 'another-job.mp4'
        other_job.write_bytes(b'another job original')
        outside_link = target.parent / (target.stem + '-outside.part.mp4')
        inside_link = target.parent / (target.stem + '-inside.part.mp4')
        try:
            outside_link.symlink_to(outside)
            inside_link.symlink_to(other_job)
        except (OSError, NotImplementedError) as exc:
            self.skipTest('host cannot create test symlinks: ' + str(exc))
        vp._cleanup_parts(target, self.root)
        self.assertEqual(outside.read_bytes(), b'outside media root')
        self.assertEqual(other_job.read_bytes(), b'another job original')
        self.assertTrue(outside_link.is_symlink())
        self.assertTrue(inside_link.is_symlink())

    def test_path_ancestry_rejects_root_sibling_and_traversal(self):
        self.assertEqual(vp._path(self.root, 't1/original.mp4'), self.source)
        for key in ('', '.', '../outside.mp4', str(Path(self.tmp.name) / 'media-other' / 'clip.mp4')):
            with self.assertRaisesRegex(vp.PlaybackError, 'source_missing'):
                vp._path(self.root, key)

    def test_queue_is_bounded(self):
        with patch.object(vp, 'MAX_QUEUE', 0):
            self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['reason'], 'queue_full')
        self.assertIsNone(self.job())

    def test_timeout_kills_and_reaps_child(self):
        processes = []
        real_popen = subprocess.Popen
        def capture(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            processes.append(child)
            return child
        with patch.object(vp.subprocess, 'Popen', side_effect=capture):
            with self.assertRaisesRegex(vp.PlaybackError, 'conversion_timeout'):
                vp._run([sys.executable, '-c', 'import time; time.sleep(20)'],
                        {'max_output': 1024}, time.monotonic() + .15)
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())
        self.assertIsNone(vp._child)

    def test_cancel_only_matching_active_media_reaps_process(self):
        errors = []
        vp._active_media = 1
        def blocking():
            try:
                vp._run([sys.executable, '-c', 'import time; time.sleep(20)'],
                        {'max_output': 1024}, time.monotonic() + 30)
            except vp.PlaybackError as exc:
                errors.append(exc.reason)
        thread = threading.Thread(target=blocking)
        thread.start()
        deadline = time.monotonic() + 3
        while vp._child is None and time.monotonic() < deadline:
            time.sleep(.01)
        vp.cancel([2])
        self.assertFalse(vp._cancel_active.is_set())
        vp.cancel([1])
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, ['interrupted'])
        self.assertIsNone(vp._child)
        vp._active_media = None

    def test_output_size_limit_terminates_and_reaps(self):
        output = self.root / 'output.mp4'
        with self.assertRaisesRegex(vp.PlaybackError, 'output_too_large'):
            vp._run([sys.executable, '-c', 'import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_bytes(b"x"*5000); time.sleep(20)', str(output)],
                    {'max_output': 1024}, time.monotonic() + 3, output_path=output)
        self.assertIsNone(vp._child)

    @unittest.skipUnless(os.environ.get('VISIONCORE_REAL_VIDEO_TEST') == '1', 'explicit real HEVC test')
    def test_real_360_hevc_conversion_and_full_decode(self):
        source = Path(os.environ['VISIONCORE_REAL_VIDEO_SOURCE'])
        shutil.copyfile(source, self.source)
        checksum = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.conn.execute('UPDATE event_media SET checksum=?,file_size=? WHERE id=1',
                          (checksum, self.source.stat().st_size))
        self.conn.commit()
        self.cfg['video_playback'].update(ffmpeg_path=os.environ['VISIONCORE_FFMPEG'],
                                          ffprobe_path=os.environ['VISIONCORE_FFPROBE'], timeout_seconds=180)
        self.assertEqual(vp.request(self.conn, self.row(), self.cfg)['status'], 'pending')
        self.assertTrue(vp.process_one(1, self.cfg), dict(self.job()))
        playable = vp.ready_path(self.conn, self.row(), self.cfg)
        self.assertIsNotNone(playable)
        self.assertNotEqual(playable, str(self.source))
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), checksum)
        options, _ = vp._options(self.cfg)
        info = vp._probe(Path(playable), options, time.monotonic() + 30)
        self.assertEqual(info['video']['codec_name'], 'h264')
        self.assertEqual(info['video']['pix_fmt'], 'yuv420p')
        self.assertAlmostEqual(info['duration'], 15.03, delta=.5)
        vp._decode(Path(playable), options, time.monotonic() + 30)


if __name__ == '__main__':
    unittest.main()
