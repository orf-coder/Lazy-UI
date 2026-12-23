"""Run the sample test set from the command line, on a temporary in-memory index.

    python -m evaluation.run                 answers and retrieval
    python -m evaluation.run --retrieval     retrieval only (much faster)

The dashboard at /evaluation.html runs the same measurements on your own documents.
"""

import argparse
import json
from pathlib import Path

from app.config import Settings
from app.evaluation import MODES, Evaluator
from app.extract import extract
from app.main import build_models
from app.models import OllamaLLM
from app.rag import RagPipeline
from evaluation.memory_store import MemoryStore

HERE = Path(__file__).parent
SCORES = ["hit_rate", "hit_first", "mrr", "faithful", "correct", "refused", "language", "median_seconds"]


def index_documents(pipeline: RagPipeline) -> None:
    for path in sorted((HERE / "documents").iterdir()):
        pages = extract(path.read_bytes(), path.suffix).pages
        pipeline.store.add_document(path.name, path.name, path.suffix, len(pages), path.name, "")
        pipeline.index(path.name, pages)
    for document in pipeline.store.list_documents():
        if document["status"] != "ready":
            raise SystemExit(f"Could not index {document['name']}: {document['message']}")


def table(rows: dict[str, dict], columns: list[str]) -> str:
    lines = ["| | " + " | ".join(columns) + " |", "|---" * (len(columns) + 1) + "|"]
    for name, row in rows.items():
        lines.append(f"| {name} | " + " | ".join(_format(row.get(c)) for c in columns) + " |")
    return "\n".join(lines)


def _format(value) -> str:
    if isinstance(value, dict):
        return f"{value['count'] / value['total']:.2f}" if value["total"] else "-"
    return "-" if value is None else f"{value:.2f}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--retrieval", action="store_true", help="measure retrieval only")
    parser.add_argument("--output", type=Path, help="also write the full run to this JSON file")
    arguments = parser.parse_args()

    settings = Settings.from_env()
    pipeline = RagPipeline(MemoryStore(), *build_models(settings), settings)
    judge = OllamaLLM(settings, settings.judge_model) if settings.judge_model else pipeline.llm
    index_documents(pipeline)
    cases = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    modes = MODES | {"vector_rerank": {"use_keywords": False, "use_reranker": True}}
    run = Evaluator(pipeline, judge).run(cases, not arguments.retrieval, modes)
    if run["status"] != "done":
        raise SystemExit(run["message"])

    print(f"{run['question_count']} questions, {len(run['failures'])} failures\n\n{table(run['modes'], SCORES)}")
    by_type = {mode: scores["by_type"] for mode, scores in run["modes"].items()}
    print(f"\nHit rate by question type\n\n{table(by_type, list(by_type['vector']))}")
    print(f"\nRoman Urdu questions, by the form that is searched\n\n{table(run['roman_forms'], [*SCORES[:3], SCORES[-1]])}")
    if arguments.output:
        arguments.output.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
