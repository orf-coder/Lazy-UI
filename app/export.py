"""Write a review table as CSV or Word, keeping citations and Urdu readable.

The Word file is written directly, as it needs only a small part of the format.
"""

import csv
import io
import re
import zipfile
from xml.sax.saxutils import escape

from .review import COLUMNS
from .text import ARABIC, detect_language

LABELS = {
    "en": {
        "title": "Literature review", "paper": "Paper", "method": "Method", "data": "Data", "results": "Results",
        "limitations": "Limitations", "not_stated": "Not stated", "unconfirmed": "Could not be confirmed",
        "sources": "Sources", "page": "p. {}", "section": "section {}", "missing": "Not covered: {}",
        "note": "Written by a local language model ({}). Check important statements against the cited pages.",
    },
    "ur": {
        "title": "تحقیقی جائزہ", "paper": "مقالہ", "method": "طریقہ", "data": "ڈیٹا", "results": "نتائج",
        "limitations": "حدود", "not_stated": "بیان نہیں کیا گیا", "unconfirmed": "تصدیق نہیں ہو سکی",
        "sources": "حوالے", "page": "صفحہ {}", "section": "حصہ {}", "missing": "شامل نہیں: {}",
        "note": "یہ جدول مقامی لینگویج ماڈل ({}) نے لکھا۔ اہم باتیں حوالے کے صفحات سے ملا کر دیکھیں۔",
    },
    "roman": {
        "title": "Tehqeeqi jaiza", "paper": "Maqala", "method": "Tareeqa", "data": "Data", "results": "Nataij",
        "limitations": "Hudood", "not_stated": "Bayan nahi kiya gaya", "unconfirmed": "Tasdeeq nahi ho saki",
        "sources": "Hawalay", "page": "safha {}", "section": "hissa {}", "missing": "Shamil nahi: {}",
        "note": "Yeh table local language model ({}) ne likha. Aham baatein hawalay ke safhat se mila kar dekhein.",
    },
}


def _place(labels: dict, extension: str, number: int) -> str:
    return labels["page" if extension == ".pdf" else "section"].format(number)


def _matching(labels: dict, text: str) -> dict:
    """Labels in the same script as the text: lines that mix directions are hard to read."""
    if (detect_language(text) == "ur") == (labels is LABELS["ur"]):
        return labels
    return LABELS["en" if labels is LABELS["ur"] else "ur"]


def _gaps(labels: dict, row: dict) -> str:
    """Pages that the table does not cover, so a gap is never silent."""
    pages = sorted({*row["empty_pages"], *row["unread_pages"]})
    return labels["missing"].format(", ".join(_place(labels, row["extension"], n) for n in pages)) if pages else ""


# CSV


def to_csv(review: dict) -> bytes:
    labels = LABELS[review["language"]]
    file = io.StringIO()
    writer = csv.writer(file)
    writer.writerow([labels["paper"], *(labels[c] for c in COLUMNS)])
    for row in review["rows"]:
        paper = "\n".join(filter(None, [row["document_name"], _gaps(labels, row)]))
        writer.writerow([_safe(paper), *(_safe(_cell_text(labels, row, c)) for c in COLUMNS)])
    return file.getvalue().encode("utf-8-sig")  # Excel needs the mark to read Urdu


def _cell_text(labels: dict, row: dict, column: str) -> str:
    cell = row["cells"][column]
    if cell["state"] != "stated":
        return labels[cell["state"]]
    lines = []
    for point in cell["points"]:
        words = _matching(labels, point["text"])
        places = dict.fromkeys(_place(words, row["extension"], s["page"]) for s in point["sources"])
        lines.append(f"{point['text']} [{', '.join(places)}]")
    return "\n".join(lines)


def _safe(text: str) -> str:
    """Text from a document must not run as a formula when a spreadsheet opens the file."""
    return "'" + text if text.lstrip()[:1] in ("=", "+", "-", "@") else text


# Word

