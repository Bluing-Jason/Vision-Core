import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from app import local_translation as local
from app.local_mt_worker import bounded_segments, split_sentences


class CharacterTokenizer:
    def encode(self, text, out_type=str):
        return list(text)


class LocalTranslationTests(unittest.TestCase):
    def test_long_input_retains_end_and_every_nonspace_character(self):
        text = ("長句子包含很多內容，" * 100) + "最後一句沒有跌倒。"
        segments = bounded_segments(text, CharacterTokenizer())
        self.assertGreater(len(segments), 1)
        self.assertTrue(all(len(s) <= 96 for s in segments))
        self.assertEqual("".join(segments), text)
        self.assertTrue(segments[-1].endswith("沒有跌倒。"))

    def test_sentence_boundaries_preserve_punctuation_and_numbers(self):
        self.assertEqual(split_sentences("2.5 米。沒有人跌倒！門關閉。"),
                         ["2.5 米。", "沒有人跌倒！", "門關閉。"])

    def test_readiness_distinguishes_model_runtime_and_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model, python = root / "model", root / "runtime/bin/python"
            section = {"enabled": True, "local_model_dir": str(model), "local_python": str(python)}
            self.assertEqual(local.unavailable_reason(section), "local_model_missing")
            for name in local.REQUIRED_MODEL_FILES:
                path = model / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}", encoding="utf-8")
            (model / "metadata.json").write_text(json.dumps({"from_code": "zh", "to_code": "en"}))
            (model / "manifest.json").write_text(json.dumps({"files": {"model/model.bin": "a" * 64}}))
            self.assertEqual(local.unavailable_reason(section), "local_runtime_missing")
            python.parent.mkdir(parents=True)
            python.touch()
            self.assertEqual(local.unavailable_reason(section), "local_install_incomplete")
            marker = python.parent.parent / "visioncore-ready.json"
            marker.write_text(json.dumps({"version": 1, "model_fingerprint": "a" * 64}))
            self.assertIsNone(local.unavailable_reason(section))
            self.assertEqual(local.options({**section, "cpu_threads": 999})["cpu_threads"], 2)
            self.assertIsNone(local.options({**section, "timeout_seconds": float("nan")}))
            self.assertEqual(local.unavailable_reason({**section, "enabled": False}), "disabled")
            marker.write_text(json.dumps({"version": 1, "model_fingerprint": "b" * 64}))
            self.assertEqual(local.unavailable_reason(section), "local_install_incomplete")

    def test_subprocess_uses_json_and_strips_api_key(self):
        source = {"event_types": ["吸煙"], "description": "有人吸煙。"}
        settings = {"python": "isolated-python", "model_dir": "model", "timeout": 5, "cpu_threads": 2}
        process = mock.Mock(returncode=0)
        process.communicate.return_value = (b'{"event_types":["Smoking"],"description":"Someone smokes."}', b'')
        with mock.patch.dict(local.os.environ, {"VISIONCORE_TRANSLATION_API_KEY": "private"}):
            with mock.patch.object(local.subprocess, "Popen", return_value=process) as popen:
                result = local.translate(source, settings)
        self.assertEqual(result["description"], "Someone smokes.")
        self.assertNotIn("VISIONCORE_TRANSLATION_API_KEY", popen.call_args.kwargs["env"])
        self.assertEqual(popen.call_args.args[0][-2:], ["-m", "app.local_mt_worker"])
        self.assertEqual(json.loads(process.communicate.call_args.args[0])["source"], source)

    def test_timeout_kills_and_reaps_process(self):
        process = mock.Mock()
        process.communicate.side_effect = [subprocess.TimeoutExpired("worker", 1), (b'', b'')]
        with mock.patch.object(local.subprocess, "Popen", return_value=process):
            with self.assertRaises(local.LocalTranslationError) as caught:
                local.translate({}, {"python": "isolated", "model_dir": "model", "timeout": 1})
        self.assertEqual(caught.exception.code, "local_translation_timeout")
        self.assertTrue(caught.exception.retryable)
        process.kill.assert_called_once()
        self.assertEqual(process.communicate.call_count, 2)

    def test_bad_or_oversized_result_is_not_used(self):
        settings = {"python": "isolated", "model_dir": "model", "timeout": 1}
        for output, expected in ((b'not json', "local_result_invalid"),
                                 (b'[]', "local_result_invalid"),
                                 (b'a' * 131073, "local_engine_failed")):
            process = mock.Mock(returncode=0)
            process.communicate.return_value = (output, b'')
            with mock.patch.object(local.subprocess, "Popen", return_value=process):
                with self.assertRaises(local.LocalTranslationError) as caught:
                    local.translate({}, settings)
            self.assertEqual(caught.exception.code, expected)


if __name__ == "__main__":
    unittest.main()
