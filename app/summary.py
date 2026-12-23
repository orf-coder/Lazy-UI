"""Whole-paper summaries: read every passage in parts, combine the notes, check every statement."""

import json
import logging
import re
from typing import Callable

from . import prompts
from .errors import UserError
from .models import PromptTooLong, ReplyCutOff
from .rag import RagPipeline, as_source
from .store import Passage
from .text import detect_language, normalize

log = logging.getLogger(__name__)

FIELDS = tuple(prompts.SUMMARY_FIELDS)
NOTES_VERSION = 1  # raise it when the reading prompt changes, so old notes are not reused


class UnusableReply(Exception):
    """The model's reply was not in the requested form."""


# A smaller request can succeed after any of these.
_TRY_SMALLER = (PromptTooLong, ReplyCutOff, UnusableReply)

# A point is {"text": str, "passages": [positions in the paper]}.
Report = Callable[[str, int, int], None]  # stage, done, total


class Summarizer:
    def __init__(self, pipeline: RagPipeline):
        self.pipeline = pipeline
        self.store = pipeline.store
        self.settings = pipeline.settings

    def saved(self, document_id: str, language: str) -> dict | None:
        return self.store.get_paper_record(document_id, f"summary:{self.resolve(document_id, language)}")

    def resolve(self, document_id: str, language: str) -> str:
        """An empty language means the paper's own."""
        return language or detect_language(" ".join(p.text for p in self.store.list_passages(document_id)[:20]))

    def summarize(self, document: dict, language: str, report: Report, again: bool = False) -> dict:
        """The saved summary, or a new one. `report` may raise to stop; finished reading is kept."""
        id = document["id"]
        language = self.resolve(id, language)
        if not again and (summary := self.saved(id, language)):
            return summary

        passages = self.store.list_passages(id)
        notes = self._read(id, passages, report, again)
        fields = {}
        for done, field in enumerate(FIELDS):
            report("combining", done, len(FIELDS))
            found = notes["fields"][field] or self._look_again(id, passages, field)
            fields[field] = self._combine(field, found, language) if found else []

        total, checked, removed = sum(map(len, fields.values())), 0, 0
        result = {}
        for field, points in fields.items():
            kept = []
            for point in points:
                report("checking", checked, total)
                checked += 1
                if self._is_supported(point, passages):
                    sources = [as_source(n + 1, passages[n], True) for n in point["passages"]]
                    kept.append({"text": point["text"], "sources": sources})
            removed += len(points) - len(kept)
            state = "stated" if kept else "unconfirmed" if points else "not_stated"
            result[field] = {"state": state, "points": kept}

        with_text = {p.page for p in passages}
        summary = {
            "document_id": id,
            "document_name": document["name"],
            "extension": document["extension"],
            "language": language,
            "model": self.settings.llm_model,
            "pages": document["pages"],
            "passages": len(passages),
            "empty_pages": [n for n in range(1, document["pages"] + 1) if n not in with_text],
            "unread_pages": sorted({passages[n].page for n in notes["unread"]}),
            "removed": removed,
            "fields": result,
        }
        self._save(id, f"summary:{language}", summary)
        return summary

    # Reading: every passage goes into exactly one part, in order

    def _read(self, id: str, passages: list[Passage], report: Report, again: bool) -> dict:
        key = {"model": self.settings.llm_model, "version": NOTES_VERSION, "passages": len(passages)}
        notes = None if again else self.store.get_paper_record(id, "notes")
        if not notes or notes["key"] != key:
            notes = {"key": key, "done": 0, "unread": [], "fields": {field: [] for field in FIELDS}}

        while (start := notes["done"]) < len(passages):
            report("reading", start, len(passages))
            end = start
            size = 0
            while end < len(passages) and (end == start or size + tokens(passages[end].text) <= self.settings.part_tokens):
                size += tokens(passages[end].text)
                end += 1
            found, unread = self._extract(passages, list(range(start, end)), FIELDS)
            for field in FIELDS:
                notes["fields"][field] += found[field]
            notes["unread"] += unread
            notes["done"] = end
            self._save(id, "notes", notes)
        return notes

    def _extract(self, passages: list[Passage], numbers: list[int], fields: tuple) -> tuple[dict, list[int]]:
        """Notes for each field, and the passages that could not be read."""
        if not numbers:
            return {field: [] for field in fields}, []
        data = [{"number": n + 1, "text": passages[n].text} for n in numbers]
        try:
            reply = self._ask(prompts.extract_system(fields), prompts.as_data(passages=data), fields)
            return {field: _valid_points(reply[field], set(numbers)) for field in fields}, []
        except _TRY_SMALLER as error:
            if len(numbers) == 1:
                log.warning("A passage on page %s could not be read: %r", passages[numbers[0]].page, error)
                return {field: [] for field in fields}, numbers
        half = len(numbers) // 2
        first, unread_first = self._extract(passages, numbers[:half], fields)
        second, unread_second = self._extract(passages, numbers[half:], fields)
        return {field: first[field] + second[field] for field in fields}, unread_first + unread_second

    def _look_again(self, id: str, passages: list[Passage], field: str) -> list[dict]:
        """Before calling something "not stated", search the paper for it directly."""
        position = {p.chunk_id: n for n, p in enumerate(passages)}
        found = self.pipeline.retrieve(prompts.SUMMARY_FIELDS[field], [id])
        return self._extract(passages, sorted(position[p.chunk_id] for p in found), (field,))[0][field]

    # Combining and checking

    def _combine(self, field: str, notes: list[dict], language: str) -> list[dict]:
        """Merge notes that repeat each other, in the summary's language, keeping their passages."""
        while True:
            groups = _groups(notes, self.settings.part_tokens)
            merged = [point for group in groups for point in self._merge(field, group, language)]
            if len(groups) == 1 or len(merged) >= len(notes):
                return merged
            notes = merged

    def _merge(self, field: str, notes: list[dict], language: str) -> list[dict]:
        data = [{"text": n["text"], "passages": [p + 1 for p in n["passages"]]} for n in notes]
        try:
            reply = self._ask(prompts.combine_system(field, language), prompts.as_data(notes=data), ("points",))
            points = _valid_points(reply["points"], {p for n in notes for p in n["passages"]})
            if points:
                return points
        except _TRY_SMALLER as error:
            log.warning("Notes on %s could not be merged: %r", field, error)
        if len(notes) == 1:
            return notes
        half = len(notes) // 2
        return self._merge(field, notes[:half], language) + self._merge(field, notes[half:], language)

    def _is_supported(self, point: dict, passages: list[Passage]) -> bool:
        cited = [passages[n] for n in point["passages"]]
        if not numbers_in(point["text"]) <= numbers_in(" ".join(p.text for p in cited)):
            return False
        data = [{"document": p.document_name, "text": p.text} for p in cited]
        try:
            verdict = self.pipeline.llm.chat(prompts.JUDGE, prompts.as_data(passages=data, statement=point["text"]))
        except (PromptTooLong, ReplyCutOff):
            return False
        return verdict.strip().upper().startswith("SUPPORTED")

    def _ask(self, system: str, user: str, keys: tuple) -> dict:
        reply = self.pipeline.llm.chat(system, user, prompts.points_schema(keys), max_tokens=2000)
        try:
            data = json.loads(reply)
        except json.JSONDecodeError:
            raise UnusableReply("not JSON")
        if not isinstance(data, dict) or not all(isinstance(data.get(key), list) for key in keys):
            raise UnusableReply("missing parts")
        return data

    def _save(self, id: str, kind: str, data: dict) -> None:
        if not self.store.save_paper_record(id, kind, data):
            raise UserError("This document was deleted.", 404)


