"""Fake models for the tests. The app itself never uses them.

They match words, with a small English, Urdu and Roman Urdu word list. They show that
the code works and say nothing about real answer quality.
"""

import json
import math
import re
import zlib

from app.chunking import split_sentences
from app.models import PromptTooLong
from app.prompts import NOT_FOUND
from app.text import normalize, search_tokens

# Urdu, English, and Roman Urdu where the test questions need it.
_WORDS = """
آبپاشی irrigation|پانی water pani|آم mango aam|باغ orchard|باغات orchard baghat|بچت saving bachat|لاگت cost lagat
پیداوار yield|کسان farmer|کسانوں farmer|استاد teacher ustad|اساتذہ teacher|تربیت training tarbiyat|طلبہ student
سکول school|سکولوں school|ریاضی mathematics|کلینک clinic|مریض patient|مریضوں patient|ویکسین vaccine|درجہ temperature
حرارت temperature|بیٹری battery|شمسی solar|ٹماٹر tomato|ٹماٹروں tomato|سینسر sensor|سینسرز sensor|دریا river
سیلاب flood|لائبریری library|کتاب book kitab|کتابیں book|جرمانہ fine jurmana|رکنیت membership|دن day din|ہفتے week
گھنٹے hour|نمونے sample|مدت duration|اوقات hours|انتباہ warning|سرد cold|گودام storage|ذخیرہ storage|ضیاع loss
نقصان loss nuqsan|غلط false ghalat|نتیجہ result nateeja
"""
_ROWS = [row.split() for row in re.split(r"[|\n]", _WORDS) if row.strip()]
_TRANSLATE = {normalize(row[0]): row[1] for row in _ROWS}
_ROMAN = {row[2]: {"urdu": row[0], "english": row[1]} for row in _ROWS if len(row) == 3}
_DIMENSIONS = 1024


def concepts(text: str) -> set[str]:
    words = (_TRANSLATE.get(t, t) for t in search_tokens(text))
    return {re.sub(r"(?<=\w{3})(?:ings?|ed|es|s)$", "", w) for w in words}


class FakeEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * _DIMENSIONS
        for word in concepts(text):
            vector[zlib.crc32(word.encode()) % _DIMENSIONS] += 1
        length = math.sqrt(sum(v * v for v in vector)) or 1
        return [v / length for v in vector]


class FakeReranker:
    def score(self, question: str, texts: list[str]) -> list[float]:
        wanted = concepts(question)
        return [len(wanted & concepts(text)) / (len(wanted) or 1) for text in texts]


# Words that mark a sentence as belonging to a part of a summary.
_CUES = {
    "question": ("we asked", "ہمارا سوال"),
    "method": ("we used", "ہم نے طریقہ"),
    "data": ("the sample", "نمونے میں"),
    "results": ("we found", "ہمیں معلوم ہوا"),
    "limitations": ("a limitation", "اس تحقیق کی حد"),
}


class FakeLLM:
    """Quotes the best-matching sentence. It cannot translate, summarise or reason."""

    def __init__(self, max_chars: int = 10**9):
        self.max_chars = max_chars  # refuses longer prompts, as a real context limit does
        self.calls: list[tuple[str, dict]] = []

    def chat(self, system: str, user: str, schema: dict | None = None, max_tokens: int = 1200) -> str:
        if len(user) > self.max_chars:
            raise PromptTooLong()
        data = json.loads(user)
        self.calls.append((system, data))
        if schema:
            return json.dumps(self.points(schema["required"], data), ensure_ascii=False)
        if "follow_up" in data:
            subject = " ".join(sorted(concepts(data["conversation"][-1]["question"])))
            return re.sub(r"\b(it|us)\b", subject, data["follow_up"])
        if "text" in data:
            form = "urdu" if "Urdu, in Urdu script" in system else "english"
            words = re.findall(r"\w+", data["text"].lower())
            return " ".join(_ROMAN[w][form] if w in _ROMAN else w for w in words)
        if "expected" in data:
            return "CORRECT" if concepts(data["expected"]) <= concepts(data["answer"]) else "INCORRECT"
        if "statement" in data:
            known = set().union(*(concepts(p["text"]) for p in data["passages"]))
            statement = re.sub(r"\[\d+\]", "", data["statement"])
            return "SUPPORTED" if concepts(statement) <= known else "UNSUPPORTED"

        wanted = concepts(data["question"])
        best: dict[str, tuple[float, str]] = {}
        for passage in data["passages"]:
            for sentence in split_sentences(passage["text"]):
                score = len(wanted & concepts(sentence)) / (len(wanted) or 1)
                group = passage["document"] if "comparison" in system else ""
                if score >= 0.5 and score > best.get(group, (0, ""))[0]:
                    prefix = f"{group}: " if group else ""
                    best[group] = (score, f"{prefix}{sentence} [{passage['number']}]")
        return "\n\n".join(text for _, text in best.values()) or NOT_FOUND

    def points(self, keys: list[str], data: dict) -> dict:
        if "notes" in data:
            merged: dict[str, set] = {}
            for note in data["notes"]:
                merged.setdefault(note["text"], set()).update(note["passages"])
            return {"points": [{"text": text, "passages": sorted(numbers)} for text, numbers in merged.items()]}
        return {
            key: [
                {"text": sentence, "passages": [passage["number"]]}
                for passage in data["passages"]
                for sentence in split_sentences(passage["text"])
                if sentence.lower().startswith(_CUES[key])
            ]
            for key in keys
        }
