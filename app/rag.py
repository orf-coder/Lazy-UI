"""The RAG pipeline: index, retrieve, generate."""

import logging
import re
from collections import Counter

from . import prompts
from .chunking import chunk_page
from .config import Settings
from .errors import UserError
from .models import PromptTooLong, ReplyCutOff
from .store import Chunk, Passage
from .text import detect_language, search_tokens

log = logging.getLogger(__name__)


class RagPipeline:
    def __init__(self, store, embedder, reranker, llm, settings: Settings):
        self.store = store
        self.embedder = embedder
        self.reranker = reranker
        self.llm = llm
        self.settings = settings

    def index(self, document_id: str, pages: list[str]) -> None:
        """Runs in the background after an upload, so failures are saved on the document."""
        try:
            size, overlap = self.settings.chunk_chars, self.settings.overlap_chars
            pieces = [(n, text) for n, page in enumerate(pages, 1) for text in chunk_page(page, size, overlap)]
            vectors = self.embedder.embed([text for _, text in pieces])
            chunks = [Chunk(n, text, search_tokens(text), v) for (n, text), v in zip(pieces, vectors)]
            self.store.finish_document(document_id, chunks)
        except Exception as error:
            log.exception("Indexing failed for document %s", document_id)
            reason = str(error) if isinstance(error, UserError) else "Indexing failed. See the server log for details."
            self.store.set_failed(document_id, reason)

    def retrieve(
        self,
        question: str,
        document_ids: list[str],
        keep: int | None = None,
        use_keywords: bool = True,
        use_reranker: bool = True,
    ) -> list[Passage]:
        limit = self.settings.candidates
        rankings = [self.store.vector_search(self.embedder.embed([question])[0], document_ids, limit)]
        if use_keywords:
            rankings.append(self.store.keyword_search(search_tokens(question), document_ids, limit))
        passages = fuse(rankings)[:limit]
        if use_reranker and passages:
            scores = self.reranker.score(question, [p.text for p in passages])
            order = sorted(range(len(passages)), key=lambda i: -scores[i])
            passages = [passages[i] for i in order]
        return passages[: keep or self.settings.keep]

    def search_text(self, question: str, form: str = "") -> str:
        """The text to search for: Roman Urdu can be converted first, everything else stays as typed."""
        form = form or self.settings.roman_query
        if form == "typed" or detect_language(question) != "roman":
            return question
        reply = self.llm.chat(prompts.convert_system(form), prompts.as_data(text=question)).strip()
        return reply.splitlines()[0][:500] if reply else question

    def standalone(self, question: str, earlier: list[dict]) -> str:
        """Rewrite a follow-up using earlier results. This is the only use of earlier answers:
        generate() never sees them, so they can't become evidence."""
        turns = [
            {"question": r.get("standalone") or r["question"], "answer": _shorten(r["answer"]) if r["found"] else ""}
            for r in earlier[-self.settings.follow_up_turns :]
        ]
        while turns:
            try:
                reply = self.llm.chat(prompts.REWRITE, prompts.as_data(conversation=turns, follow_up=question))
                return " ".join(reply.split())[:1000] or question
            except PromptTooLong:
                turns = turns[1:]
            except ReplyCutOff:
                break
        return question

    def ask(self, question: str, document_ids: list[str], reply_language: str = "", **search_options) -> dict:
        query = self.search_text(question)
        passages = self.retrieve(query, document_ids, **search_options)
        return self.generate(question, passages, reply_language) | {"searched_as": query}

    def compare(self, question: str, document_ids: list[str], reply_language: str = "") -> dict:
        """Retrieve from each paper separately, so a long paper can't crowd out the others."""
        keep = self.settings.keep_per_paper
        query = self.search_text(question)
        passages = [p for id in document_ids for p in self.retrieve(query, [id], keep)]
        result = self.generate(question, passages, reply_language, compare=True) | {"searched_as": query}
        cited = {s["document_id"] for s in result["sources"] if s["cited"]}
        return result | {"without_evidence": [id for id in document_ids if id not in cited]}

    def generate(
        self, question: str, passages: list[Passage], reply_language: str = "", compare: bool = False
    ) -> dict:
        language = reply_language or detect_language(question)
        answer, cited, cut_off = "", set(), False
        while passages:
            data = [{"number": n, "document": p.document_name, "text": p.text} for n, p in enumerate(passages, 1)]
            system = prompts.answer_system(language, compare)
            try:
                reply = self.llm.chat(system, prompts.as_data(passages=data, question=question))
            except PromptTooLong:
                if len(passages) == 1:
                    raise
                passages = without_weakest(passages, compare)  # only passages the model read are shown
                continue
            except ReplyCutOff as error:
                reply, cut_off = error.text, True
            answer, cited = parse_citations(reply, len(passages))
            break

        found = bool(answer) and not (prompts.NOT_FOUND in answer and not cited)
        return {
            "question": question,
            "language": language,
            "found": found,
            "answer": answer.replace(prompts.NOT_FOUND, "").strip() if found else prompts.NOT_FOUND_TEXT[language],
            "uncited": found and not cited,
            "cut_off": cut_off,
            "sources": [as_source(n, p, n in cited) for n, p in enumerate(passages, 1)],
        }


def _shorten(answer: str, limit: int = 600) -> str:
    """Enough of an earlier answer to see what "it" or "the second one" means, without its citations."""
    text = re.sub(r"\s*\[\d+\]", "", answer)
    return text if len(text) <= limit else text[:limit] + "…"


def as_source(number: int, passage: Passage, cited: bool) -> dict:
    return {
        "number": number,
        "cited": cited,
        "document_id": passage.document_id,
        "document_name": passage.document_name,
        "extension": passage.extension,
        "page": passage.page,
        "text": passage.text,
    }


def without_weakest(passages: list[Passage], compare: bool) -> list[Passage]:
    """Drop the lowest-ranked passage. In a comparison, take it from the paper with the most."""
    last = len(passages) - 1
    if compare:
        largest = Counter(p.document_id for p in passages).most_common(1)[0][0]
        last = max(i for i, p in enumerate(passages) if p.document_id == largest)
    return passages[:last] + passages[last + 1 :]


def fuse(rankings: list[list[Passage]], k: int = 60) -> list[Passage]:
    """Reciprocal rank fusion. Uses positions only, as the two searches' scores aren't comparable."""
    scores: dict[int, float] = {}
    passages: dict[int, Passage] = {}
    for ranking in rankings:
        for position, passage in enumerate(ranking, 1):
            scores[passage.chunk_id] = scores.get(passage.chunk_id, 0) + 1 / (k + position)
            passages[passage.chunk_id] = passage
    return sorted(passages.values(), key=lambda p: (-scores[p.chunk_id], p.chunk_id))


def parse_citations(text: str, count: int) -> tuple[str, set[int]]:
    """Rewrite citations as [1][2], and drop numbers that match no passage."""
    cited: set[int] = set()

    def replace(match: re.Match) -> str:
        numbers = [int(n) for n in re.findall(r"\d+", match[0])]  # int() also reads Urdu digits
        valid = [n for n in numbers if 1 <= n <= count]
        cited.update(valid)
        return "".join(f"[{n}]" for n in valid)

    return re.sub(r"\[\d+(?:\s*[,،]\s*\d+)*\]", replace, text).strip(), cited