def tokens(text: str) -> int:
    """A cautious guess: Urdu takes far more tokens per letter than English."""
    ascii_count = sum(c.isascii() for c in text)
    return round(ascii_count / 3 + (len(text) - ascii_count) / 1.3)


def numbers_in(text: str) -> set[str]:
    """Numbers as plain digits, so "۴۲" matches "42" and "95,000" matches "95000"."""
    plain = re.sub(r"(?<=\d)[,٬،](?=\d{3})", "", normalize(text))
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in re.findall(r"\d+(?:\.\d+)?", plain)}


def _valid_points(points: list, allowed: set[int]) -> list[dict]:
    """Drop anything without text or without a passage that was really shown to the model."""
    valid = []
    for point in points:
        if not isinstance(point, dict) or not isinstance(point.get("passages"), list):
            continue
        text = " ".join(str(point.get("text") or "").split())
        cited = sorted({n - 1 for n in point["passages"] if isinstance(n, int)} & allowed)
        if text and cited:
            valid.append({"text": text, "passages": cited})
    return valid


def _groups(notes: list[dict], limit: int) -> list[list[dict]]:
    groups, size = [[]], 0
    for note in notes:
        cost = tokens(note["text"]) + 15
        if groups[-1] and size + cost > limit:
            groups.append([])
            size = 0
        groups[-1].append(note)
        size += cost
    return groups
