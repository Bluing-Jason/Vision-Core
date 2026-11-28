"""Durable, bounded browser-compatible video copies. Originals are immutable.

Callers must authorize the event/media tenant before requesting or reading a
job. Expensive probing, decoding and encoding always run outside SQLite locks.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time

from . import bus, db

MAX_QUEUE = 200
_stop = threading.Event()
_wake = threading.Event()
_thread = None
_cfg = None
_child = None
_child_lock = threading.Lock()
_active_media = None
_cancel_active = threading.Event()

SCHEMA = """
CREATE TABLE IF NOT EXISTS event_video_playback (
 media_id INTEGER PRIMARY KEY REFERENCES event_media(id) ON DELETE CASCADE,
 tenant_id INTEGER NOT NULL,
 source_key TEXT NOT NULL,
 source_checksum TEXT,
 status TEXT NOT NULL DEFAULT 'pending',
 storage_key TEXT,
 file_size INTEGER,
 last_error TEXT,
 attempts INTEGER NOT NULL DEFAULT 0,
 available_at REAL NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_video_playback_jobs
 ON event_video_playback(status, available_at, media_id);
"""


class PlaybackError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def init():
    with db.writing() as conn:
        conn.executescript(SCHEMA)
        conn.execute("UPDATE event_video_playback SET status='pending',updated_at=?"
                     " WHERE status='processing'", (db.now_iso(),))
        conn.commit()


def _options(cfg):
    data = getattr(cfg, 'data', cfg)
    section = data.get('video_playback', {})
    if section.get('enabled', True) is not True:
        return None, 'disabled'
    try:
        root = Path(data['storage']['media_dir']).resolve()
        options = {'root': root,
                   'threads': min(2, max(1, int(section.get('threads', 2)))),
                   'timeout': min(600, max(5, float(section.get('timeout_seconds', 180)))),
                   'retry': max(300, float(section.get('retry_seconds', 300))),
                   'max_output': min(314572800, max(1024, int(section.get('max_output_bytes', 314572800))))}
        if not all(math.isfinite(options[k]) for k in ('timeout', 'retry')):
            raise ValueError()
        for name in ('ffmpeg', 'ffprobe'):
            value = section.get(name + '_path', name)
            if not isinstance(value, str) or not value or '\x00' in value:
                return None, 'ffmpeg_missing'
            binary = shutil.which(value)
            if not binary:
                return None, 'ffmpeg_missing'
            options[name] = binary
        return options, None
    except (KeyError, TypeError, ValueError, OSError, AttributeError):
        return None, 'invalid_configuration'


def _path(root, key):
    if not isinstance(key, str) or not key:
        raise PlaybackError('source_missing')
    result = (root / key).resolve()
    if root not in result.parents:
        raise PlaybackError('source_missing')
    return result


def fingerprint(row):
    """Only database source identity is used; source bytes never enter a URL."""
    source = [row['storage_key'], row['checksum'] or '', row['file_size'] or 0]
    return hashlib.sha256(json.dumps(source, separators=(',', ':'),
                                     ensure_ascii=False).encode('utf-8')).hexdigest()


def _source_path(row, root):
    if row['media_type'] != 'video' or row['upload_status'] not in ('stored', 'pending'):
        raise PlaybackError('source_missing')
    path = _path(root, row['storage_key'])
    try:
        size = path.stat().st_size
        if not path.is_file() or size <= 0 or (row['file_size'] and size != int(row['file_size'])):
            raise PlaybackError('source_missing')
    except (OSError, ValueError):
        raise PlaybackError('source_missing') from None
    return path


def _job(conn, row):
    try:
        return conn.execute('SELECT * FROM event_video_playback WHERE media_id=? AND tenant_id=?',
                            (row['id'], row['tenant_id'])).fetchone()
    except sqlite3.OperationalError:
        return None


def ready_path(conn, row, cfg):
    """Ready cached files remain readable if FFmpeg is later unavailable."""
    try:
        data = getattr(cfg, 'data', cfg)
        root = Path(data['storage']['media_dir']).resolve()
        _source_path(row, root)
        job = _job(conn, row)
        if not job or job['status'] != 'ready' or job['source_key'] != fingerprint(row):
            return None
        derived = 't%d/playback/%d-%s.mp4' % (row['tenant_id'], row['id'], fingerprint(row))
        if job['storage_key'] not in (row['storage_key'], derived):
            return None
        path = _path(root, job['storage_key'])
        if path.is_file() and path.stat().st_size == job['file_size'] and job['file_size'] > 0:
            return str(path)
    except (PlaybackError, OSError, KeyError, TypeError, ValueError):
        pass
    return None


def _brief(job):
    result = {'status': job['status']}
    if job['last_error']:
        result['reason'] = job['last_error']
    if job['status'] == 'failed':
        result['retry_after_seconds'] = max(0, math.ceil(job['available_at'] - time.time()))
    return result


def request(conn, row, cfg, retry_failed=False):
    """Deduplicated enqueue after caller authorization, with durable cooldown."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_video_playback'").fetchone():
        return {'status': 'unavailable', 'reason': 'schema_missing'}
    if ready_path(conn, row, cfg):
        return {'status': 'ready'}
    options, reason = _options(cfg)
    if not options:
        return {'status': 'disabled' if reason == 'disabled' else 'unavailable', 'reason': reason}
    try:
        _source_path(row, options['root'])
        digest = fingerprint(row)
    except (PlaybackError, KeyError, TypeError, ValueError) as exc:
        return {'status': 'unavailable', 'reason': getattr(exc, 'reason', 'source_missing')}
    with db.write_lock:
        job = _job(conn, row)
        if job and job['source_key'] == digest:
            if job['status'] in ('pending', 'processing'):
                _wake.set()
                return _brief(job)
            if job['status'] == 'failed' and (not retry_failed or job['available_at'] > time.time()):
                return _brief(job)
        count = conn.execute("SELECT COUNT(*) FROM event_video_playback WHERE status IN ('pending','processing')").fetchone()[0]
        if count >= MAX_QUEUE:
            return {'status': 'unavailable', 'reason': 'queue_full', 'retry_after_seconds': 5}
        # Re-read identity because a deletion/source replacement may have raced
        # the cheap filesystem checks above. Never create work for stale rows.
        current = conn.execute('SELECT * FROM event_media WHERE id=? AND tenant_id=?',
                               (row['id'], row['tenant_id'])).fetchone()
        if not current or fingerprint(current) != digest:
            return {'status': 'unavailable', 'reason': 'source_changed'}
        if job and job['storage_key'] and job['storage_key'].startswith('t%d/playback/' % row['tenant_id']):
            try:
                _path(options['root'], job['storage_key']).unlink(missing_ok=True)
            except (PlaybackError, OSError):
                pass
        conn.execute("INSERT INTO event_video_playback(media_id,tenant_id,source_key,source_checksum,"
                     "status,updated_at) VALUES(?,?,?,?,'pending',?) ON CONFLICT(media_id) DO UPDATE SET "
                     "tenant_id=excluded.tenant_id,source_key=excluded.source_key,source_checksum=excluded.source_checksum,"
                     "status='pending',storage_key=NULL,file_size=NULL,last_error=NULL,attempts=0,available_at=0,"
                     "updated_at=excluded.updated_at", (row['id'], row['tenant_id'], digest,
                                                      row['checksum'], db.now_iso()))
        conn.commit()
    _wake.set()
    return {'status': 'pending'}


