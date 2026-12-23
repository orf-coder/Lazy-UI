# Lazy UI

Ask questions about your documents and research papers in English, Urdu or Roman Urdu. Documents can
be in English or Urdu. Answers come back in the language of the question unless you choose another,
with numbered citations that open the PDF page and highlight the passage.

It also writes summaries of whole papers, understands follow-up questions, and builds literature review
tables that export to Word and CSV.

Everything runs on your own computer with open-weight models. There are no API keys and no paid services.

## Run it

You need [Docker](https://docs.docker.com/get-docker/), about 20 GB of free disk space and at least
16 GB of memory. An NVIDIA GPU with 8 GB of memory is recommended.

1. Copy `.env.example` to `.env` and set `POSTGRES_PASSWORD` to any long random text.
2. Start it, with an NVIDIA GPU:

   ```
   docker compose -f compose.yaml -f compose.gpu.yaml up --build
   ```

   or without one (much slower answers):

   ```
   docker compose up --build
   ```
3. Wait for the `model` container to finish downloading, then open <http://localhost:8000>.

The first document you add stays on "Preparing…" while the embedding model downloads, and the
first question waits for the reranker. Later runs use the saved copies.

**Storing the data on another drive (Windows).** In Docker Desktop, open Settings → Resources and
set the disk image location to a folder such as `<DRIVE>:\docker-data`.

**If it runs out of memory,** set `LLM_MODEL` to a smaller model such as `qwen3:4b`, and give Docker
more memory (on Windows, `memory=` in `%UserProfile%\.wslconfig`).

## How it works

| Step | What happens | Code |
|---|---|---|
| Ingest | Text is read page by page and split into overlapping chunks that end at English or Urdu sentence endings | `extract.py`, `pdf.py`, `chunking.py` |
| Index | Each chunk is embedded with BGE-M3 and stored with its document and page | `models.py`, `postgres.py` |
| Retrieve | Vector search and keyword search each find 20 passages, merged by rank | `rag.py` |
| Rerank | BGE-reranker-v2-m3 reads the question with each passage and keeps the best 5 | `rag.py` |
| Generate | A local model answers from those passages only, or says they don't contain the answer | `prompts.py` |
| Compare | Each paper is searched separately, so every paper is represented | `rag.py` |
| Follow up | Earlier turns turn a follow-up into a standalone question, which is then searched | `rag.py` |
| Summarise | Every passage is read in parts, the notes are combined, and each statement is checked | `summary.py` |
| Review table | One row per paper, taken from the checked summaries | `review.py`, `export.py` |

- **Summaries cover the whole paper.** Each passage goes into exactly one part. If a part is too long for
  the model it is split and tried again, and pages that still can't be read are listed on the summary.
- **Summary statements are checked.** A statement is left out if it contains a number that is not in the
  passages it cites, or if the model finds that they don't support it. "Not stated" is used only
  after a second search of the paper for that heading. The checker is the same small model, so it
  can be wrong: check important statements yourself.
- **Saved work is reused.** Notes and summaries are kept for each paper, and a stopped summary continues
  where it left off. Slow tasks run one at a time and keep running when the page is closed.
- **Earlier answers are never evidence.** They are used only to understand a follow-up. The answer is
  written from newly retrieved passages, and the rewritten question is shown under it.
- **Nothing is cut silently.** Ollama normally shortens a prompt that is too long without saying so. The
  app forbids that, and marks an answer that reached its length limit.
- **Highlighting** needs an exact, unique match of whole words and numbers on the cited page. If there isn't one, the page opens
  without a highlight and says so. The stored file is never changed.
- **Urdu PDFs** often store words from left to right, and PDF software then returns some of them
  backwards. `pdf.py` uses the letters' positions on the page to put them right.
- **Roman Urdu** questions are converted to English before searching, and the converted text is shown
  under the answer. Set `ROMAN_QUERY` in `.env` to `urdu` or `typed` to change that. English is a starting
  guess: run the evaluation to see which works best for your documents.
- **Keyword search** normalises Urdu first: Arabic and Urdu forms of the same letter, diacritics
  and digits all match. It uses its own ranking because Postgres text search has no Urdu support.
- **Document text is treated as data.** It is sent to the model as quoted JSON with instructions not
  to obey it, and shown in the browser as plain text. This lowers the risk of hidden instructions
  in a document, but no prompt can remove it completely.
- **Citations are checked.** Numbers that match no passage are removed, and an answer with no
  citations is flagged.

## Where your data is stored

Everything stays on your computer, in Docker volumes. Nothing is uploaded to an online service.

| Data | Where | Volume |
|---|---|---|
| Original files | `/data/uploads`, under a random name | `app-data` |
| File names, page counts and status | PostgreSQL, `documents` | `db-data` |
| Passages, their keywords and vectors | PostgreSQL, `chunks` | `db-data` |
| Reading notes and summaries | PostgreSQL, `paper_records` | `db-data` |
| Questions, answers and the passages they quoted | PostgreSQL, `history` | `db-data` |
| Review tables, evaluation questions and saved runs | PostgreSQL, `evaluation_records` | `db-data` |
| Models | `/data/models` and Ollama | `app-data`, `ollama-data` |

- Deleting a document removes its file, passages, vectors, notes and summaries. Past answers, review
  tables and saved evaluation runs keep the text they quoted until you delete them too.
- The data is not encrypted, so use disk encryption such as BitLocker if your documents are private.
- `docker compose down` keeps your data. `docker compose down -v` **erases all of it**, models included.
- Back up `db-data` and `app-data` together, as each needs the other.

## Evaluation

Open **Evaluation** from the main page. **Add sample questions** loads 33 questions and six short invented
documents: English, Urdu, Roman Urdu, cross-language, unanswerable, and one passage with hostile
instructions. Edit them or add your own; each question has an expected passage and answer.

A run compares vector search, hybrid search, and hybrid search with reranking. It also searches the
Roman Urdu questions three ways: as typed, in Urdu and in English. Runs are saved, with charts and a
list of failed questions.

| Score | Meaning |
|---|---|
| Right passage found / ranked first | Retrieval: the expected passage was kept / was at the top |
| Answers supported | Share of answer sentences supported by the passages they cite (faithfulness) |
| Answers correct | Share of answers that match the expected answer |
| Correct refusals | Share of unanswerable questions that were declined |
| Right language | Share of answers in the language asked for |
| Response time | Median time to convert, search and answer, without the time spent judging |

A run with answers makes several model calls per question and method, so it can take a long time. Don't ask
other questions meanwhile, or the times will be wrong. Clear **Include answers** to test only the search.

Read the results with care. With a small set, one or two questions change a score noticeably. The judge
is a small local model that by default is grading itself, so check a sample by hand or set `JUDGE_MODEL`.

The sample set also runs from the command line, with an extra vector + reranking comparison. Stop the app
first so two copies of the models don't fill the memory:

```
docker compose stop app
docker compose run --rm app python -m evaluation.run
```

## Settings

Any field in `app/config.py` can be set as `LAZY_<NAME>` in the app's environment, for example
`LAZY_CHUNK_CHARS` or `LAZY_KEEP`. With more memory, raising `LAZY_CONTEXT_TOKENS` and
`LAZY_PART_TOKENS` together reads a long paper in fewer parts. A different embedding model must produce 1024 numbers per chunk
(or change `vector(1024)` in `postgres.py`), and documents must be deleted and added again.

## Tests

```
pip install -r requirements-dev.txt
pytest
```

The database tests run when `PGHOST` and the other `PG*` variables point to a **test** database with
pgvector. GitHub Actions runs everything on each push. The tests use
small fake models from `tests/fakes.py`, which are never part of the app, so they check the code and
not the quality of answers.

## Limits

- A long paper takes many model calls, so without a GPU a summary can take hours. Try a short one first.
- Text in figures and images is not read, and tables are read as plain text, so check numbers from them.
- Scanned pages need OCR first, for example with [OCRmyPDF](https://ocrmypdf.readthedocs.io).
- Some older Urdu PDFs use fonts that extract as wrong letters. Many are detected, but not all. Garbled
  pages are left out of search and named on the document. Files added before this check existed
  must be deleted and added again.
- DOCX, TXT and MD files have no fixed pages, so citations point to sections.
- Roman Urdu is recognised by common words, so a very short question may be taken for English.
- PDFs added before the Urdu repair existed must be deleted and added again.
- PDF highlighting has been checked with Arabic-style Urdu fonts, not with Nastaliq fonts.
- Each question stands alone. Earlier questions are saved but not used as context.
- Error messages from the server are in English only.
- There is no login. Keep it on your own computer.

## Model licences

BGE-M3: MIT. BGE-reranker-v2-m3: Apache 2.0. Qwen3 8B: Apache 2.0.
