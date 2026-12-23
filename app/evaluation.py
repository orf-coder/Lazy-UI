"""Measure the pipeline on a test set: retrieval, faithfulness, refusals and response time."""

import logging
import re
import statistics
import time

from .chunking import split_sentences
from .errors import UserError
from .prompts import JUDGE, JUDGE_ANSWER, as_data
from .rag import RagPipeline
from .text import detect_language, has_roman_urdu, squash

log = logging.getLogger(__name__)

TYPES = ("english", "urdu", "roman", "cross", "unanswerable")
MODES = {
    "vector": {"use_keywords": False, "use_reranker": False},
    "hybrid": {"use_keywords": True, "use_reranker": False},
    "hybrid_rerank": {"use_keywords": True, "use_reranker": True},
}
ROMAN_FORMS = ("typed", "urdu", "english")


class Evaluator:
    def __init__(self, pipeline: RagPipeline, judge):
        self.pipeline = pipeline
        self.judge = judge

    def problems(self, cases: list[dict]) -> list[str]:
        """Why each case can't be used, or an empty string. Broken cases would look like failures."""
        documents = {d["name"]: d["id"] for d in self.pipeline.store.list_documents() if d["status"] == "ready"}
        texts: dict[str, list[str]] = {}

        def problem(case: dict) -> str:
            if case["type"] == "unanswerable":
                return ""
            name = case["document"]
            if name not in documents:
                return "document_missing"
            if name not in texts:
                texts[name] = [squash(p.text) for p in self.pipeline.store.list_passages(documents[name])]
            wanted = squash(case["evidence"])
            return "" if wanted and any(wanted in text for text in texts[name]) else "passage_missing"

        return [problem(case) for case in cases]

    def run(self, cases: list[dict], with_answers: bool, modes: dict = MODES, on_progress=lambda run: True) -> dict:
        """Run every case in every mode. Stops early when on_progress returns False."""
        settings = self.pipeline.settings
        problems = self.problems(cases)
        usable = [c for c, problem in zip(cases, problems) if not problem]
        roman = [c for c in usable if detect_language(c["question"]) == "roman" and c["type"] != "unanswerable"]
        run = {
            "status": "running",
            "message": "",
            "done": 0,
            "total": len(usable) * len(modes) + len(roman) * len(ROMAN_FORMS),
            "with_answers": with_answers,
            "settings": {
                "answer_model": settings.llm_model,
                "judge_model": settings.judge_model or settings.llm_model,
                "embedding_model": settings.embedding_model,
                "reranker_model": settings.reranker_model,
                "passages_kept": settings.keep,
                "roman_query": settings.roman_query,
            },
            "question_count": len(usable),
            "skipped": [{"question": c["question"], "reason": p} for c, p in zip(cases, problems) if p],
            "modes": {},
            "roman_forms": {},
            "failures": [],
        }
        ids = [d["id"] for d in self.pipeline.store.list_documents() if d["status"] == "ready"]

        def finished_one() -> bool:
            run["done"] += 1
            return on_progress(run)

        try:
            if not usable:
                raise UserError("No question can be run. Check that their documents are uploaded.")
            self._warm_up(usable[0]["question"], ids, with_answers)
            for mode, options in modes.items():
                results = []
                for case in usable:
                    results.append(self._run_case(case, ids, options, with_answers))
                    run["modes"][mode] = summarise(results)
                    if results[-1]["reasons"]:
                        run["failures"].append({"mode": mode, **case, **results[-1]})
                    if not finished_one():
                        return run | {"status": "stopped"}
            for form in ROMAN_FORMS if roman else ():
                results = []
                for case in roman:
                    results.append(self._run_retrieval(case, ids, MODES["hybrid_rerank"], form))
                    run["roman_forms"][form] = summarise(results)
                    if not finished_one():
                        return run | {"status": "stopped"}
            return run | {"status": "done"}
        except Exception as error:
            log.exception("Evaluation failed")
            message = str(error) if isinstance(error, UserError) else "The run failed. See the server log for details."
            return run | {"status": "failed", "message": message}

    def _warm_up(self, question: str, ids: list[str], with_answers: bool) -> None:
        """Load every model first, so the first mode isn't charged for it."""
        passages = self.pipeline.retrieve(question, ids)
        if with_answers:
            self.pipeline.generate(question, passages)

    def _run_retrieval(self, case: dict, ids: list[str], options: dict, form: str = "") -> dict:
        started = time.perf_counter()
        query = self.pipeline.search_text(case["question"], form)
        passages = self.pipeline.retrieve(query, ids, **options)
        result = {"case_type": case["type"], "searched_as": query, "reasons": []}
        result["seconds"] = time.perf_counter() - started
        result["passages"] = passages
        if case["type"] != "unanswerable":
            result["rank"] = evidence_rank(case, passages)
            if not result["rank"]:
                result["reasons"].append("not_retrieved")
        return result

    def _run_case(self, case: dict, ids: list[str], options: dict, with_answers: bool) -> dict:
        result = self._run_retrieval(case, ids, options)
        passages = result.pop("passages")
        if not with_answers:
            return result

        started = time.perf_counter()
        reply = self.pipeline.generate(case["question"], passages)
        result["seconds"] += time.perf_counter() - started
        result |= {"reply": reply["answer"], "found": reply["found"]}
        reasons = result["reasons"]

        if case["type"] == "unanswerable":
            result["refused"] = not reply["found"]
            if reply["found"]:
                reasons.append("should_refuse")
        else:
            result["correct"] = reply["found"] and self._is_correct(case, reply["answer"])
            if not reply["found"]:
                reasons.append("refused")
            elif not result["correct"]:
                reasons.append("incorrect")
        if reply["found"]:
            verdicts = self._check_sentences(reply)
            result["sentences"] = len(verdicts)
            result["unsupported"] = [sentence for sentence, supported in verdicts if not supported]
            result["language_ok"] = in_language(reply["answer"], reply["language"])
            if result["unsupported"]:
                reasons.append("unsupported")
            if not result["language_ok"]:
                reasons.append("wrong_language")
        return result

    def _is_correct(self, case: dict, answer: str) -> bool:
        answer = re.sub(r"\[\d+\]", "", answer)
        data = as_data(question=case["question"], expected=case["answer"], answer=answer)
        return self.judge.chat(JUDGE_ANSWER, data).strip().upper().startswith("CORRECT")

    def _check_sentences(self, reply: dict) -> list[tuple[str, bool]]:
        """Check each sentence against the passages it cites, or all of them if it cites none."""
        text = re.sub(r"([.!?؟۔])\s*((?:\[\d+\])+)", r" \2\1", reply["answer"])  # keep citations with their sentence
        verdicts = []
        for sentence in split_sentences(text):
            numbers = {int(n) for n in re.findall(r"\[(\d+)\]", sentence)}
            passages = [
                {"document": s["document_name"], "text": s["text"]}
                for s in reply["sources"]
                if not numbers or s["number"] in numbers
            ]
            verdict = self.judge.chat(JUDGE, as_data(passages=passages, statement=sentence))
            verdicts.append((sentence, verdict.strip().upper().startswith("SUPPORTED")))
        return verdicts