def _kill(proc):
    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _run(argv, options, deadline, output_path=None, json_output=False, text_output=False):
    """Bound time/output, drain via disk, and reap every child, including stop."""
    global _child
    with tempfile.TemporaryFile() as stdout:
        kwargs = {'stdin': subprocess.DEVNULL, 'stdout': stdout, 'stderr': subprocess.DEVNULL,
                  'shell': False}
        if os.name == 'nt':
            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(argv, **kwargs)
        except OSError:
            raise PlaybackError('engine_unavailable') from None
        with _child_lock:
            _child = proc
        try:
            while True:
                if _stop.is_set() or _cancel_active.is_set():
                    raise PlaybackError('interrupted')
                if time.monotonic() >= deadline:
                    raise PlaybackError('conversion_timeout')
                if output_path and output_path.exists() and output_path.stat().st_size > options['max_output']:
                    raise PlaybackError('output_too_large')
                if stdout.seek(0, os.SEEK_END) > 1048576:
                    raise PlaybackError('invalid_video')
                if proc.poll() is not None:
                    break
                _stop.wait(.1)
            if proc.returncode:
                raise PlaybackError('invalid_video')
            if output_path and (not output_path.is_file() or output_path.stat().st_size > options['max_output']):
                raise PlaybackError('output_too_large')
            if json_output:
                stdout.seek(0)
                try:
                    result = json.loads(stdout.read(1048577).decode('utf-8'))
                    if not isinstance(result, dict):
                        raise ValueError()
                    return result
                except (UnicodeError, ValueError):
                    raise PlaybackError('invalid_video') from None
            if text_output:
                stdout.seek(0)
                return stdout.read(1048577).decode('utf-8', errors='replace')
            return None
        finally:
            _kill(proc)
            with _child_lock:
                if _child is proc:
                    _child = None


