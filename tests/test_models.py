import httpx
import pytest

from app.config import Settings
from app.models import OllamaLLM, PromptTooLong, ReplyCutOff


@pytest.fixture
def ollama(monkeypatch):
    sent = {}

    def answer_with(status: int, body: dict) -> OllamaLLM:
        def post(url, json, timeout):
            sent.update(json)
            return httpx.Response(status, json=body, request=httpx.Request("POST", url))

        monkeypatch.setattr(httpx, "post", post)
        return OllamaLLM(Settings())

    answer_with.sent = sent
    return answer_with


def test_long_text_is_refused_instead_of_cut(ollama):
    llm = ollama(400, {"error": "the prompt is longer than the context length currently available to the model"})
    with pytest.raises(PromptTooLong):
        llm.chat("system", "user")
    assert ollama.sent["truncate"] is False and ollama.sent["shift"] is False


def test_cut_off_replies_are_noticed(ollama):
    with pytest.raises(ReplyCutOff) as error:
        ollama(200, {"message": {"content": "Half an ans"}, "done_reason": "length"}).chat("system", "user")
    assert error.value.text == "Half an ans"


def test_schema_is_sent_only_when_given(ollama):
    llm = ollama(200, {"message": {"content": " {} "}, "done_reason": "stop"})
    assert llm.chat("s", "u") == "{}" and "format" not in ollama.sent
    llm.chat("s", "u", {"type": "object"})
    assert ollama.sent["format"] == {"type": "object"}
