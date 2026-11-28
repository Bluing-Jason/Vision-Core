"""Read-only readiness check for the installed FFmpeg playback service."""
import json
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
sys.dont_write_bytecode = True


def main():
    try:
        import yaml
        from app.config import DEFAULTS, _merge
        from app.video_playback import _options
        path = BASE / "config.yaml"
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if raw is not None and not isinstance(raw, dict):
            raise ValueError()
        options, reason = _options(_merge(DEFAULTS, raw or {}))
        if not options:
            print("Video playback runtime: " + (reason or "unavailable"), file=sys.stderr)
            print("On Debian/Ubuntu install ffmpeg, then rerun this check.", file=sys.stderr)
            return 1
        versions = {}
        for key in ("ffmpeg", "ffprobe"):
            result = subprocess.run([options[key], "-version"], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
                                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
            if result.returncode:
                raise RuntimeError()
            versions[key] = result.stdout.decode("utf-8", errors="replace").splitlines()[0]
        encoders = subprocess.run([options["ffmpeg"], "-hide_banner", "-encoders"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=10,
                                 creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        if encoders.returncode or "libx264" not in encoders.stdout.decode("utf-8", errors="replace"):
            print("Video playback runtime: libx264 encoder is missing.", file=sys.stderr)
            return 1
        print(json.dumps({"ready": True, "versions": versions, "cpu_threads": options["threads"]}, indent=2))
        return 0
    except Exception:
        print("Video playback runtime check failed. Use the platform's Python environment and verify ffmpeg/ffprobe.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