def _probe(path, options, deadline):
    info = _run([options['ffprobe'], '-v', 'error', '-show_entries',
                 'stream=codec_type,codec_name,pix_fmt,width,height,duration:format=duration',
                 '-of', 'json', str(path)], options, deadline, json_output=True)
    streams = info.get('streams', [])
    if not isinstance(streams, list) or any(not isinstance(s, dict) for s in streams):
        raise PlaybackError('invalid_video')
    videos = [s for s in streams if s.get('codec_type') == 'video']
    if len(videos) != 1:
        raise PlaybackError('invalid_video')
    video = videos[0]
    try:
        width, height = int(video['width']), int(video['height'])
        container = info.get('format', {})
        if not isinstance(container, dict):
            raise ValueError()
        duration = float(container.get('duration', video.get('duration', 0)))
        if width <= 0 or height <= 0 or width > 8192 or height > 8192 or not math.isfinite(duration) or duration <= 0:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise PlaybackError('invalid_video') from None
    audio = [s for s in streams if s.get('codec_type') == 'audio']
    return {'video': video, 'audio': audio, 'duration': duration,
            'compatible': video.get('codec_name') == 'h264' and video.get('pix_fmt') == 'yuv420p'
            and width <= 1920 and height <= 1080 and width % 2 == 0 and height % 2 == 0
            and len(audio) <= 1 and all(s.get('codec_name') == 'aac' for s in audio)}


