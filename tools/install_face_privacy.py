"""Install/check VisionCore's isolated, offline face-masking runtime.

No production config, event, media, or business database is modified. The model
is bundled; only the pinned Python wheels need network on first installation.
"""
from __future__ import annotations

import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv

BASE=Path(__file__).resolve().parents[1]
RUNTIME=BASE/'.privacy-venv'
READY=RUNTIME/'visioncore-face-ready.json'
MODEL=BASE/'app/privacy_assets/face_detection_yunet_2023mar.onnx'
MODEL_SHA256='8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'
PINS={'opencv-python-headless':'4.10.0.84','numpy':'1.26.4','Pillow':'11.3.0'}


class InstallError(Exception):
    pass


def runtime_python(runtime=RUNTIME):
    return Path(runtime)/('Scripts/python.exe' if os.name=='nt' else 'bin/python')


def verify_model(model=MODEL):
    try:
        model=Path(model)
        if not model.is_file() or model.stat().st_size>1_000_000 or hashlib.sha256(model.read_bytes()).hexdigest()!=MODEL_SHA256:
            raise ValueError()
    except (OSError,ValueError):
        raise InstallError('Bundled face model is missing or invalid. Extract the complete update ZIP again.') from None


def _environment():
    # Inference does not need service or cloud credentials. Use a small runtime
    # environment rather than copying platform API keys into the ML process.
    allowed={'PATH','SYSTEMROOT','WINDIR','TEMP','TMP','TMPDIR','USERPROFILE','HOME',
             'LD_LIBRARY_PATH','DYLD_LIBRARY_PATH','SSL_CERT_FILE','SSL_CERT_DIR'}
    env={k:v for k,v in os.environ.items() if k.upper() in allowed}
    env.update({'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','OMP_NUM_THREADS':'1',
                'OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','OPENCV_LOG_LEVEL':'SILENT'})
    return env


def _run(command,*,body=None,timeout=60,quiet=True):
    try:
        result=subprocess.run(command,input=body,stdout=subprocess.PIPE if quiet else None,
            stderr=subprocess.PIPE if quiet else None,cwd=str(BASE),env=_environment(),
            timeout=timeout,check=False,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    except subprocess.TimeoutExpired:
        raise InstallError('Face runtime setup/check timed out. Check the server and rerun this installer.') from None
    except OSError:
        raise InstallError('Unable to start the isolated face runtime. Check Python and filesystem permissions.') from None
    if result.returncode:
        raise InstallError('Face runtime command failed. Rerun installation; on Windows also check the Microsoft Visual C++ runtime.')
    return result.stdout


def verify_runtime(python):
    code=('import importlib.metadata,json; '
          'print(json.dumps({n:importlib.metadata.version(n) '
          "for n in ('opencv-python-headless','numpy','Pillow')}))")
    try:
        packages=json.loads(_run([str(python),'-X','utf8','-c',code]))
        if packages!=PINS:
            raise InstallError('The isolated face runtime has different package versions. Rerun installation.')
        return packages
    except (ValueError,TypeError):
        raise InstallError('The face runtime version check returned an invalid result.') from None


def health(python,model=MODEL):
    payload=json.dumps({'mode':'health','model_path':str(Path(model).resolve())}).encode('utf-8')
    try:
        result=json.loads(_run([str(python),'-X','utf8','-u',str(BASE/'app/face_worker.py')],body=payload,timeout=60))
        if result.get('ok') is not True or result.get('model_sha256')!=MODEL_SHA256:
            raise InstallError('The real CPU face detector smoke check failed. Rerun installation.')
        return result
    except (ValueError,TypeError,AttributeError):
        raise InstallError('The face detector smoke check returned an invalid result.') from None


def check_ffmpeg(ffmpeg='ffmpeg',ffprobe='ffprobe'):
    ffmpeg=shutil.which(ffmpeg)
    ffprobe=shutil.which(ffprobe)
    if not ffmpeg or not ffprobe:
        return {'available':False,'reason':'ffmpeg_missing'}
    try:
        encoders=_run([ffmpeg,'-hide_banner','-encoders'],timeout=20)
        _run([ffprobe,'-version'],timeout=20)
        if b'libx264' not in encoders or not any(b'aac' in x.split() for x in encoders.splitlines()):
            return {'available':False,'reason':'video_encoder_missing'}
        return {'available':True}
    except InstallError:
        return {'available':False,'reason':'ffmpeg_unavailable'}


def _write_ready(data):
    fd,name=tempfile.mkstemp(prefix='.visioncore-face-',suffix='.json',dir=RUNTIME)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False,indent=2)
            stream.write('\n');stream.flush();os.fsync(stream.fileno())
        os.chmod(name,0o600)
        os.replace(name,READY)
    finally:
        if os.path.exists(name):os.unlink(name)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-only',action='store_true',help='Read-only verification; no files or settings are written.')
    parser.add_argument('--ffmpeg',default='ffmpeg',help='Optional FFmpeg executable for video capability check.')
    parser.add_argument('--ffprobe',default='ffprobe',help='Optional ffprobe executable for video capability check.')
    args=parser.parse_args(argv)
    try:
        if not (3,9)<=sys.version_info[:2]<(3,13):
            raise InstallError('Python 3.9 through 3.12 is required for the pinned CPU wheels. Run this installer with Python 3.10, 3.11 or 3.12; no system packages were changed.')
        verify_model()
        python=runtime_python()
        if not args.check_only:
            if RUNTIME.is_symlink() or READY.is_symlink():
                raise InstallError('The isolated runtime path is redirected. Use an ordinary private project directory.')
            # A previous marker must not certify a partially changed runtime.
            if READY.exists():READY.unlink()
            venv.EnvBuilder(with_pip=True,clear=False).create(RUNTIME)
            _run([str(python),'-m','pip','--isolated','install','--disable-pip-version-check',
                  '--only-binary=:all:','-r',str(BASE/'requirements-face-privacy.txt')],timeout=360,quiet=False)
        elif not python.is_file():
            raise InstallError('The isolated face runtime is missing. Run python3 tools/install_face_privacy.py first.')
        packages=verify_runtime(python)
        result=health(python)
        video=check_ffmpeg(args.ffmpeg,args.ffprobe)
        if not args.check_only:
            _write_ready({'version':1,'ready':True,'model_sha256':MODEL_SHA256,'packages':packages,
                          'policy':result['policy'],'installed_at':datetime.now(timezone.utc).isoformat()})
        print('Face image runtime: verified (local CPU YuNet).')
        print('Face video runtime: verified (FFmpeg/libx264/AAC).' if video['available'] else
              'Face video runtime: unavailable (%s). Install FFmpeg with ffprobe/libx264/AAC before enabling video masking.'%video['reason'])
        print('Check-only completed; no files or settings were written.' if args.check_only else
              'Installation completed. Restart the platform, then enable image/video masking for the intended customer in the interface.')
        return 0
    except InstallError as exc:
        print('ERROR: '+str(exc),file=sys.stderr);return 1
    except (OSError,subprocess.SubprocessError):
        print('ERROR: Face runtime setup failed. Check Python venv/pip support and writable project permissions.',file=sys.stderr);return 1


if __name__=='__main__':
    raise SystemExit(main())
