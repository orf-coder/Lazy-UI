"""Highlighting and Urdu word repair, tested separately on a real English and a real Urdu PDF.

The PDFs were printed from the .html files next to them.
"""

import re
from pathlib import Path

import pytest

from app.pdf import Char, find_passage, repair_urdu

FIXTURES = Path(__file__).parent / "fixtures"
ENGLISH = "Each sealed barn cost 95,000 rupees to build. Most of this was spent on plastic lining and on labour."
URDU = "ایک چھتے کی قیمت 9,500 روپے تھی۔ ہر ایکڑ کے لیے دو چھتے کافی تھے۔"


def chars(text):
    return [Char(c, i) for i, c in enumerate(text)]


def boxes(*lefts):
    return lambda i: (lefts[i], 0, lefts[i] + 5, 10)


def test_reversed_urdu_words_are_repaired_by_position():
    assert "".join(c.text for c in repair_urdu(chars("دہش"), boxes(0, 5, 10))) == "شہد"
    assert "".join(c.text for c in repair_urdu(chars("شہد"), boxes(10, 5, 0))) == "شہد"
    assert "".join(c.text for c in repair_urdu(chars("abc"), boxes(0, 5, 10))) == "abc"


def test_passage_is_found_despite_line_breaks_and_hyphens():
    page = "Intro. A multi\x02\r\nlingual  model wins. End."
    start, end = find_passage(chars(page), "A multilingual model wins.")
    assert page[start : end + 1] == "A multi\x02\r\nlingual  model wins"


def test_missing_changed_or_repeated_text_is_not_matched():
    assert find_passage(chars("The cost was 500 rupees."), "The cost was 900 rupees.") is None
    assert find_passage(chars("Same line. Same line."), "Same line.") is None
    assert find_passage(chars("Some text."), " ... ") is None


@pytest.fixture
def pdf():
    return pytest.importorskip("pypdfium2")


def source_words(name):
    html = (FIXTURES / f"{name}.html").read_text(encoding="utf-8")
    return re.sub(r"<(style|title)>.*?</\1>|<[^>]+>", " ", html, flags=re.S).split()


@pytest.mark.parametrize("name", ["english", "urdu"])
def test_extracted_words_match_the_source(pdf, name):
    from app.extract import extract

    pages = extract((FIXTURES / f"{name}.pdf").read_bytes(), ".pdf").pages
    assert " ".join(pages).split() == source_words(name)


@pytest.mark.parametrize("name, passage", [("english", ENGLISH), ("urdu", URDU)])
def test_highlight_covers_exactly_the_passage(pdf, name, passage):
    from app.pdf import _read_chars, highlight

    data = (FIXTURES / f"{name}.pdf").read_bytes()
    marked = highlight(data, 2, passage)
    assert marked.startswith(b"%PDF") and marked != data

    page = _read_chars(pdf.PdfDocument(data)[1].get_textpage())
    start, end = find_passage(page, passage)
    covered = "".join(c.text for c in page if start <= c.index <= end)
    assert "".join(covered.split()) == "".join(passage.split()).rstrip(".۔")


@pytest.mark.parametrize("name, passage", [("english", ENGLISH), ("urdu", URDU)])
def test_no_highlight_on_the_wrong_page_or_for_changed_text(pdf, name, passage):
    from app.pdf import highlight

    data = (FIXTURES / f"{name}.pdf").read_bytes()
    assert highlight(data, 1, passage) is None
    assert highlight(data, 99, passage) is None
    assert highlight(data, 2, passage.replace("9", "8")) is None


def test_part_of_a_word_or_number_is_not_matched():
    assert find_passage(chars("It cost 5000 rupees."), "500") is None
    assert find_passage(chars("It cost 1500 rupees."), "500") is None
    assert find_passage(chars("It cost 500.75 rupees."), "It cost 500") is None
    assert find_passage(chars("It cost 95,000 rupees."), "000 rupees") is None
    assert find_passage(chars("It rose 35 percent."), "It rose 3.5 percent.") is None
    assert find_passage(chars("A cartwheel."), "cart") is None
    assert find_passage(chars("قیمت ۵۰۰۰ روپے"), "۵۰۰") is None
    page = "First 5000, then 500."
    assert find_passage(chars(page), "500") == (17, 19)  # the whole number, not the start of 5000
