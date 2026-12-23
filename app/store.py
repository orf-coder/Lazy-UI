"""Records shared by the pipeline and the database store."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Chunk:
    page: int
    text: str
    tokens: list[str]
    vector: list[float]


@dataclass(frozen=True)
class Passage:
    chunk_id: int
    document_id: str
    document_name: str
    extension: str
    page: int
    text: str