_NAMESPACE = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_PACKAGE = {
    "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>',
    "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Target="word/document.xml" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"/></Relationships>',
    "word/_rels/document.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Target="styles.xml" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"/></Relationships>',
    "word/styles.xml": f"<w:styles {_NAMESPACE}><w:docDefaults><w:rPrDefault><w:rPr>"
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Times New Roman"/><w:sz w:val="20"/><w:szCs w:val="22"/>'
    '<w:lang w:val="en-GB" w:bidi="ur-PK"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
    '<w:spacing w:after="80"/></w:pPr></w:pPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    + "".join(
        f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:basedOn w:val="Normal"/>'
        f'<w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="{n - 1}"/></w:pPr>'
        f'<w:rPr><w:b/><w:bCs/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr></w:style>'
        for n, size in ((1, 32), (2, 26))
    )
    + "</w:styles>",
}
_WIDTHS = (2000, 2900, 2900, 3500, 2900)  # twentieths of a point; together the width of a landscape page
_NOT_XML = re.compile(r"[^\t\n\r\u0020-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
_URDU_RUN = re.compile(rf"[{ARABIC}](?:[^A-Za-z]*[{ARABIC}])?")
_LATIN_RUN = re.compile(r"[A-Za-z](?:[A-Za-z0-9 .:_/-]*[A-Za-z0-9])?")


def to_docx(review: dict) -> bytes:
    labels, urdu = LABELS[review["language"]], review["language"] == "ur"
    sources: list[tuple[str, str]] = []  # what each number in the table points to
    numbers: dict[tuple, int] = {}

    def cite(row: dict, source: dict, text: str) -> str:
        key = (row["document_id"], source["number"])
        if key not in numbers:
            name = row["document_name"]
            place = _place(_matching(labels, name), row["extension"], source["page"])
            sources.append((f"{name}, {place}", source["text"]))
            numbers[key] = len(sources)
        return f"[{numbers[key]}, {_place(_matching(labels, text), row['extension'], source['page'])}]"

    def statement(row: dict, point: dict) -> str:
        text = point["text"]
        return _paragraph(f"{text} {' '.join(cite(row, s, text) for s in point['sources'])}", detect_language(text) == "ur")

    def cell(row: dict, column: str) -> str:
        content = row["cells"][column]
        if content["state"] != "stated":
            return _paragraph(labels[content["state"]], urdu, "<w:i/>")
        return "".join(statement(row, point) for point in content["points"])

    def paper(row: dict) -> str:
        gaps = _gaps(labels, row)
        return _paragraph(row["document_name"], urdu, "<w:b/><w:bCs/>") + (_paragraph(gaps, urdu) if gaps else "")

    heading = [_paragraph(labels[c], urdu, "<w:b/><w:bCs/>") for c in ("paper", *COLUMNS)]
    rows = [_table_row(heading, header=True)]
    rows += [_table_row([paper(row), *(cell(row, c) for c in COLUMNS)]) for row in review["rows"]]
    borders = "".join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    table = (
        f"<w:tbl><w:tblPr>{'<w:bidiVisual/>' if urdu else ''}"
        f'<w:tblW w:w="{sum(_WIDTHS)}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders><w:tblLayout w:type="fixed"/>'
        '<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="100" w:type="dxa"/>'
        '<w:bottom w:w="60" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr>'
        f"<w:tblGrid>{''.join(f'<w:gridCol w:w=\"{w}\"/>' for w in _WIDTHS)}</w:tblGrid>{''.join(rows)}</w:tbl>"
    )
    models = ", ".join(dict.fromkeys(row["model"] for row in review["rows"]))
    body = _paragraph(labels["title"], urdu, style="Heading1") + table
    body += _paragraph(labels["note"].format(models), urdu, "<w:i/>")
    if sources:
        body += _paragraph(labels["sources"], urdu, style="Heading2")
    for number, (where, text) in enumerate(sources, 1):
        body += _paragraph(f"[{number}] {where}", detect_language(where) == "ur", "<w:b/><w:bCs/>")
        body += _paragraph(text, detect_language(text) == "ur")
    body += (
        '<w:sectPr><w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/><w:pgMar w:top="1134" w:right="1319" '
        f'w:bottom="1134" w:left="1319" w:header="600" w:footer="600" w:gutter="0"/>{"<w:bidi/>" if urdu else ""}</w:sectPr>'
    )
    document = f"<w:document {_NAMESPACE}><w:body>{body}</w:body></w:document>"

    file = io.BytesIO()
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, xml in {**_PACKAGE, "word/document.xml": document}.items():
            archive.writestr(name, _HEADER + xml)
    return file.getvalue()


def _table_row(cells: list[str], header: bool = False) -> str:
    properties = "<w:trPr><w:tblHeader/></w:trPr>" if header else ""  # repeat the headings on every page
    shade = '<w:shd w:val="clear" w:color="auto" w:fill="E8EFEC"/>' if header else ""
    return f"<w:tr>{properties}" + "".join(
        f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>{cell}</w:tc>'
        for width, cell in zip(_WIDTHS, cells)
    ) + "</w:tr>"


def _paragraph(text: str, urdu: bool, format: str = "", style: str = "") -> str:
    """`urdu` sets the paragraph's direction. Words of the other script get a run of their own;
    spaces, digits and brackets stay in the paragraph's direction, so they don't jump around."""
    properties = (f'<w:pStyle w:val="{style}"/>' if style else "") + ("<w:bidi/>" if urdu else "")
    text, runs, position = _NOT_XML.sub("", text), [], 0
    for match in (_LATIN_RUN if urdu else _URDU_RUN).finditer(text):
        runs += [(text[position : match.start()], urdu), (match[0], not urdu)]
        position = match.end()
    runs.append((text[position:], urdu))
    return f"<w:p><w:pPr>{properties}</w:pPr>" + "".join(
        f'<w:r><w:rPr>{format}{"<w:rtl/>" if rtl else ""}</w:rPr><w:t xml:space="preserve">{escape(run)}</w:t></w:r>'
        for run, rtl in runs
        if run
    ) + "</w:p>"
