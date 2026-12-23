"""Split page text into overlapping chunks that end at sentence boundaries."""

import re

_CLOSERS = r"[\"'”’»)\]]*"
# Latin marks need whitespace after them, so "3.5" is safe. The Urdu full stop
# is often typed with no space after it.
_BOUNDARY = re.compile(rf"[.!?؟…]{_CLOSERS}\s+|۔{_CLOSERS}\s*|\n{{2,}}")
_ABBREVIATION = re.compile(r"(?:\b(?:al|fig|figs|eq|dr|prof|mr|mrs|ms|vs|cf|sec|ref|e\.g|i\.e)|\b[A-Z])\.\s+$", re.I)


def split_sentences(text: str) -> list[str]:
    sentences, start = [], 0
    for match in _BOUNDARY.finditer(text):
        if _ABBREVIATION.search(text[max(0, match.start() - 8) : match.end()]):
            continue
        sentences.append(text[start : match.end()])
        start = match.end()
    sentences.append(text[start:])
    return [" ".join(s.split()) for s in sentences if s.strip()]


def chunk_page(text: str, size: int, overlap: int) -> list[str]:
    """Chunks never cross a page, so every citation points to exactly one page."""
    pieces = []
    for sentence in split_sentences(text):
        pieces += _cut(sentence, size, overlap)

    chunks: list[str] = []
    current: list[str] = []
    for piece in pieces:
        if current and _length(current) + 1 + len(piece) > size:
            chunks.append(" ".join(current))
            current = _tail(current, overlap)
            if _length(current) + 1 + len(piece) > size:
                current = []
        current.append(piece)
    if current:
        chunks.append(" ".join(current))
    return chunks


def _cut(sentence: str, size: int, overlap: int) -> list[str]:
    """Cut a sentence that is too long at spaces, repeating some words so no cut loses its context."""
    pieces, start = [], 0
    while len(sentence) - start > size:
        end = sentence.rfind(" ", start + overlap + 1, start + size + 1)
        if end < 0:
            end = start + size
        pieces.append(sentence[start:end])
        space = sentence.find(" ", end - overlap, end)
        start = space + 1 if space >= 0 else end
    return pieces + [sentence[start:].strip()]


def _length(sentences: list[str]) -> int:
    return len(" ".join(sentences))


def _tail(sentences: list[str], overlap: int) -> list[str]:
    """The last sentence, plus earlier ones while they fit in the overlap."""
    start = len(sentences) - 1
    while start > 0 and _length(sentences[start - 1 :]) <= overlap:
        start -= 1
    return sentences[start:]
