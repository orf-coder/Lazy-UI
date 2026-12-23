import pytest

pytest.importorskip("fastapi")

from app.models import PromptTooLong
from tests.fakes import FakeLLM
from tests.test_api import client, upload  # noqa: F401


def ask(client, question, conversation_id=None, **more):
    body = {"question": question, "conversation_id": conversation_id, **more}
    return client.post("/api/ask", json=body).json()["result"]


def test_follow_up_is_rewritten_searched_and_shown(client):
    upload(client, "pump.txt", b"The solar pump lasted 9 years. Rain fell in May.")
    first = ask(client, "What is the solar pump?")
    assert first["standalone"] == first["question"]  # nothing to rewrite
    second = ask(client, "How many years it lasted?", first["conversation_id"])
    assert second["question"] == "How many years it lasted?"
    assert "pump" in second["standalone"] and "pump" in second["searched_as"]
    assert second["found"] and [s["page"] for s in second["sources"] if s["cited"]] == [1]
    assert second["conversation_id"] == first["conversation_id"]


def test_new_conversation_ignores_earlier_ones(client):
    upload(client, "pump.txt", b"The solar pump lasted 9 years.")
    first = ask(client, "What is the solar pump?")
    fresh = ask(client, "How long did it last?")
    assert fresh["standalone"] == "How long did it last?"
    assert fresh["conversation_id"] != first["conversation_id"]


def test_conversations_are_listed_opened_and_deleted(client):
    upload(client, "pump.txt", b"The solar pump lasted 9 years.")
    a = ask(client, "What is the solar pump?")["conversation_id"]
    b = ask(client, "What lasted 9 years?")["conversation_id"]
    ask(client, "How long did it last?", a)
    listed = client.get("/api/conversations").json()
    assert [(c["id"], c["turns"], c["question"]) for c in listed] == [
        (a, 2, "What is the solar pump?"),
        (b, 1, "What lasted 9 years?"),
    ]
    assert len(client.get(f"/api/conversations/{a}").json()) == 2
    assert client.delete(f"/api/conversations/{a}").status_code == 204
    assert [c["id"] for c in client.get("/api/conversations").json()] == [b]
    assert client.post("/api/ask", json={"question": "And it?", "conversation_id": a}).status_code == 404


def test_earlier_answers_are_never_evidence(pipeline, add):
    id = add("a", "The pump is blue.")
    earlier = [{"question": "What is the pump price?", "answer": "It costs 700 rupees [1].", "found": True}]
    pipeline.llm = FakeLLM()
    question = pipeline.standalone("Is it 700 rupees?", earlier)
    result = pipeline.ask(question, [id])
    rewriting, answering = pipeline.llm.calls[0][1], pipeline.llm.calls[-1][1]
    assert "700" in rewriting["conversation"][0]["answer"] and "[1]" not in rewriting["conversation"][0]["answer"]
    assert "It costs 700" not in str(answering) and set(answering) == {"passages", "question"}
    assert not any("700" in p["text"] for p in answering["passages"])
    assert not result["found"]


class ShortMemory(FakeLLM):
    def chat(self, system, user, schema=None, max_tokens=1200):
        if user.count('"answer"') > 1:
            raise PromptTooLong()
        return super().chat(system, user, schema, max_tokens)


def test_oldest_turns_are_dropped_when_a_conversation_is_too_long(pipeline):
    pipeline.llm = ShortMemory()
    earlier = [{"question": q, "answer": "x", "found": True} for q in ("What is a boat?", "What is a pump?")]
    assert pipeline.standalone("What did it cost?", earlier) == "What did pump cost?"


def test_reply_language_follows_what_was_typed(client):
    upload(client, "pump.txt", b"The solar pump lasted 9 years.")
    first = ask(client, "What is the solar pump?")
    assert ask(client, "us ki qeemat kya hai?", first["conversation_id"])["language"] == "roman"
    assert ask(client, "اس کی قیمت کیا ہے؟", first["conversation_id"])["language"] == "ur"
