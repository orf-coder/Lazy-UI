"""Settings. Every field can be overridden with a LAZY_<FIELD> environment variable."""

import os
from dataclasses import dataclass, fields
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("data")
    max_upload_mb: int = 50
    allowed_hosts: str = "localhost,127.0.0.1"

    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    model_device: str = "cpu"
    llm_model: str = "qwen3:8b"
    judge_model: str = ""  # used by the evaluation only; empty means llm_model
    ollama_url: str = "http://localhost:11434"
    context_tokens: int = 8192

    # How a Roman Urdu question is searched: "typed", "urdu" or "english". The
    # evaluation dashboard compares all three on your documents.
    roman_query: str = "english"

    chunk_chars: int = 900
    overlap_chars: int = 200
    candidates: int = 20  # taken from each search, and passed to the reranker
    keep: int = 5  # passages given to the language model
    keep_per_paper: int = 3  # the same, for each paper in a comparison

    follow_up_turns: int = 4  # earlier turns used to understand a follow-up question

    # Whole-paper summaries read this many (estimated) tokens at a time. It must leave
    # room in context_tokens for the instructions and a 2000-token reply.
    part_tokens: int = 3000

    def __post_init__(self):
        if self.roman_query not in ("typed", "urdu", "english"):
            raise ValueError("LAZY_ROMAN_QUERY must be typed, urdu or english")

    @classmethod
    def from_env(cls) -> "Settings":
        values = {}
        for field in fields(cls):
            raw = os.environ.get(f"LAZY_{field.name.upper()}")
            if raw:
                values[field.name] = field.type(raw)
        return cls(**values)
