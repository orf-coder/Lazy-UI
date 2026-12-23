import json

import pytest

from app.jobs import Jobs, Stopped
from app.models import ReplyCutOff
from app.summary import FIELDS, Summarizer, numbers_in
from tests.fakes import FakeLLM
from tests.long_papers import ENGLISH, FIELD_PAGES, URDU, long_paper


@pytest.fixture
def summarize(pipeline):
    def run(id: str, language: str = "", llm=None, again: bool = False, report=lambda *a: None) -> dict:
        pipeline.llm = llm or pipeline.llm
        document = next(d for d in pipeline.store.list_documents() if d["id"] == id)
        return Summarizer(pipeline).summarize(document, language, report, again)

    return run


def texts(summary: dict, field: str) -> list[str]:
    return [p["text"] for p in summary["fields"][field]["points"]]


@pytest.mark.parametrize("language, facts", [("en", ENGLISH), ("ur", URDU)])
@pytest.mark.parametrize("max_chars", [10**9, 2500])
def test_long_paper_is_read_completely_and_cited_to_the_right_pages(pipeline, add, summarize, language, facts, max_chars):
    id = add("long", *long_paper(language))
    llm = FakeLLM(max_chars)  # the small limit forces parts to be split and read again
    summary = summarize(id, llm=llm)

    passages = pipeline.store.list_passages(id)
    read = {p["text"] for system, data in llm.calls if "take notes" in system for p in data["passages"]}
    assert read == {p.text for p in passages}
    assert summary["language"] == language and summary["passages"] == len(passages) > 150
    assert summary["empty_pages"] == summary["unread_pages"] == [] and summary["removed"] == 0
    for field, page in FIELD_PAGES.items():
        assert texts(summary, field) == [facts[page]]
        sources = summary["fields"][field]["points"][0]["sources"]
        assert {s["page"] for s in sources} == {page}
        assert all(facts[page] in s["text"] for s in sources)


def test_missing_parts_are_not_stated_after_a_second_look(add, summarize):
    id = add("short", "We found 5 birds.")
    llm = FakeLLM()
    summary = summarize(id, llm=llm)
    assert summary["fields"]["results"]["state"] == "stated"
    assert summary["fields"]["limitations"] == {"state": "not_stated", "points": []}
    looked_again = [s for s, _ in llm.calls if "take notes" in s and '"limitations"' in s and '"results"' not in s]
    assert looked_again


class Inventor(FakeLLM):
    """Changes a number while combining, and cites a passage it was never shown."""

    def points(self, keys, data):
        reply = super().points(keys, data)
        if "notes" in data:
            reply["points"] = [{**p, "text": p["text"].replace("5", "500")} for p in reply["points"]]
            reply["points"].append({"text": "Invented finding.", "passages": [99]})
        return reply


def test_invented_numbers_and_citations_never_reach_the_summary(add, summarize):
    summary = summarize(add("short", "We found 5 birds. We used nets."), llm=Inventor())
    assert summary["fields"]["results"] == {"state": "unconfirmed", "points": []}  # not "not stated"
    assert texts(summary, "method") == ["We used nets."]
    assert summary["removed"] == 1 and "Invented" not in json.dumps(summary)


def test_summary_is_saved_per_language_and_notes_are_reused(pipeline, add, summarize):
    id, llm = add("short", "We found 5 birds."), FakeLLM()
    first = summarize(id, llm=llm)
    calls = len(llm.calls)
    assert summarize(id) == summarize(id, "en") == first and len(llm.calls) == calls
    summarize(id, "ur")
    whole_readings = [s for s, _ in llm.calls if "take notes" in s and '"question"' in s and '"results"' in s]
    assert len(whole_readings) == 1 and len(llm.calls) > calls
    summarize(id, again=True)
    assert len(llm.calls) > 2 * calls
    pipeline.store.delete_document(id)
    assert pipeline.store.get_paper_record(id, "summary:en") is None


def test_stopped_reading_continues_where_it_left_off(add, summarize):
    id = add("long", *long_paper("en"))
    reports = []

    def stop_midway(stage, done, total):
        reports.append(done)
        if len(reports) == 4:
            raise Stopped

    first, second = FakeLLM(), FakeLLM()
    with pytest.raises(Stopped):
        summarize(id, llm=first, report=stop_midway)
    summary = summarize(id, llm=second)
    numbers = [[p["number"] for s, d in llm.calls if "take notes" in s for p in d["passages"]] for llm in (first, second)]
    assert numbers[1][0] == numbers[0][-1] + 1
    assert all(summary["fields"][f]["state"] == "stated" for f in FIELDS)


class Unreadable(FakeLLM):
    def chat(self, system, user, schema=None, max_tokens=1200):
        if schema and "BROKEN" in user:
            raise ReplyCutOff("{")
        return super().chat(system, user, schema, max_tokens)


def test_pages_that_cannot_be_read_are_listed(add, summarize):
    summary = summarize(add("odd", "We used nets.", "BROKEN text.", "We found 5 birds.", ""), llm=Unreadable())
    assert summary["unread_pages"] == [2] and summary["empty_pages"] == [4]
    assert texts(summary, "results") == ["We found 5 birds."]


def test_deleted_document_stops_the_summary(pipeline, add, summarize):
    id = add("gone", "We found 5 birds.")
    with pytest.raises(Exception, match="deleted"):
        summarize(id, report=lambda *a: pipeline.store.delete_document(id))


def test_numbers_match_across_scripts():
    assert numbers_in("۱۲۴۸ اور ۱۷٫۵") == numbers_in("1,248 and 17.50") == {"1248", "17.5"}


def test_jobs_report_progress_and_stop():
    jobs = Jobs()
    job, is_new = jobs.add("summary", document_ids=["a"], language="en")
    assert is_new and jobs.add("summary", document_ids=["a"], language="en") == (job, False)
    other, _ = jobs.add("summary", document_ids=["b"], language="en")
    jobs.stop(other["id"])

    def work(report):
        report("reading", 1, 3)
        assert jobs.list()[0]["done"] == 1
        jobs.stop(job["id"])
        report("reading", 2, 3)

    jobs.run(job["id"], work)
    jobs.run(other["id"], lambda report: pytest.fail("a stopped job must not start"))
    assert [j["status"] for j in jobs.list()] == ["stopped", "stopped"]
