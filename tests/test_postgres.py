"""Runs only where a pgvector database is available through the PG* variables, as in CI."""

import os
import uuid

import pytest

if not os.environ.get("PGHOST"):
    pytest.skip("no database configured", allow_module_level=True)

from app.config import Settings
from app.postgres import PostgresStore
from app.rag import RagPipeline
from tests.fakes import FakeEmbedder, FakeLLM, FakeReranker


def test_index_search_history_and_delete():
    store = PostgresStore()
    pipeline = RagPipeline(store, FakeEmbedder(), FakeReranker(), FakeLLM(), Settings())
    ids = [str(uuid.uuid4()) for _ in range(2)]
    texts = [["Tomatoes are red.", "The solar pump cost 500 rupees."], ["آم کے باغات میں پانی کی بچت 42 فیصد ہوئی۔"]]
    try:
        for id, pages in zip(ids, texts):
            store.add_document(id, "a.txt", ".txt", len(pages), id, "")
            pipeline.index(id, pages)
        assert {d["status"] for d in store.list_documents() if d["id"] in ids} == {"ready"}

        assert store.keyword_search(["pump", "tomatoes", "solar"], ids, 5)[0].page == 2
        assert [p.document_id for p in store.keyword_search(["بچت"], ids, 5)] == [ids[1]]
        assert store.keyword_search([], ids, 5) == []
        assert store.keyword_search(["pump"], [ids[1]], 5) == []

        vector = FakeEmbedder().embed(["What did the solar pump cost?"])[0]
        assert store.vector_search(vector, ids, 1)[0].page == 2
        assert {p.document_id for p in store.vector_search(vector, [ids[1]], 5)} == {ids[1]}

        result = pipeline.ask("How much water did the mango orchards save?", ids)
        assert "42" in result["answer"]
        entry = store.add_history(result)
        assert store.list_history()[0] == entry
        store.delete_history(entry["id"])
        assert entry["id"] not in [e["id"] for e in store.list_history()]
    finally:
        for id in ids:
            store.delete_document(id)
    assert store.vector_search(vector, ids, 5) == []


def test_interrupted_indexing_is_marked_failed():
    id = str(uuid.uuid4())
    PostgresStore().add_document(id, "a.txt", ".txt", 1, id, "")
    store = PostgresStore()
    try:
        assert [d["status"] for d in store.list_documents() if d["id"] == id] == ["failed"]
    finally:
        store.delete_document(id)


def test_passages_and_evaluation_records():
    store, id, record = PostgresStore(), str(uuid.uuid4()), str(uuid.uuid4())
    try:
        store.add_document(id, "a.txt", ".txt", 2, id, "")
        RagPipeline(store, FakeEmbedder(), None, None, Settings()).index(id, ["First page.", "Second page."])
        assert [p.page for p in store.list_passages(id)] == [1, 2]
        store.save_record("case", record, {"question": "سوال"})
        store.save_record("case", record, {"question": "changed"})
        saved = [r["data"] for r in store.list_records("case") if r["id"] == record]
        assert saved == [{"question": "changed"}]
        assert record not in [r["id"] for r in store.list_records("run")]
    finally:
        store.delete_record("case", record)
        store.delete_document(id)
    assert record not in [r["id"] for r in store.list_records("case")]


def test_paper_records_are_replaced_and_deleted_with_the_document():
    store, id = PostgresStore(), str(uuid.uuid4())
    store.add_document(id, "a.txt", ".txt", 1, id, "")
    try:
        assert store.get_paper_record(id, "summary:ur") is None
        assert store.save_paper_record(id, "summary:ur", {"text": "خلاصہ"})
        assert store.save_paper_record(id, "summary:ur", {"text": "نیا"})
        assert store.get_paper_record(id, "summary:ur") == {"text": "نیا"}
    finally:
        store.delete_document(id)
    assert store.get_paper_record(id, "summary:ur") is None
    assert not store.save_paper_record(id, "summary:ur", {"text": "late"})  # deleted while a task was running


def test_conversations_group_history():
    store, id = PostgresStore(), str(uuid.uuid4())
    old = store.add_history({"question": "Before conversations?"})
    for question in ("First?", "Second?"):
        store.add_history({"question": question, "conversation_id": id})
    try:
        listed = {c["id"]: (c["turns"], c["question"]) for c in store.list_conversations()}
        assert listed[id] == (2, "First?") and listed[old["id"]] == (1, "Before conversations?")
        assert [e["result"]["question"] for e in store.get_conversation(id)] == ["First?", "Second?"]
        assert store.get_conversation(old["id"]) == [old]
    finally:
        store.delete_conversation(id)
        store.delete_conversation(old["id"])
    assert store.get_conversation(id) == [] == store.get_conversation(old["id"])
