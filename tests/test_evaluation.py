import pytest

from app.evaluation import Evaluator, evidence_rank, in_language


def case(question, evidence="", answer="", type="english", document="a.txt"):
    return {"type": type, "question": question, "document": document, "evidence": evidence, "answer": answer}


GOOD = case("What did the pump cost?", "pump cost 500", "500 rupees")
ROMAN = case("pani ki bachat kitni hui?", "saving was 42", "42", "roman")
NONE = case("Who is the director?", type="unanswerable", document="")


@pytest.fixture
def evaluator(pipeline, add):
    add("a", "The pump cost 500 rupees.", "The water saving was 42 percent.")
    return Evaluator(pipeline, pipeline.llm)


def test_scores_for_every_mode_and_roman_form(evaluator):
    run = evaluator.run([GOOD, ROMAN, NONE], with_answers=True)
    assert run["status"] == "done" and run["done"] == run["total"] == 3 * 3 + 3
    assert set(run["modes"]) == {"vector", "hybrid", "hybrid_rerank"}
    assert set(run["roman_forms"]) == {"typed", "urdu", "english"}
    scores = run["modes"]["hybrid_rerank"]
    assert scores["hit_rate"] == {"count": 2, "total": 2}
    assert scores["refused"] == {"count": 1, "total": 1}
    assert scores["median_seconds"] >= 0


def replying(pipeline, answer, verdict="SUPPORTED"):
    """A model that gives a fixed answer and a judge that gives a fixed verdict."""
    pipeline.llm.chat = lambda system, user: verdict if '"statement"' in user else (
        "INCORRECT" if '"expected"' in user else answer
    )


@pytest.mark.parametrize(
    "item, answer, verdict, reasons",
    [
        (GOOD, "It cost 900 rupees [1].", "UNSUPPORTED", {"incorrect", "unsupported"}),
        (GOOD, "NOT_FOUND", "", {"refused"}),
        (GOOD, "قیمت 900 روپے تھی [1]۔", "SUPPORTED", {"incorrect", "wrong_language"}),
        (NONE, "Ali is the director [1].", "UNSUPPORTED", {"should_refuse", "unsupported"}),
        (case("What did the pump cost?", "saving was 42", "x", document="b.txt"), "", "", set()),
    ],
)
def test_failures_say_what_went_wrong(evaluator, item, answer, verdict, reasons):
    replying(evaluator.pipeline, answer, verdict)
    run = evaluator.run([item], with_answers=True)
    if not reasons:
        assert run["status"] == "failed" and run["skipped"][0]["reason"] == "document_missing"
        return
    assert set(run["failures"][0]["reasons"]) == reasons


def test_broken_cases_are_reported_not_scored(evaluator):
    broken = case("Q?", "text that is not there", "x")
    assert evaluator.problems([GOOD, broken]) == ["", "passage_missing"]
    run = evaluator.run([GOOD, broken], with_answers=False)
    assert run["question_count"] == 1 and len(run["skipped"]) == 1
    assert run["modes"]["vector"]["hit_rate"]["total"] == 1


def test_run_can_be_stopped(evaluator):
    run = evaluator.run([GOOD, NONE], with_answers=False, on_progress=lambda run: False)
    assert (run["status"], run["done"]) == ("stopped", 1)


def test_wrong_document_is_not_a_hit(evaluator):
    passages = evaluator.pipeline.retrieve(GOOD["question"], ["a"])
    assert evidence_rank(GOOD, passages) == 1
    assert evidence_rank(GOOD | {"document": "other.txt"}, passages) == 0


def test_answer_language():
    assert in_language("Bachat 42 percent hui.", "roman")
    assert not in_language("The saving was 42 percent.", "roman")
    assert not in_language("بچت 42 فیصد ہوئی۔", "en")


def test_scores_without_any_question_are_empty_not_zero():
    from app.evaluation import summarise

    scores = summarise([{"case_type": "unanswerable", "seconds": 1, "refused": True}])
    assert scores["hit_rate"]["total"] == scores["faithful"]["total"] == 0  # the dashboard shows "–"
    assert scores["mrr"] is None and scores["by_type"] == {} and scores["refused"] == {"count": 1, "total": 1}
