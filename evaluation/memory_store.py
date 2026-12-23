"""A temporary index for the command-line evaluation and the tests, so neither touches your library.

Same methods and ranking formulas as PostgresStore, which the app always uses.
"""

import copy
import math
import uuid
from datetime import datetime, timezone

from app.store import Chunk, Passage


class MemoryStore:
    def __init__(self):
        self._documents: dict[str, dict] = {}
        self._chunks: list[tuple[Passage, Chunk]] = []
        self._history: dict[str, dict] = {}
        self._records: dict[tuple[str, str], dict] = {}
        self._paper_records: dict[tuple[str, str], dict] = {}
        self._next_chunk_id = 1

    # Documents

    def add_document(self, id: str, name: str, extension: str, pages: int, sha256: str, message: str) -> None:
        self._documents[id] = {
            "id": id,
            "name": name,
            "extension": extension,
            "pages": pages,
            "sha256": sha256,
            "status": "indexing",
            "message": message,
            "created_at": _now(),
        }

    def set_failed(self, id: str, message: str) -> None:
        if id in self._documents:
            self._documents[id] |= {"status": "failed", "message": message}

    def finish_document(self, id: str, chunks: list[Chunk]) -> None:
        """Store the chunks and mark the document ready, together."""
        document = self._documents[id]
        for chunk in chunks:
            passage = Passage(self._next_chunk_id, id, document["name"], document["extension"], chunk.page, chunk.text)
            self._chunks.append((passage, chunk))
            self._next_chunk_id += 1
        document["status"] = "ready"

    def list_documents(self) -> list[dict]:
        return sorted(self._documents.values(), key=lambda d: d["created_at"], reverse=True)

    def delete_document(self, id: str) -> None:
        self._documents.pop(id, None)
        self._chunks = [pair for pair in self._chunks if pair[0].document_id != id]
        self._paper_records = {k: v for k, v in self._paper_records.items() if k[0] != id}

    def list_passages(self, document_id: str) -> list[Passage]:
        return [passage for passage, _ in self._chunks if passage.document_id == document_id]

    # Work saved for one paper, and deleted with it: "notes" or "summary:<language>"

    def save_paper_record(self, document_id: str, kind: str, data: dict) -> bool:
        if document_id in self._documents:
            self._paper_records[document_id, kind] = copy.deepcopy(data)
        return document_id in self._documents

    def get_paper_record(self, document_id: str, kind: str) -> dict | None:
        return copy.deepcopy(self._paper_records.get((document_id, kind)))

    # Search

    def vector_search(self, vector: list[float], document_ids: list[str], limit: int) -> list[Passage]:
        scored = [
            (sum(a * b for a, b in zip(vector, chunk.vector)), passage)
            for passage, chunk in self._chunks
            if passage.document_id in document_ids
        ]
        return _best(scored, limit)

    def keyword_search(self, tokens: list[str], document_ids: list[str], limit: int) -> list[Passage]:
        """Rank by the summed rarity (IDF) of the question's words found in each chunk."""
        scope = [(p, set(c.tokens)) for p, c in self._chunks if p.document_id in document_ids]
        weights = {}
        for token in tokens:
            count = sum(token in words for _, words in scope)
            if count:
                weights[token] = math.log(1 + len(scope) / count)
        scored = [(sum(w for t, w in weights.items() if t in words), p) for p, words in scope]
        return _best([pair for pair in scored if pair[0] > 0], limit)

    # History

    def add_history(self, result: dict) -> dict:
        entry = {"id": str(uuid.uuid4()), "created_at": _now(), "result": result}
        self._history[entry["id"]] = entry
        return entry

    def list_history(self, limit: int = 100) -> list[dict]:
        return list(reversed(self._history.values()))[:limit]

    # A conversation is the entries that share a conversation_id. Entries saved before
    # conversations existed have none, and each is a conversation of its own.

    def list_conversations(self, limit: int = 100) -> list[dict]:
        """Newest first, each with its first question."""
        found: dict[str, dict] = {}
        for entry in self._history.values():
            id = _conversation(entry)
            first = found.pop(id, {"id": id, "turns": 0, "question": entry["result"]["question"]})
            found[id] = first | {"turns": first["turns"] + 1, "created_at": entry["created_at"]}
        return list(reversed(found.values()))[:limit]

    def get_conversation(self, id: str) -> list[dict]:
        return [entry for entry in self._history.values() if _conversation(entry) == id]

    def delete_conversation(self, id: str) -> None:
        self._history = {key: entry for key, entry in self._history.items() if _conversation(entry) != id}

    def delete_history(self, id: str) -> None:
        self._history.pop(id, None)

    # Other saved items: kind is "case" or "run" (evaluation), or "review" (a review table)

    def save_record(self, kind: str, id: str, data: dict) -> None:
        created_at = self._records.get((kind, id), {}).get("created_at") or _now()
        self._records[kind, id] = {"id": id, "created_at": created_at, "data": copy.deepcopy(data)}

    def list_records(self, kind: str) -> list[dict]:
        """Oldest first."""
        return [copy.deepcopy(r) for (k, _), r in list(self._records.items()) if k == kind]

    def delete_record(self, kind: str, id: str) -> None:
        self._records.pop((kind, id), None)


def _conversation(entry: dict) -> str:
    return entry["result"].get("conversation_id") or entry["id"]


def _best(scored: list[tuple[float, Passage]], limit: int) -> list[Passage]:
    ranked = sorted(scored, key=lambda pair: (-pair[0], pair[1].chunk_id))
    return [passage for _, passage in ranked[:limit]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
