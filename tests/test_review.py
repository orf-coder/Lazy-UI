import csv
import io
import zipfile
from xml.etree import ElementTree

import pytest

from app.export import to_csv, to_docx
from app.extract import extract
from app.review import COLUMNS, Reviewer
from app.summary import Summarizer
from tests.fakes import FakeLLM
from tests.long_papers import ENGLISH, FIELD_PAGES, URDU, long_paper

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@pytest.fixture
def review(pipeline, add):
    pipeline.llm = FakeLLM()
    add("english", *long_paper("en"))
    add("urdu", *long_paper("ur"))
    add("partial", "We found 5 birds.", "")
    documents = pipeline.store.list_documents()[::-1]

    def build(language: str) -> dict:
        reviewer = Reviewer(pipeline, Summarizer(pipeline))
        return reviewer.build("r", documents, language, lambda *a, **k: None)

    return build


def test_every_filled_cell_is_cited_and_gaps_are_marked(pipeline, review):
    table = review("en")
    for row in table["rows"]:
        for cell in row["cells"].values():
            assert (cell["state"] == "stated") == bool(cell["points"])
            assert all(point["sources"] for point in cell["points"])
    english, urdu, partial = table["rows"]
    for row, facts in ((english, ENGLISH), (urdu, URDU)):
        for column in COLUMNS:
            point = row["cells"][column]["points"][0]
            assert point["text"] == facts[FIELD_PAGES[column]]
            assert {s["page"] for s in point["sources"]} == {FIELD_PAGES[column]}
    assert partial["cells"]["method"]["state"] == "not_stated" and partial["empty_pages"] == [2]
    assert pipeline.store.list_records("review")[0]["data"] == table

    calls = len(pipeline.llm.calls)
    assert review("en") == table and len(pipeline.llm.calls) == calls  # saved summaries are reused


def test_csv_keeps_urdu_and_citations(review):
    data = to_csv(review("en"))
    assert data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert rows[0] == ["Paper", "Method", "Data", "Results", "Limitations"]
    assert rows[2][3] == f"{URDU[41]} [حصہ 41]"
    assert rows[3] == ["partial.txt\nNot covered: section 2", "Not stated", "Not stated", "We found 5 birds. [section 1]", "Not stated"]


def test_csv_text_cannot_become_a_formula():
    source = {"number": 1, "page": 2, "text": "x"}
    cell = {"state": "stated", "points": [{"text": '=HYPERLINK("http://evil.example")', "sources": [source]}]}
    row = {"document_id": "a", "document_name": "@a.pdf", "extension": ".pdf", "model": "m", "empty_pages": [], "unread_pages": []}
    table = {"language": "en", "rows": [row | {"cells": dict.fromkeys(COLUMNS, cell)}]}
    cells = list(csv.reader(io.StringIO(to_csv(table).decode("utf-8-sig"))))[1]
    assert all(c.startswith("'") for c in cells) and cells[1].endswith("[p. 2]")


@pytest.mark.parametrize("language", ["en", "ur", "roman"])
def test_word_file_keeps_text_direction_and_sources(review, language):
    table = review(language)
    table["rows"][2]["document_name"] = "a & <b>\x01.txt"
    data = to_docx(table)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    text = "\n".join(extract(data, ".docx").pages)  # our own reader opens it
    assert "a & <b>.txt" in text and URDU[41] in text and ENGLISH[41] in text
    assert (root.find(f".//{W}bidiVisual") is not None) == (language == "ur")
    for run in root.iter(f"{W}r"):
        is_rtl = run.find(f"{W}rPr/{W}rtl") is not None
        assert not any(c.isascii() and c.isalpha() if is_rtl else "\u0600" <= c <= "\u06ff" for c in run.findtext(f"{W}t"))
    for paragraph in root.iter(f"{W}p"):  # a statement and its citation share one direction
        line = "".join(t.text for t in paragraph.iter(f"{W}t"))
        if line.startswith((ENGLISH[41], URDU[41])):
            is_urdu = line.startswith(URDU[41])
            assert (paragraph.find(f"{W}pPr/{W}bidi") is not None) == is_urdu
            assert line.endswith("حصہ 41]" if is_urdu else "hissa 41]" if language == "roman" else "section 41]")
    assert "[1, " in text and "\n[1] " in text
