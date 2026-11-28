"""Installer regressions: model integrity, scoped config edit and read-only checks."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from tools import install_local_translation as installer


class LocalTranslationInstallTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def make_model(self):
        model = self.root / "model"
        files = {}
        for name in installer.REQUIRED:
            content = (json.dumps({"from_code": "zh", "to_code": "en"}).encode()
                       if name == "metadata.json" else b"test model asset")
            path = model / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            files[name] = hashlib.sha256(content).hexdigest()
        (model / "manifest.json").write_text(json.dumps({"version": 1, "files": files}), encoding="utf-8")
        return model, files

    def test_valid_manifest_checks_all_model_assets(self):
        model, files = self.make_model()
        self.assertEqual(installer.verify_model(model), files["model/model.bin"])

    def test_changed_model_is_rejected(self):
        model, _ = self.make_model()
        (model / "sentencepiece.model").write_bytes(b"changed")
        with self.assertRaisesRegex(installer.InstallError, "checksum"):
            installer.verify_model(model)

    def test_incomplete_manifest_is_rejected(self):
        model, files = self.make_model()
        del files["model/config.json"]
        (model / "manifest.json").write_text(json.dumps({"version": 1, "files": files}), encoding="utf-8")
        with self.assertRaisesRegex(installer.InstallError, "incomplete"):
            installer.verify_model(model)

    def test_manifest_cannot_read_outside_model(self):
        model, files = self.make_model()
        files["../outside.txt"] = "a" * 64
        (model / "manifest.json").write_text(json.dumps({"version": 1, "files": files}), encoding="utf-8")
        with self.assertRaisesRegex(installer.InstallError, "invalid path"):
            installer.verify_model(model)

    def test_wrong_translation_direction_is_rejected(self):
        model, files = self.make_model()
        raw = json.dumps({"from_code": "en", "to_code": "zh"}).encode()
        (model / "metadata.json").write_bytes(raw)
        files["metadata.json"] = hashlib.sha256(raw).hexdigest()
        (model / "manifest.json").write_text(json.dumps({"version": 1, "files": files}), encoding="utf-8")
        with self.assertRaisesRegex(installer.InstallError, "not Chinese"):
            installer.verify_model(model)

    def test_config_edit_preserves_other_settings_comments_and_line_endings(self):
        head = "# settings\r\nsecurity:\r\n  session_secret: 'test-private-value' # keep\r\n\r\n"
        tail = "\r\n# notification settings\r\nnotifications:\r\n  enabled: false # keep too\r\n"
        text = head + "translation:\r\n  enabled: false\r\n  provider: openai-compatible\r\n  retry_seconds: 600\r\n" + tail
        result = installer.rewrite_translation(text, yaml)
        self.assertTrue(result.startswith(head))
        self.assertTrue(result.endswith(tail))
        self.assertNotIn("\n", result.replace("\r\n", ""))
        config = yaml.safe_load(result)
        self.assertEqual(config["translation"]["provider"], "local")
        self.assertIs(config["translation"]["enabled"], True)
        self.assertEqual(config["translation"]["retry_seconds"], 600)
        self.assertEqual(config["security"], yaml.safe_load(text)["security"])

    def test_missing_translation_is_appended_without_rewriting_existing_data(self):
        text = "security:\n  session_secret: 'literal' # preserved\n"
        result = installer.rewrite_translation(text, yaml)
        self.assertTrue(result.startswith(text))
        self.assertEqual(yaml.safe_load(result)["translation"]["local_model_dir"], "models/argos/zh_en")

    def test_quoted_key_and_inline_translation_section_are_supported(self):
        text = '"translation": {enabled: false, retry_seconds: 900}\nserver:\n  port: 8700\n'
        result = installer.rewrite_translation(text, yaml)
        self.assertTrue(result.endswith("server:\n  port: 8700\n"))
        self.assertEqual(yaml.safe_load(result)["translation"]["retry_seconds"], 900)

    def test_duplicate_keys_and_cross_section_aliases_are_rejected(self):
        for text in (
                "translation:\n  enabled: false\n  enabled: true\n",
                "translation: {}\ntranslation: {}\n",
                "translation: &settings\n  enabled: false\nother: *settings\n"):
            with self.subTest(text=text), self.assertRaises(installer.InstallError):
                installer.rewrite_translation(text, yaml)

    def test_invalid_yaml_is_rejected_before_backup_or_write(self):
        path = self.root / "config.yaml"
        path.write_bytes(b"security: [broken\n")
        before = path.read_bytes()
        with self.assertRaises(installer.InstallError):
            installer.enable_local_config(path, yaml)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_config_write_is_scoped_atomic_and_keeps_private_backup(self):
        path = self.root / "config.yaml"
        original = b"\xef\xbb\xbf# header\r\nserver:\r\n  port: 8700 # keep\r\n"
        path.write_bytes(original)
        self.assertIs(installer.enable_local_config(path, yaml), True)
        self.assertTrue(path.read_bytes().startswith(original))
        backups = list(self.root.glob("config.yaml.before-local-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        if os.name != "nt":
            self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600)
        self.assertIs(installer.enable_local_config(path, yaml), False)
        self.assertEqual(len(list(self.root.glob("config.yaml.before-local-*"))), 1)

    def test_missing_config_is_not_created(self):
        path = self.root / "config.yaml"
        self.assertIs(installer.enable_local_config(path, yaml), False)
        self.assertFalse(path.exists())

    def test_check_only_runs_real_check_contract_without_writes(self):
        python = self.root / "python"
        python.write_bytes(b"interpreter placeholder")
        fingerprint = "a" * 64
        with patch.object(installer, "check_host"), \
                patch.object(installer, "verify_model", return_value=fingerprint), \
                patch.object(installer, "runtime_python", return_value=python), \
                patch.object(installer, "check_ready") as ready, \
                patch.object(installer, "verify_runtime", return_value=installer.PINS), \
                patch.object(installer, "smoke_test") as smoke, \
                patch.object(installer, "install_runtime", side_effect=AssertionError("must not install")), \
                patch.object(installer, "_atomic_bytes", side_effect=AssertionError("must not write")), \
                patch.object(installer, "configure", side_effect=AssertionError("must not configure")):
            self.assertEqual(installer.main(["--check-only"]), 0)
            ready.assert_called_once_with(fingerprint)
            smoke.assert_called_once_with(python)

    def test_smoke_rejects_untranslated_or_unrelated_output(self):
        for description in ("有人吸煙。", "", "Unrelated text"):
            raw = json.dumps({"event_types": ["Smoking"], "description": description}).encode("utf-8")
            with self.subTest(description=description), patch.object(installer, "_run", return_value=raw), \
                    self.assertRaises(installer.InstallError):
                installer.smoke_test("python")

    def test_child_diagnostics_use_no_api_key_or_bytecode_writes(self):
        completed = type("Result", (), {"returncode": 0, "stdout": b"{}"})()
        with patch.dict(os.environ, {"VISIONCORE_TRANSLATION_API_KEY": "test-value"}), \
                patch.object(installer.subprocess, "run", return_value=completed) as run:
            installer._run(["python", "-c", "pass"])
        env = run.call_args.kwargs["env"]
        self.assertNotIn("VISIONCORE_TRANSLATION_API_KEY", env)
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")


if __name__ == "__main__":
    unittest.main()
