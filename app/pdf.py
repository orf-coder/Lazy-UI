"""Everything that touches PDFium: reading page text and highlighting a passage."""

import ctypes
import io
import re
import threading
from dataclasses import dataclass

from .errors import UserError
from .text import is_arabic_letter, normalize, squash

_lock = threading.Lock()  # PDFium is not thread-safe


@dataclass(frozen=True)
class Char:
    text: str
    index: int  # position in PDFium's own character list


def read_pages(data: bytes) -> list[str]:
    import pypdfium2 as pdfium

    with _lock:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as error:
            if "password" in str(error).lower():
                raise UserError("This PDF is password-protected. Remove the password and upload it again.", 422)
            raise UserError("This PDF is damaged or is not really a PDF. Try exporting it again.", 422)
        try:
            return [join_chars(_read_chars(pdf[i].get_textpage())) for i in range(len(pdf))]
        except pdfium.PdfiumError:
            raise UserError("A page in this PDF could not be read. Try exporting the PDF again.", 422)


def highlight(data: bytes, page_number: int, passage: str) -> bytes | None:
    """A copy of the PDF with the passage highlighted, or None if it can't be located for certain."""
    import pypdfium2 as pdfium

    with _lock:
        try:
            pdf = pdfium.PdfDocument(data)
            if not 1 <= page_number <= len(pdf):
                return None
            page = pdf[page_number - 1]
            textpage = page.get_textpage()
            span = find_passage(_read_chars(textpage), passage)
            if span is None:
                return None
            start, end = span
            boxes = [textpage.get_rect(i) for i in range(textpage.count_rects(start, end - start + 1))]
            if not boxes or not _add_highlight(page, boxes):
                return None
            output = io.BytesIO()
            pdf.save(output)
            return output.getvalue()
        except pdfium.PdfiumError:
            return None


def find_passage(chars: list[Char], passage: str) -> tuple[int, int] | None:
    """First and last character of the passage on the page, ignoring spaces and punctuation.

    The match must be exact, unique, and made of whole words and numbers. A near match could
    highlight the wrong text.
    """
    letters, places = [], []
    for place, char in enumerate(chars):
        for letter in squash(char.text):
            letters.append(letter)
            places.append(place)
    page, wanted = "".join(letters), squash(passage)
    if not wanted:
        return None
    matches = []
    start = page.find(wanted)
    while start >= 0:
        first, last = places[start], places[start + len(wanted) - 1]
        text = join_chars(chars[first : last + 1])
        if _is_whole(chars, first, last) and _numbers(text) == _numbers(passage):
            matches.append([c.index for c in chars[first : last + 1]])
        start = page.find(wanted, start + 1)
    return (min(matches[0]), max(matches[0])) if len(matches) == 1 else None


def _is_whole(chars: list[Char], first: int, last: int) -> bool:
    """False if the match starts or ends inside a longer word or number."""
    before = normalize("".join(c.text for c in chars[max(0, first - 2) : first]))
    after = normalize("".join(c.text for c in chars[last + 1 : last + 3]))
    if before[-1:].isalnum() or after[:1].isalnum():
        return False
    starts_number, ends_number = chars[first].text.isdigit(), chars[last].text.isdigit()
    return not (starts_number and re.search(r"\d[.,٬]$", before) or ends_number and re.match(r"[.,٬]\d", after))


def _numbers(text: str) -> list[str]:
    """Numbers with their separators, as "3.5" and "35" have the same digits."""
    return re.findall(r"\d+(?:[.,٬]\d+)*", normalize(text))


def join_chars(chars: list[Char]) -> str:
    text = "".join(char.text for char in chars).replace("\x02", "-")  # PDFium's mark for a line-end hyphen
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "ignore")


def _read_chars(textpage) -> list[Char]:
    import pypdfium2.raw as raw

    codes = [raw.FPDFText_GetUnicode(textpage.raw, i) for i in range(textpage.count_chars())]
    chars = [Char(chr(code), i) for i, code in enumerate(codes) if code]
    return repair_urdu(chars, lambda i: textpage.get_charbox(i))


def repair_urdu(chars: list[Char], box) -> list[Char]:
    """Put reversed Urdu words back in reading order.

    Many PDFs draw Urdu from left to right, and PDFium returns some of those words
    backwards. Position settles it: a word's first letter is always on its right.
    """
    result, word = [], []

    def finish_word():
        if len(word) > 1:
            centers = [(left + right) / 2 for left, _, right, _ in (box(c.index) for c in word)]
            steps = [b - a for a, b in zip(centers, centers[1:])]
            if sum(s > 0 for s in steps) > sum(s < 0 for s in steps):
                word.reverse()
        result.extend(word)
        word.clear()

    for char in chars:
        if is_arabic_letter(char.text):
            word.append(char)
        else:
            finish_word()
            result.append(char)
    finish_word()
    return result


def _add_highlight(page, boxes: list[tuple[float, float, float, float]]) -> bool:
    import pypdfium2.raw as raw

    annotation = raw.FPDFPage_CreateAnnot(page.raw, raw.FPDF_ANNOT_HIGHLIGHT)
    if not annotation:
        return False
    try:
        ok = raw.FPDFAnnot_SetColor(annotation, raw.FPDFANNOT_COLORTYPE_Color, 255, 214, 0, 255)
        for left, bottom, right, top in boxes:
            corners = raw.FS_QUADPOINTSF(left, top, right, top, left, bottom, right, bottom)
            ok = ok and raw.FPDFAnnot_AppendAttachmentPoints(annotation, ctypes.byref(corners))
        lefts, bottoms, rights, tops = zip(*boxes)
        around = raw.FS_RECTF(min(lefts), max(tops), max(rights), min(bottoms))
        return bool(ok and raw.FPDFAnnot_SetRect(annotation, ctypes.byref(around)))
    finally:
        raw.FPDFPage_CloseAnnot(annotation)
