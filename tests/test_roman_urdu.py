import pytest

from app.config import Settings
from app.text import detect_language


@pytest.mark.parametrize(
    "question",
    [
        "is paper ka main result kya hai?",
        "library kab khulti hai?",
        "is study mein kitne farmers thay",
        "BERT aur GPT ka farq batao",
        "Results samjhao",
    ],
)
def test_roman_urdu_is_recognised(question):
    assert detect_language(question) == "roman"


@pytest.mark.parametrize(
    "question",
    ["What is the main result of this paper?", "Is the Ki value reported?", "Who is Kon Tiki?", "Main results", "to se or not"],
)
def test_english_is_not_mistaken_for_roman_urdu(question):
    assert detect_language(question) == "en"


def test_question_is_converted_for_search_but_not_for_the_answer(pipeline, add):
    add("a", "The irrigation saving was 42 percent.")
    result = pipeline.ask("pani ki bachat kitni hui?", ["a"])
    assert result["question"] == "pani ki bachat kitni hui?"
    assert "saving" in result["searched_as"]
    assert result["language"] == "roman"


def test_each_search_form(pipeline):
    question = "pani ki bachat kitni hui?"
    assert pipeline.search_text(question, "typed") == question
    assert "بچت" in pipeline.search_text(question, "urdu")
    assert "saving" in pipeline.search_text(question, "english")
    assert pipeline.search_text("What was saved?", "urdu") == "What was saved?"


def test_reply_language_can_be_chosen(pipeline, add):
    add("a", "Tomatoes are red.")
    question = "library ka director kaun hai?"
    assert "mojood nahi" in pipeline.ask(question, ["a"])["answer"]
    assert "don't contain" in pipeline.ask(question, ["a"], "en")["answer"]
    assert "موجود نہیں" in pipeline.ask(question, ["a"], "ur")["answer"]


def test_reply_instruction_and_empty_conversion(pipeline, add):
    add("a", "Tomatoes are red.")
    systems = []
    pipeline.llm.chat = lambda system, user: systems.append(system) or ""
    result = pipeline.ask("tomato ka rang kya hai?", ["a"])
    assert result["searched_as"] == "tomato ka rang kya hai?"  # nothing came back, so search as typed
    assert "Roman Urdu" in systems[-1]


def test_unknown_search_form_is_rejected():
    with pytest.raises(ValueError):
        Settings(roman_query="hindi")
