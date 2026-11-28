"""設定載入。config.yaml 永遠不會被更新腳本覆蓋。"""
import os
import copy
import yaml

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULTS = {
    "server": {"host": "0.0.0.0", "port": 8700, "base_url": "http://127.0.0.1:8700"},
    "security": {
        "session_secret": "CHANGE_ME_ON_INSTALL",
        "session_ttl_hours": 12,
        "media_url_ttl_seconds": 900,
        "max_event_body_bytes": 2097152,
        "max_file_bytes": 314572800,
        "allowed_media_mime": ["image/jpeg", "image/png", "video/mp4"],
        "ingest_rate_limit_per_min": 600,
    },
    "storage": {
        "data_dir": os.path.join(_BASE, "data"),
        "db_path": os.path.join(_BASE, "data", "aiep.db"),
        "media_dir": os.path.join(_BASE, "data", "media"),
        "spool_dir": os.path.join(_BASE, "data", "spool"),
        "archive_dir": os.path.join(_BASE, "data", "archive"),
    },
    # cloud = VPS 中央平台；edge = 現場本地機（可離線運作，有網自動補傳）
    "role": "cloud",
    "edge": {
        "site_key": "",
        "site_name": "",
        "upstream_url": "",
        "sync_enabled": True,
        "sync_interval_seconds": 60,
        "sync_batch": 40,
        "sync_media": True,
        "media_max_upload_bytes": 20971520,
        "connect_timeout": 10,
        "read_timeout": 60,
    },
    "wall": {"enabled": True, "token": "", "tenant_id": None, "sound": True,
             "show_pending": 8},
    "translation": {
        "enabled": True,
        "provider": "local",
        "local_model_dir": os.path.join(_BASE, "models", "argos", "zh_en"),
        "local_python": os.path.join(_BASE, ".translation-venv", "Scripts", "python.exe")
                        if os.name == "nt" else os.path.join(_BASE, ".translation-venv", "bin", "python"),
        "cpu_threads": 2,
        "endpoint": "",
        "model": "",
        "api_key_env": "VISIONCORE_TRANSLATION_API_KEY",
        "timeout_seconds": 30,
        "retry_seconds": 300,
    },
    "video_playback": {
        "enabled": True,
        "ffmpeg_path": "ffmpeg",
        "ffprobe_path": "ffprobe",
        "threads": 2,
        "timeout_seconds": 180,
        "retry_seconds": 300,
        "max_output_bytes": 314572800,
    },
    "face_privacy": {
        "local_python": os.path.join(_BASE, ".privacy-venv", "Scripts", "python.exe")
                        if os.name == "nt" else os.path.join(_BASE, ".privacy-venv", "bin", "python"),
        "model_path": os.path.join(_BASE, "app", "privacy_assets", "face_detection_yunet_2023mar.onnx"),
        "image_timeout_seconds": 60,
        "video_timeout_seconds": 600,
    },
    "reports": {
        "max_days": 366,
        "max_export_events": 5000,
        "max_images": 1000,
        "timeout_seconds": 180,
    },
    "ingest": {
        "raw_log_enabled": True,
        "raw_log_retention_days": 14,
        "offline_after_seconds": 90,
        "event_incomplete_after_seconds": 300,
        "media_orphan_after_hours": 48,
        "auto_create_cameras": True,
    },
    "logging": {"level": "INFO", "file": os.path.join(_BASE, "data", "aiep.log")},
}


def _merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, path=None):
        self.path = path or os.path.join(_BASE, "config.yaml")
        raw = {}
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        # The first event-English release documented endpoint/model without a
        # provider key. Preserve that explicitly configured service on upgrade.
        translation = raw.get("translation")
        if (isinstance(translation, dict) and "provider" not in translation and
                translation.get("endpoint") and translation.get("model")):
            translation["provider"] = "openai-compatible"
        self.data = _merge(DEFAULTS, raw)
        for key in ("data_dir", "media_dir", "spool_dir", "archive_dir"):
            os.makedirs(self.data["storage"][key], exist_ok=True)
        os.makedirs(os.path.dirname(self.data["storage"]["db_path"]), exist_ok=True)

    def __getitem__(self, k):
        return self.data[k]

    def get(self, section, key, default=None):
        return self.data.get(section, {}).get(key, default)


_cfg = None


def get_config():
    global _cfg
    if _cfg is None:
        _cfg = Config()
    return _cfg