def _decode(path, options, deadline):
    _run([options['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-nostdin', '-xerror',
          '-threads', str(options['threads']), '-i', str(path), '-map', '0:v:0',
          '-map', '0:a:0?', '-f', 'null', '-'], options, deadline)


def _timing_args(options, deadline):
    # FFmpeg 4.x needs -vsync, while 9.x has removed it. Probe once per
    # conversion inside the background worker, never from a request handler.
    version = _run([options['ffmpeg'], '-version'], options, deadline, text_output=True)
    match = re.search(r'ffmpeg version\s+(?:n)?(\d+)', version or '')
    if not match:
        raise PlaybackError('engine_unavailable')
    return ['-fps_mode', 'passthrough'] if int(match.group(1)) >= 5 else ['-vsync', 'vfr']


def _hash_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            if _stop.is_set() or _cancel_active.is_set():
                raise PlaybackError('interrupted')
            digest.update(chunk)
    return digest.hexdigest()


def _current(conn, row, digest):
    current = conn.execute('SELECT * FROM event_media WHERE id=? AND tenant_id=?',
                           (row['id'], row['tenant_id'])).fetchone()
    job = _job(conn, row)
    return bool(current and fingerprint(current) == digest and job and
                job['source_key'] == digest and job['status'] == 'processing')


def _cleanup_parts(target, root):
    """Retire this exact job's abandoned output after a hard process kill.

    Names include both media id and source fingerprint. Skip symlinks and
    directories, never recurse, and resolve each candidate before unlinking.
    """
    parent = target.parent.resolve()
    for candidate in parent.glob(target.stem + '-*.part.mp4'):
        try:
            if candidate.is_symlink():
                continue
            resolved = candidate.resolve()
            if resolved.parent != parent or root not in resolved.parents or not candidate.is_file():
                continue
            candidate.unlink()
        except OSError:
            pass


def process_one(media_id, cfg):
    """Process a pending job; useful for deterministic offline regression."""
    global _active_media
    options, reason = _options(cfg)
    if not options:
        return False
    with db.writing() as conn:
        job = conn.execute("SELECT * FROM event_video_playback WHERE media_id=? AND status='pending'",
                           (media_id,)).fetchone()
        if not job:
            return False
        row = conn.execute('SELECT * FROM event_media WHERE id=? AND tenant_id=?',
                           (media_id, job['tenant_id'])).fetchone()
        if not row or fingerprint(row) != job['source_key']:
            conn.execute('DELETE FROM event_video_playback WHERE media_id=?', (media_id,))
            conn.commit()
            return False
        row = dict(row)
        digest = job['source_key']
        conn.execute("UPDATE event_video_playback SET status='processing',attempts=attempts+1,updated_at=?"
                     " WHERE media_id=?", (db.now_iso(), media_id))
        # Register activity before releasing the database lock. Deletion takes
        # the same lock and can therefore cancel the exact claimed identity.
        with _child_lock:
            _active_media = media_id
            _cancel_active.clear()
        conn.commit()
    temp = None
    ready = None
    target = None
    deadline = time.monotonic() + options['timeout']
    try:
        source = _source_path(row, options['root'])
        source_stat = (source.stat().st_size, source.stat().st_mtime_ns)
        checksum = row['checksum'] or ''
        if len(checksum) == 64 and _hash_file(source) != checksum.lower():
            raise PlaybackError('source_changed')
        info = _probe(source, options, deadline)
        if info['compatible']:
            _decode(source, options, deadline)
            key, ready = row['storage_key'], source
        else:
            key = 't%d/playback/%d-%s.mp4' % (row['tenant_id'], media_id, digest)
            target = _path(options['root'], key)
            target.parent.mkdir(parents=True, exist_ok=True)
            _cleanup_parts(target, options['root'])
            handle, temp_name = tempfile.mkstemp(prefix=target.stem + '-', suffix='.part.mp4', dir=target.parent)
            os.close(handle)
            temp = Path(temp_name)
            # Bound the longest dimension without upscaling. Square pixels and
            # even output dimensions are required for broad H.264 support.
            scale = "scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
            timing = _timing_args(options, deadline)
            argv = [options['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-xerror',
                    '-threads', str(options['threads']), '-i', str(source), '-map', '0:v:0', '-map', '0:a:0?',
                    '-map_metadata', '-1', '-map_chapters', '-1', '-sn', '-dn',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p',
                    '-threads', str(options['threads']), '-filter_threads', str(options['threads']), '-vf', scale]
            argv += timing + ['-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', str(temp)]
            _run(argv, options, deadline, output_path=temp)
            output_info = _probe(temp, options, deadline)
            if not output_info['compatible'] or abs(output_info['duration'] - info['duration']) > max(.5, info['duration'] * .03):
                raise PlaybackError('invalid_output')
            _decode(temp, options, deadline)
            ready = temp
        if (source.stat().st_size, source.stat().st_mtime_ns) != source_stat:
            raise PlaybackError('source_changed')
        with db.writing() as conn:
            if not _current(conn, row, digest) or _stop.is_set() or _cancel_active.is_set():
                raise PlaybackError('interrupted' if (_stop.is_set() or _cancel_active.is_set()) else 'source_changed')
            # File promotion and ready row become visible under the same write
            # lock used by event deletion, preventing orphan promotion races.
            if temp:
                os.chmod(temp, 0o640)
                os.replace(temp, target)
                temp = None
                ready = target
            conn.execute("UPDATE event_video_playback SET status='ready',storage_key=?,file_size=?,"
                         "last_error=NULL,available_at=0,updated_at=? WHERE media_id=? AND source_key=?",
                         (key, ready.stat().st_size, db.now_iso(), media_id, digest))
            conn.commit()
            bus.publish('video.playback.ready', row['tenant_id'], {'event_id': row['event_id'], 'media_id': media_id})
        return True
    except (PlaybackError, OSError, ValueError, KeyError, TypeError) as exc:
        reason = getattr(exc, 'reason', 'conversion_failed')
        with db.writing() as conn:
            if _current(conn, row, digest):
                status = 'pending' if reason == 'interrupted' else 'failed'
                conn.execute("UPDATE event_video_playback SET status=?,last_error=?,available_at=?,updated_at=?"
                             " WHERE media_id=? AND source_key=?", (status, None if status == 'pending' else reason,
                             0 if status == 'pending' else time.time() + options['retry'], db.now_iso(), media_id, digest))
                conn.commit()
                if reason != 'interrupted':
                    bus.publish('video.playback.failed', row['tenant_id'], {'event_id': row['event_id'], 'media_id': media_id})
            else:
                # Do not leave an obsolete processing identity consuming one
                # queue slot after its original row was replaced/deleted.
                conn.execute('DELETE FROM event_video_playback WHERE media_id=? AND source_key=?', (media_id, digest))
                conn.commit()
        return False
    finally:
        with _child_lock:
            if _active_media == media_id:
                _active_media = None
                _cancel_active.clear()
        if temp:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def _worker():
    try:
        while not _stop.is_set():
            row = db.get().execute("SELECT media_id FROM event_video_playback WHERE status='pending' ORDER BY media_id LIMIT 1").fetchone()
            if row and _options(_cfg)[0]:
                process_one(row['media_id'], _cfg)
                continue
            _wake.wait(1)
            _wake.clear()
    finally:
        conn = getattr(db._local, 'conn', None)
        if conn:
            conn.close()
            del db._local.conn


def start(cfg):
    global _thread, _cfg
    if _thread and _thread.is_alive():
        return
    _cfg = cfg
    _stop.clear()
    _wake.clear()
    init()
    _thread = threading.Thread(target=_worker, name='video-playback', daemon=True)
    _thread.start()


def stop():
    global _thread
    _stop.set()
    _wake.set()
    with _child_lock:
        if _child:
            _kill(_child)
    if _thread:
        _thread.join(timeout=10)
        if not _thread.is_alive():
            _thread = None


def cancel(media_ids):
    """Cancel current work before deletion; only the child is killed/reaped.

    Safe under the caller's write lock: this does not join the worker or read
    the database. The worker will later discard its result and close handles.
    """
    with _child_lock:
        if _active_media in set(media_ids):
            _cancel_active.set()
            proc = _child
            if proc:
                try:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass


def cleanup_paths(conn, media_ids, cfg):
    """Return only derived paths; caller removes these while holding write_lock."""
    data = getattr(cfg, 'data', cfg)
    root = Path(data['storage']['media_dir']).resolve()
    paths = []
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_video_playback'").fetchone():
        return paths
    for media_id in media_ids:
        job = conn.execute('SELECT media_id,tenant_id,source_key,storage_key FROM event_video_playback WHERE media_id=?', (media_id,)).fetchone()
        expected = ('t%d/playback/%d-%s.mp4' % (job['tenant_id'], job['media_id'], job['source_key'])) if job else None
        if (job and re.fullmatch(r'[0-9a-f]{64}', job['source_key']) and job['storage_key'] == expected):
            try:
                paths.append(str(_path(root, job['storage_key'])))
            except PlaybackError:
                pass
    return paths
