import io
import zipfile

import pytest

from app.errors import UserError
from app.extract import _check_readable, _join_lines, extract

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(body: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    return buffer.getvalue()


def test_docx_headings_become_sections():
    heading = '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{}</w:t></w:r></w:p>'
    paragraph = "<w:p><w:r><w:t>{}</w:t></w:r></w:p>"
    data = docx(heading.format("تعارف") + paragraph.format("پہلا حصہ۔") + heading.format("Two") + paragraph.format("Second."))
    pages = extract(data, ".docx").pages
    assert len(pages) == 2
    assert "پہلا حصہ۔" in pages[0] and "Second." in pages[1]


def test_text_encodings_and_form_feeds():
    assert extract("یہ متن ہے۔".encode("utf-16"), ".txt").pages == ["یہ متن ہے۔"]
    assert extract("\ufeffpage one\fpage two".encode(), ".txt").pages == ["page one", "page two"]


@pytest.mark.parametrize(
    "data, extension, message",
    [
        (b"", ".txt", "empty"),
        (b"   \n", ".txt", "no text"),
        (b"x", ".exe", "not supported"),
        (b"x", ".doc", "docx"),
        (b"not a zip", ".docx", "damaged"),
        ("متن".encode("cp1256"), ".txt", "UTF-8"),
        ("\ue001\ue002\ue003\ufffd" * 50, ".txt", "garbled"),
    ],
)
def test_unreadable_files_explain_themselves(data, extension, message):
    with pytest.raises(UserError, match=message):
        extract(data.encode() if isinstance(data, str) else data, extension)


def test_scanned_pdf_pages():
    with pytest.raises(UserError, match="scan"):
        _check_readable(["", " 1 "], is_pdf=True)
    assert "1 of 2" in _check_readable(["A page with enough readable text.", ""], is_pdf=True)


def test_pdf_lines_are_joined():
    assert _join_lines("multi-\nlingual text\nhere\n\nNext") == "multilingual text here\n\nNext"


def test_garbled_pages_are_left_out_and_named():
    good, bad = "This page has ordinary readable text. " * 5, "\ue001\ue002\ue003\ufffd" * 40
    result = extract("\f".join([good, bad, good, good, good]).encode(), ".txt")
    assert result.pages[1] == "" and result.pages[0] == result.pages[4] == good
    assert "garbled" in result.warning and ": 2." in result.warning