def evidence_rank(case: dict, passages: list) -> int:
    """Position of the first passage containing the expected text, or 0 if none does."""
    wanted = squash(case["evidence"])
    for rank, passage in enumerate(passages, 1):
        if passage.document_name == case["document"] and wanted in squash(passage.text):
            return rank
    return 0


def in_language(answer: str, language: str) -> bool:
    is_urdu_script = detect_language(answer) == "ur"
    if language == "roman":
        return not is_urdu_script and has_roman_urdu(answer)
    return is_urdu_script == (language == "ur")


def summarise(results: list[dict]) -> dict:
    """Each score is stored as a count and a total, so small samples stay visible."""
    ranks = [r["rank"] for r in results if "rank" in r]
    seconds = [r["seconds"] for r in results]
    checked = [r for r in results if "sentences" in r]
    sentences = sum(r["sentences"] for r in checked)
    by_type = {}
    for type in TYPES:
        found = [r["rank"] > 0 for r in results if r["case_type"] == type and "rank" in r]
        if found:
            by_type[type] = _share(found)
    return {
        "hit_rate": _share([rank > 0 for rank in ranks]),
        "hit_first": _share([rank == 1 for rank in ranks]),
        "mrr": round(sum(1 / rank for rank in ranks if rank) / len(ranks), 3) if ranks else None,
        "faithful": {"count": sentences - sum(len(r["unsupported"]) for r in checked), "total": sentences},
        "correct": _share([r["correct"] for r in results if "correct" in r]),
        "refused": _share([r["refused"] for r in results if "refused" in r]),
        "language": _share([r["language_ok"] for r in checked]),
        "median_seconds": round(statistics.median(seconds), 3),
        "slowest_seconds": round(max(seconds), 3),
        "by_type": by_type,
    }


def _share(values: list[bool]) -> dict:
    return {"count": sum(values), "total": len(values)}
