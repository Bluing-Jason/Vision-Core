"""One event per isolated CPU process. Input/output are UTF-8 JSON only."""
import json
from pathlib import Path
import re
import sys

MAX_SOURCE_TOKENS = 96
MAX_DECODE_TOKENS = 384
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def split_sentences(text):
    # Keep punctuation in each segment and retain every character.
    return [part.strip() for part in re.findall(r".*?(?:[。！？!?；;\n]+|\.(?=\s|$)|$)", text, re.S)
            if part.strip()]


def bounded_segments(text, tokenizer):
    segments = []
    for sentence in split_sentences(text):
        while len(tokenizer.encode(sentence, out_type=str)) > MAX_SOURCE_TOKENS:
            low, high = 1, len(sentence)
            while low < high:
                mid = (low + high + 1) // 2
                if len(tokenizer.encode(sentence[:mid], out_type=str)) <= MAX_SOURCE_TOKENS:
                    low = mid
                else:
                    high = mid - 1
            cut = low
            boundary = max(sentence.rfind(c, 0, cut) for c in ("，", ",", "、", " ")) + 1
            if boundary > cut // 3:
                cut = boundary
            segments.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            segments.append(sentence)
    return segments


class OfflineTranslator:
    def __init__(self, model_dir, cpu_threads=2):
        import ctranslate2
        import sentencepiece
        model = Path(model_dir)
        metadata = json.loads((model / "metadata.json").read_text(encoding="utf-8"))
        if metadata.get("from_code") not in ("zh", "zt") or metadata.get("to_code") != "en":
            raise ValueError("model direction")
        self.tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(model / "sentencepiece.model"))
        self.translator = ctranslate2.Translator(
            str(model / "model"), device="cpu", compute_type="int8", inter_threads=1,
            intra_threads=max(1, min(2, int(cpu_threads))))

    def text(self, text):
        if not HAN.search(text):
            return text
        # Equivalent Cantonese noun; the model otherwise mistakes it for a horse.
        text = text.replace("馬騮", "猴子").replace("马骝", "猴子")
        segments = bounded_segments(text, self.tokenizer)
        encoded = [self.tokenizer.encode(part, out_type=str) for part in segments]
        results = self.translator.translate_batch(
            encoded, beam_size=4, length_penalty=0.2, replace_unknowns=True,
            max_input_length=0, max_decoding_length=MAX_DECODE_TOKENS,
            max_batch_size=256, batch_type="tokens")
        translated = []
        for result in results:
            tokens = result.hypotheses[0]
            if not tokens or len(tokens) >= MAX_DECODE_TOKENS:
                raise ValueError("empty or truncated translation")
            # The source tokenizer does not know every English target token.
            value = self.tokenizer.decode_pieces(tokens).replace("▁", " ").strip()
            if not value or HAN.search(value):
                raise ValueError("translation is not English")
            translated.append(value)
        return " ".join(translated)

    def content(self, source):
        from .event_translation import KNOWN_TYPES
        types, description = source.get("event_types"), source.get("description")
        if (not isinstance(types, list) or len(types) > 100
                or any(not isinstance(x, str) or len(x) > 500 for x in types)
                or not isinstance(description, str) or len(description) > 10000):
            raise ValueError("input shape")
        labels = [KNOWN_TYPES[value] if value in KNOWN_TYPES else self.text(value) for value in types]
        prefix = ""
        for original, label in zip(types, labels):
            match = re.match(r"^\s*" + re.escape(original) + r"\s*[:：]\s*", description) if original else None
            if match:
                prefix, description = label + ": ", description[match.end():]
                break
        return {"event_types": labels,
                "description": prefix + self.text(description) if description else prefix.rstrip()}


def main():
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError("input limit")
        payload = json.loads(raw.decode("utf-8"))
        engine = OfflineTranslator(payload["model_dir"], payload.get("cpu_threads", 2))
        result = engine.content(payload["source"])
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
        return 0
    except Exception:
        # Event content and exception details must not enter service logs.
        sys.stderr.write("Local translation failed.\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
