"""Install and verify VisionCore's offline CPU translator in an isolated runtime.

Run from any directory: python3 tools/install_local_translation.py --enable-local
The model is bundled with the update. Only Python packages need a first install.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import stat
import subprocess
import sys
import tempfile
import venv

BASE = Path(__file__).resolve().parents[1]
MODEL = BASE / "models" / "argos" / "zh_en"
RUNTIME = BASE / ".translation-venv"
READY = RUNTIME / "visioncore-ready.json"
PINS = {"ctranslate2": "4.8.2", "sentencepiece": "0.2.1"}
REQUIRED = {"metadata.json", "README.md", "sentencepiece.model", "model/config.json",
            "model/model.bin", "model/shared_vocabulary.json"}
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


class InstallError(Exception):
    """A safe actionable diagnostic, without event text or credentials."""


def runtime_python(runtime=RUNTIME):
    return Path(runtime) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def verify_model(model=MODEL):
    """Check every manifest entry and reject paths outside the model directory."""
    model = Path(model).resolve()
    try:
        manifest_path = model / "manifest.json"
        if manifest_path.stat().st_size > 65536:
            raise InstallError("Model manifest is invalid; extract the update again.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files = manifest.get("files")
        if manifest.get("version") != 1 or not isinstance(files, dict) or not REQUIRED <= set(files):
            raise InstallError("Model manifest is incomplete; extract the update again.")
        for name, expected in files.items():
            if (not isinstance(name, str) or "\\" in name or
                    PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or
                    not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)):
                raise InstallError("Model manifest contains an invalid path or checksum.")
            path = (model / name).resolve()
            if model not in path.parents or not path.is_file():
                raise InstallError("A bundled model file is missing; extract the update again.")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != expected:
                raise InstallError("A model checksum does not match; extract the update again.")
        metadata = json.loads((model / "metadata.json").read_text(encoding="utf-8"))
        if metadata.get("from_code") not in ("zh", "zt") or metadata.get("to_code") != "en":
            raise InstallError("The bundled model is not Chinese to English.")
        return files["model/model.bin"]
    except InstallError:
        raise
    except (OSError, ValueError, TypeError, AttributeError):
        raise InstallError("The bundled model cannot be read; extract the update again.") from None


def check_host():
    if sys.version_info < (3, 9):
        raise InstallError("Python 3.9 or newer is required for the translation runtime.")
    if platform.system() == "Linux":
        libc, version = platform.libc_ver()
        if libc != "glibc" or not re.match(r"\d+\.\d+", version):
            raise InstallError("This installer needs Linux glibc 2.27 or newer (for example Ubuntu 20.04+).")
        if tuple(map(int, version.split(".")[:2])) < (2, 27):
            raise InstallError("Linux glibc 2.27 or newer is required for the CPU translation wheels.")


def _run(command, *, input_bytes=None, timeout=120):
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Child inference does not need any platform credentials.
    for name in tuple(env):
        if name.upper().endswith("_API_KEY"):
            env.pop(name, None)
    try:
        result = subprocess.run(command, input=input_bytes, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=str(BASE), env=env,
                                timeout=timeout, check=False,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        raise InstallError("Translation setup timed out; rerun the installer after checking the server.") from None
    except OSError:
        raise InstallError("The isolated translation interpreter could not start.") from None
    if result.returncode:
        raise InstallError("The isolated runtime check failed; rerun installation. On Windows, check the Microsoft Visual C++ runtime.")
    return result.stdout


def verify_runtime(python):
    source = (
        "import json,importlib.metadata,ctranslate2,sentencepiece; "
        "print(json.dumps({'versions':{n:importlib.metadata.version(n) "
        "for n in ('ctranslate2','sentencepiece')},"
        "'int8':'int8' in ctranslate2.get_supported_compute_types('cpu')}))"
    )
    try:
        result = json.loads(_run([str(python), "-X", "utf8", "-c", source], timeout=30))
        if result.get("versions") != PINS or result.get("int8") is not True:
            raise InstallError("CPU int8 support or the required library versions are unavailable; rerun installation.")
        return result["versions"]
    except (ValueError, TypeError, AttributeError):
        raise InstallError("The translation runtime returned an invalid diagnostic.") from None


def smoke_test(python, model=MODEL):
    payload = {"source": {"event_types": ["吸煙"], "description": "有人吸煙。"},
               "model_dir": str(Path(model).resolve()), "cpu_threads": 2}
    raw = _run([str(python), "-X", "utf8", "-m", "app.local_mt_worker"],
               input_bytes=json.dumps(payload, ensure_ascii=False).encode("utf-8"), timeout=30)
    try:
        result = json.loads(raw.decode("utf-8"))
        description = result.get("description")
        types = result.get("event_types")
        if (not isinstance(description, str) or not re.search(r"[A-Za-z]", description)
                or HAN.search(description) or not isinstance(types, list) or len(types) != 1
                or not isinstance(types[0], str) or not re.search(r"[A-Za-z]", types[0])
                or HAN.search(types[0]) or "smok" not in description.lower()):
            raise InstallError("The real Chinese to English smoke test failed.")
    except (ValueError, UnicodeError, AttributeError, TypeError):
        raise InstallError("The real Chinese to English smoke test returned invalid data.") from None


def _unique_mapping(node, yaml):
    if not isinstance(node, yaml.MappingNode):
        return
    if any(not isinstance(key, yaml.ScalarNode) for key, _ in node.value):
        raise InstallError("config.yaml mapping keys must be scalar values.")
    keys = [key.value for key, _ in node.value]
    if len(keys) != len(set(keys)):
        raise InstallError("config.yaml contains duplicate keys; fix them before enabling local translation.")


def rewrite_translation(text, yaml):
    """Change only the top-level translation block, leaving other text verbatim."""
    try:
        tree = yaml.compose(text)
        data = yaml.safe_load(text) or {}
        if tree is not None and not isinstance(tree, yaml.MappingNode):
            raise InstallError("config.yaml must contain a mapping.")
        _unique_mapping(tree, yaml)
        if not isinstance(data, dict):
            raise InstallError("config.yaml must contain a mapping.")
        previous = data.get("translation")
        if previous is not None and not isinstance(previous, dict):
            raise InstallError("The translation section must contain a mapping.")
        updated = dict(previous or {})
        updated.update(enabled=True, provider="local", local_model_dir="models/argos/zh_en",
                       local_python=".translation-venv/Scripts/python.exe" if os.name == "nt"
                       else ".translation-venv/bin/python")
        newline = "\r\n" if "\r\n" in text else "\n"
        block = yaml.safe_dump({"translation": updated}, allow_unicode=True,
                               sort_keys=False, default_flow_style=False).replace("\n", newline)
        target = next(((key, value) for key, value in tree.value if key.value == "translation"), None) if tree else None
        if target:
            key, value = target
            _unique_mapping(value, yaml)
            if tree.flow_style:
                raise InstallError("Top-level inline config cannot be safely edited; use block-style YAML first.")
            start = text.rfind("\n", 0, key.start_mark.index) + 1
            next_keys = [k for k, _ in tree.value if k.start_mark.index > key.start_mark.index]
            end = text.rfind("\n", 0, next_keys[0].start_mark.index) + 1 if next_keys else len(text)
            # Leave comments before the next section (and file footer comments) intact.
            tail = text[start:end].splitlines(keepends=True)
            trailing = ""
            while tail and (not tail[-1].strip() or tail[-1].lstrip().startswith("#")):
                trailing = tail.pop() + trailing
            candidate = text[:start] + block + trailing + text[end:]
        else:
            candidate = text + ("" if not text or text.endswith(("\n", "\r")) else newline) + block
        after = yaml.safe_load(candidate) or {}
        expected = dict(data)
        expected["translation"] = updated
        if after != expected:
            raise InstallError("The translation edit would change another setting; config.yaml was left untouched.")
        return candidate
    except InstallError:
        raise
    except yaml.YAMLError:
        raise InstallError("config.yaml is invalid YAML; correct it before enabling local translation.") from None


def _atomic_bytes(path, content, mode=0o600):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def enable_local_config(config_path, yaml):
    """Called with PyYAML from the isolated interpreter, never global packages."""
    path = Path(config_path)
    if not path.exists():
        return False  # Application defaults already enable local translation.
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise InstallError("config.yaml must use UTF-8 encoding.") from None
    result = rewrite_translation(text, yaml).encode("utf-8")
    if bom:
        result = b"\xef\xbb\xbf" + result
    if result == raw:
        return False
    # The backup contains settings, so use private permissions and never package it.
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = path.with_name(path.name + ".before-local-" + stamp)
    fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    _atomic_bytes(path, result, stat.S_IMODE(path.stat().st_mode))
    return True


def configure(python):
    # PyYAML is a CTranslate2 dependency inside the isolated runtime.
    code = ("import sys,json,yaml; from tools.install_local_translation import enable_local_config,InstallError; "
            "\ntry: enable_local_config(sys.argv[1],yaml); print(json.dumps({'ok':True}))"
            "\nexcept InstallError as exc: print(json.dumps({'error':str(exc)}))")
    try:
        result = json.loads(_run([str(python), "-X", "utf8", "-c", code,
                                 str(BASE / "config.yaml")], timeout=30))
        if result.get("error"):
            raise InstallError("config.yaml was left untouched: " + result["error"])
        if result.get("ok") is not True:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise InstallError("The translation configuration check returned invalid data.") from None


def install_runtime():
    try:
        venv.EnvBuilder(with_pip=True).create(str(RUNTIME))
    except Exception:
        raise InstallError("Cannot create .translation-venv. On Debian/Ubuntu install python3-venv, then rerun this command.") from None
    python = runtime_python()
    try:
        _run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
              "--only-binary=:all:", "--index-url", "https://pypi.org/simple", "-r",
              str(BASE / "requirements-local-translation.txt")], timeout=600)
    except InstallError:
        raise InstallError("Translation packages could not be installed. Check access to pypi.org/files.pythonhosted.org and rerun; Python 3.9+ and supported CPU wheels are required.") from None
    return python


def check_ready(fingerprint):
    try:
        marker = json.loads(READY.read_text(encoding="utf-8"))
        if marker.get("version") != 1 or marker.get("model_fingerprint") != fingerprint:
            raise InstallError("The local setup marker does not match the model; rerun installation.")
    except (OSError, ValueError, TypeError, AttributeError):
        raise InstallError("Local setup is incomplete; run this installer without --check-only first.") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enable-local", action="store_true", help="Enable local translation in the existing config.yaml.")
    parser.add_argument("--check-only", action="store_true", help="Verify model/runtime and real inference without changing files.")
    args = parser.parse_args(argv)
    if args.check_only and args.enable_local:
        parser.error("--check-only cannot be combined with --enable-local")
    try:
        check_host()
        fingerprint = verify_model()
        print("Bundled Chinese to English model checksums verified.", flush=True)
        if args.check_only:
            python = runtime_python()
            if not python.is_file():
                raise InstallError("Local runtime is not installed; run this command without --check-only first.")
            check_ready(fingerprint)
        else:
            print("Preparing isolated CPU translation runtime (.translation-venv)...", flush=True)
            python = install_runtime()
        versions = verify_runtime(python)
        smoke_test(python)
        if not args.check_only:
            marker = {"version": 1, "model_fingerprint": fingerprint,
                      "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      "runtime_versions": versions, "platform": platform.platform()}
            _atomic_bytes(READY, (json.dumps(marker, indent=2) + "\n").encode("utf-8"))
            if args.enable_local:
                configure(python)
        print("Real offline CPU translation passed. " + ("No files changed." if args.check_only
              else "Restart aiep to use the local translator."), flush=True)
        return 0
    except InstallError as exc:
        print("Local translation setup: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
