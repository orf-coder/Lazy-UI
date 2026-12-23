"""Turn an uploaded file into a list of page texts, or explain why it can't be read.

PDF entries are real pages. The other formats have no fixed pages, so their
entries are sections, split at headings.
"""

import io
import re
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from .errors import UserError
from .pdf import read_pages
from .text import ARABIC, clean

EXTENSIONS = (".pdf", ".docx", ".txt", ".md")
_MAX_XML_BYTES = 100 * 1024 * 1024
_MIN_PAGE_CHARS = 20
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_ORDINARY = re.compile(rf"[\w\s{ARABIC}.,;:!?'\"()\[\]/%+=<>*#&@$|{{}}~^`\\‘’“”–—•-]")

_GARBLED = (
    "The text in this file is garbled. Its font probably uses a custom encoding, which older "
    "Urdu software often does. Export it with a Unicode font, or run OCR on it."
)


@dataclass
class Extracted:
    pages: list[str]
    warning: str = ""


def extract(data: bytes, extension: str) -> Extracted:
    if extension == ".doc":
        raise UserError("Old .doc files are not supported. Save the document as .docx and upload it again.", 415)
    if extension not in EXTENSIONS:
        raise UserError("This file type is not supported. Upload a PDF, DOCX, TXT or MD file.", 415)
    if not data:
        raise UserError("This file is empty.", 422)

    if extension == ".pdf":
        pages = [_join_lines(clean(page)) for page in read_pages(data)]
    elif extension == ".docx":
        pages = _split_sections(clean(_read_docx(data)))
    else:
        text = _decode(data)
        pages = _split_sections(clean(text)) if extension == ".md" else [clean(p) for p in text.split("\f")]

    garbled = _drop_garbled(pages)
    warning = _check_readable(pages, is_pdf=extension == ".pdf")
    if garbled:
        numbers = ", ".join(map(str, garbled))
        kind = "pages" if extension == ".pdf" else "sections"
        warning = f"The text on these {kind} is garbled and was left out: {numbers}. {warning}".strip()
    return Extracted(pages, warning)


def _read_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > _MAX_XML_BYTES:
                raise UserError("This DOCX file is too large to read safely.", 422)
            root = ElementTree.fromstring(archive.read(info))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, RuntimeError):
        raise UserError("This DOCX file is damaged or password-protected. Save a new copy and upload that.", 422)

    paragraphs = []
    for paragraph in root.iter(f"{_WORD}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_WORD}t":
                parts.append(node.text or "")
            elif node.tag in (f"{_WORD}tab", f"{_WORD}br"):
                parts.append(" ")
        style = paragraph.find(f"{_WORD}pPr/{_WORD}pStyle")
        is_heading = style is not None and style.get(f"{_WORD}val", "").lower().startswith(("heading", "title"))
        paragraphs.append(("# " if is_heading else "") + "".join(parts))
    return "\n\n".join(paragraphs)


def _decode(data: bytes) -> str:
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        raise UserError("This text file is not in UTF-8. Save it with UTF-8 encoding and upload it again.", 422)


def _split_sections(text: str) -> list[str]:
    """Split at headings. A heading with nothing under it joins the next section."""
    sections, pending = [], ""
    for part in re.split(r"(?m)^(?=#{1,6} +\S)", text):
        has_body = not re.fullmatch(r"\s*(#{1,6} +[^\n]*)?\s*", part)
        pending += re.sub(r"(?m)^#{1,6} +(.*\w)[ #]*$", r"\1:", part)
        if has_body:
            sections.append(pending)
            pending = ""
    return sections + [pending] if pending.strip() else sections


def _join_lines(page: str) -> str:
    """PDF lines break mid-sentence; rejoin them but keep blank lines as paragraphs."""
    page = re.sub(r"[ \t]+\n", "\n", page)
    page = re.sub(r"(?<=[a-z])[-\ufffe]\n(?=[a-z])", "", page)
    return re.sub(r"(?<!\n)\n(?!\n)", " ", page)


def _is_garbled(text: str) -> bool:
    return len(_ORDINARY.findall(text)) / len(text) < 0.7


def _drop_garbled(pages: list[str]) -> list[int]:
    """Empty the pages whose text is garbled, so they are never searched. Returns their numbers."""
    garbled = [n for n, page in enumerate(pages, 1) if len(page.strip()) >= _MIN_PAGE_CHARS and _is_garbled(page.strip())]
    for n in garbled:
        pages[n - 1] = ""
    if garbled and not "".join(pages).strip():
        raise UserError(_GARBLED, 422)
    return garbled


def _check_readable(pages: list[str], is_pdf: bool) -> str:
    empty = sum(len(page.strip()) < _MIN_PAGE_CHARS for page in pages)
    text = "".join(pages).strip()
    if is_pdf and empty == len(pages):
        raise UserError(
            "No text was found in this PDF, so it is probably a scan. Run OCR on it first "
            "(for example with OCRmyPDF), then upload the result.",
            422,
        )
    if not text:
        raise UserError("This file contains no text.", 422)
    if _is_garbled(text):
        raise UserError(_GARBLED, 422)
    if is_pdf and empty:
        return f"{empty} of {len(pages)} pages have little or no text and may be scans. They can't be searched."
    return ""
