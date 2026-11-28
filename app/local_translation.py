"""Standard-library bridge to the isolated offline CPU translation runtime."""
import json
import math
import os
from pathlib import Path
import subprocess

BASE = Path(__file__).resolve().parent.parent
REQUIRED_MODEL_FILES = (
    "metadata.json", "sentencepiece.model", "model/config.json",
    "model/model.bin", "model/shared_vocabulary.json", "manifest.json",
)


class LocalTranslationError(Exception):
    def __init__(self, code, retryable=False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


def _paths(section):
    default_python = BASE / ".translation-venv" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python")
    paths = []
    for key, default in (("local_model_dir", BASE / "models/argos/zh_en"),
                         ("local_python", default_python)):
        value = section.get(key) or str(default)
        if not isinstance(value, str):
            raise ValueError("invalid local path")
        path = Path(value)
        paths.append(path if path.is_absolute() else BASE / path)
    return paths


def _read_json(path):
    if path.stat().st_size > 65536:
        raise ValueError("metadata too large")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("invalid metadata")
    return value


def unavailable_reason(section):
    """Cheap readiness check; full model hashes are verified by the installer."""
    if section.get("enabled") is not True:
        return "disabled"
    try:
        model, python = _paths(section)
        if any(not (model / name).is_file() for name in REQUIRED_MODEL_FILES):
            return "local_model_missing"
        metadata = _read_json(model / "metadata.json")
        manifest = _read_json(model / "manifest.json")
        fingerprint = manifest.get("files", {}).get("model/model.bin", "")
        if (metadata.get("from_code") not in ("zh", "zt") or metadata.get("to_code") != "en"
                or not isinstance(fingerprint, str) or len(fingerprint) != 64
                or any(c not in "0123456789abcdef" for c in fingerprint)):
            return "local_model_invalid"
        if not python.is_file():
            return "local_runtime_missing"
        ready_path = python.parent.parent / "visioncore-ready.json"
        if not ready_path.is_file():
            return "local_install_incomplete"
        ready = _read_json(ready_path)
        if ready.get("version") != 1 or ready.get("model_fingerprint") != fingerprint:
            return "local_install_incomplete"
    except (OSError, ValueError, TypeError, AttributeError):
        return "local_model_invalid"
    return None


def options(section):
    if unavailable_reason(section) is not None:
        return None
    try:
        model, python = _paths(section)
        threads = max(1, min(2, int(section.get("cpu_threads", 2))))
        timeout = float(section.get("timeout_seconds", 30))
        retry = float(section.get("retry_seconds", 300))
        if not math.isfinite(timeout) or not math.isfinite(retry):
            return None
    except (ValueError, TypeError, OverflowError):
        return None
    return {"provider": "local", "model_dir": str(model), "python": str(python),
            "cpu_threads": threads, "timeout": max(1, min(30, timeout)), "retry": max(300, retry)}


def translate(source, settings):
    payload = {"source": source, "model_dir": settings["model_dir"],
               "cpu_threads": settings.get("cpu_threads", 2)}
    env = dict(os.environ)
    # No translation credentials are needed by this process.
    for name in list(env):
        if name.upper().endswith("_API_KEY"):
            env.pop(name)
    kwargs = {"cwd": str(BASE), "env": env, "stdin": subprocess.PIPE,
              "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        process = subprocess.Popen(
            [settings["python"], "-X", "utf8", "-m", "app.local_mt_worker"], **kwargs)
    except OSError:
        raise LocalTranslationError("local_runtime_failed") from None
    try:
        output, _ = process.communicate(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"), timeout=settings["timeout"])
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise LocalTranslationError("local_translation_timeout", retryable=True) from None
    except (OSError, ValueError):
        process.kill()
        process.communicate()
        raise LocalTranslationError("local_engine_failed") from None
    if process.returncode or len(output) > 131072:
        raise LocalTranslationError("local_engine_failed")
    try:
        result = json.loads(output.decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError("invalid result")
    except (UnicodeError, ValueError):
        raise LocalTranslationError("local_result_invalid") from None
    return result
