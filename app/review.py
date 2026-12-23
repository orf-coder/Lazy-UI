"""Literature review table: one row per paper, built from the checked summaries."""

from .rag import RagPipeline
from .summary import Summarizer

COLUMNS = ("method", "data", "results", "limitations")


class Reviewer:
    def __init__(self, pipeline: RagPipeline, summarizer: Summarizer):
        self.store = pipeline.store
        self.summarizer = summarizer

    def build(self, id: str, documents: list[dict], language: str, report) -> dict:
        """Papers already summarised in this language are reused, so only new ones take time."""
        rows = []
        for n, document in enumerate(documents, 1):

            def report_paper(stage: str, done: int, total: int) -> None:
                report(stage, done, total, paper=n, papers=len(documents))

            rows.append(_row(self.summarizer.summarize(document, language, report_paper)))
        review = {"language": language, "rows": rows}
        self.store.save_record("review", id, review)
        return review


def _row(summary: dict) -> dict:
    keep = ("document_id", "document_name", "extension", "model", "empty_pages", "unread_pages")
    return {key: summary[key] for key in keep} | {"cells": {c: summary["fields"][c] for c in COLUMNS}}
