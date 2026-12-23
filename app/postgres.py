"""PostgreSQL + pgvector store. Connection details come from the standard PG* variables."""

import uuid
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .store import Chunk, Passage

# Vector search has no index on purpose: an exact scan is fast enough for a
# personal library, and approximate indexes lose results when filtering by document.
_SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS documents (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    extension text NOT NULL,
    pages int NOT NULL,
    sha256 text NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'indexing',
    message text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chunks (
    id bigserial PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    page int NOT NULL,
    content text NOT NULL,
    tokens text[] NOT NULL,
    embedding vector(1024) NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_document ON chunks (document_id);
CREATE INDEX IF NOT EXISTS chunks_tokens ON chunks USING gin (tokens);
CREATE TABLE IF NOT EXISTS paper_records (
    document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    kind text NOT NULL,
    data jsonb NOT NULL,
    PRIMARY KEY (document_id, kind)
);
CREATE TABLE IF NOT EXISTS history (
    id uuid PRIMARY KEY,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS evaluation_records (
    kind text NOT NULL,
    id uuid NOT NULL,
    data jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (kind, id)
);
"""

_PASSAGE = "c.id AS chunk_id, d.id::text AS document_id, d.name AS document_name, d.extension, c.page, c.content AS text"

_VECTOR_SEARCH = f"""
SELECT {_PASSAGE}
FROM chunks c JOIN documents d ON d.id = c.document_id
WHERE c.document_id = ANY(%(documents)s::uuid[])
ORDER BY c.embedding <=> %(vector)s::vector, c.id
LIMIT %(limit)s
"""

_ALL_PASSAGES = f"""
SELECT {_PASSAGE}
FROM chunks c JOIN documents d ON d.id = c.document_id
WHERE c.document_id = %(document)s::uuid
ORDER BY c.id
"""

# Tokens are matched directly, not through Postgres text search, which has no Urdu support.
_KEYWORD_SEARCH = f"""
WITH total AS (
    SELECT count(*)::float AS n FROM chunks WHERE document_id = ANY(%(documents)s::uuid[])
), terms AS (
    SELECT t.term, ln(1 + total.n / count(*)) AS weight
    FROM unnest(%(tokens)s::text[]) AS t(term)
    CROSS JOIN total
    JOIN chunks c ON c.tokens @> ARRAY[t.term] AND c.document_id = ANY(%(documents)s::uuid[])
    GROUP BY t.term, total.n
), scores AS (
    SELECT c.id, sum(terms.weight) AS score
    FROM terms
    JOIN chunks c ON c.tokens @> ARRAY[terms.term] AND c.document_id = ANY(%(documents)s::uuid[])
    GROUP BY c.id
)
SELECT {_PASSAGE}
FROM scores JOIN chunks c ON c.id = scores.id JOIN documents d ON d.id = c.document_id
ORDER BY scores.score DESC, c.id
LIMIT %(limit)s
"""


_CONVERSATION = "coalesce(result->>'conversation_id', id::text)"


class PostgresStore:
    def __init__(self):
        with self._connect() as db:
            db.execute(_SCHEMA)
            # Indexing runs in this process, so anything unfinished was interrupted by a restart.
            db.execute(
                "UPDATE documents SET status = 'failed', message = %s WHERE status = 'indexing'",
                ["Indexing was interrupted. Upload the file again."],
            )

    @contextmanager
    def _connect(self):
        """One short transaction: commits on success and rolls back on an error."""
        with psycopg.connect(row_factory=dict_row) as connection:
            yield connection

    # Documents

    def add_document(self, id: str, name: str, extension: str, pages: int, sha256: str, message: str) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO documents (id, name, extension, pages, sha256, message) VALUES (%s, %s, %s, %s, %s, %s)",
                [id, name, extension, pages, sha256, message],
            )

    def set_failed(self, id: str, message: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE documents SET status = 'failed', message = %s WHERE id = %s", [message, id])

    def finish_document(self, id: str, chunks: list[Chunk]) -> None:
        """Store the chunks and mark the document ready, together."""
        with self._connect() as db:
            with db.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO chunks (document_id, page, content, tokens, embedding) VALUES (%s, %s, %s, %s, %s::vector)",
                    [(id, c.page, c.text, c.tokens, str(c.vector)) for c in chunks],
                )
            db.execute("UPDATE documents SET status = 'ready' WHERE id = %s", [id])

    def list_documents(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM documents ORDER BY created_at DESC").fetchall()
        return [_plain(row) for row in rows]

    def delete_document(self, id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM documents WHERE id = %s", [id])

    def list_passages(self, document_id: str) -> list[Passage]:
        return self._search(_ALL_PASSAGES, document=document_id)

    # Work saved for one paper, and deleted with it: "notes" or "summary:<language>"

    def save_paper_record(self, document_id: str, kind: str, data: dict) -> bool:
        """False if the document no longer exists."""
        with self._connect() as db:
            saved = db.execute(
                "INSERT INTO paper_records (document_id, kind, data) "
                "SELECT id, %s, %s FROM documents WHERE id = %s "
                "ON CONFLICT (document_id, kind) DO UPDATE SET data = excluded.data",
                [kind, Jsonb(data), document_id],
            )
            return saved.rowcount == 1

    def get_paper_record(self, document_id: str, kind: str) -> dict | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT data FROM paper_records WHERE document_id = %s AND kind = %s", [document_id, kind]
            ).fetchone()
        return row["data"] if row else None

    # Search

    def vector_search(self, vector: list[float], document_ids: list[str], limit: int) -> list[Passage]:
        return self._search(_VECTOR_SEARCH, vector=str(vector), documents=document_ids, limit=limit)

    def keyword_search(self, tokens: list[str], document_ids: list[str], limit: int) -> list[Passage]:
        return self._search(_KEYWORD_SEARCH, tokens=tokens, documents=document_ids, limit=limit)

    def _search(self, query: str, **values) -> list[Passage]:
        with self._connect() as db:
            return [Passage(**row) for row in db.execute(query, values).fetchall()]

    # History

    def add_history(self, result: dict) -> dict:
        with self._connect() as db:
            row = db.execute(
                "INSERT INTO history (id, result) VALUES (%s, %s) RETURNING *", [uuid.uuid4(), Jsonb(result)]
            ).fetchone()
        return _plain(row)

    def list_history(self, limit: int = 100) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM history ORDER BY created_at DESC LIMIT %s", [limit]).fetchall()
        return [_plain(row) for row in rows]

    # A conversation is the entries that share a conversation_id. Entries saved before
    # conversations existed have none, and each is a conversation of its own.

    def list_conversations(self, limit: int = 100) -> list[dict]:
        """Newest first, each with its first question."""
        with self._connect() as db:
            rows = db.execute(
                f"SELECT {_CONVERSATION} AS id, count(*) AS turns, max(created_at) AS created_at, "
                "(array_agg(result->>'question' ORDER BY created_at))[1] AS question "
                "FROM history GROUP BY 1 ORDER BY max(created_at) DESC LIMIT %s",
                [limit],
            ).fetchall()
        return [_plain(row) for row in rows]

    def get_conversation(self, id: str) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(f"SELECT * FROM history WHERE {_CONVERSATION} = %s ORDER BY created_at", [id]).fetchall()
        return [_plain(row) for row in rows]

    def delete_conversation(self, id: str) -> None:
        with self._connect() as db:
            db.execute(f"DELETE FROM history WHERE {_CONVERSATION} = %s", [id])

    def delete_history(self, id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM history WHERE id = %s", [id])

    # Other saved items: kind is "case" or "run" (evaluation), or "review" (a review table)

    def save_record(self, kind: str, id: str, data: dict) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO evaluation_records (kind, id, data) VALUES (%s, %s, %s) "
                "ON CONFLICT (kind, id) DO UPDATE SET data = excluded.data",
                [kind, id, Jsonb(data)],
            )

    def list_records(self, kind: str) -> list[dict]:
        """Oldest first."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, data, created_at FROM evaluation_records WHERE kind = %s ORDER BY created_at, id", [kind]
            ).fetchall()
        return [_plain(row) for row in rows]

    def delete_record(self, kind: str, id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM evaluation_records WHERE kind = %s AND id = %s", [kind, id])


def _plain(row: dict) -> dict:
    return row | {"id": str(row["id"]), "created_at": row["created_at"].isoformat()}
