"""HTTP API. Run with: uvicorn --factory app.main:create_app"""

import hashlib
import logging
import threading
import uuid
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, Request, UploadFile
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Settings
from .errors import UserError
from .evaluation import Evaluator
from .evaluation_api import add_evaluation_routes
from .extract import extract
from .models import Embedder, OllamaLLM, Reranker
from .pdf import highlight
from .rag import RagPipeline
from .research_api import add_research_routes
from .review import Reviewer
from .summary import Summarizer
from .text import clean, detect_language

_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    document_ids: list[uuid.UUID] = []  # empty means every document
    compare: bool = False
    conversation_id: uuid.UUID | None = None  # empty starts a new conversation
    reply_language: Literal["", "en", "ur", "roman"] = ""  # empty follows the question


class CitedPassage(BaseModel):
    page: int
    text: str = Field(min_length=1, max_length=20000)


def build_models(settings: Settings) -> tuple:
    return Embedder(settings), Reranker(settings), OllamaLLM(settings)


def create_app(settings: Settings | None = None, store=None, models: tuple | None = None) -> FastAPI:
    """The store and models are only passed in by the tests; the app uses Postgres and real models."""
    logging.basicConfig(level=logging.INFO)
    settings = settings or Settings.from_env()
    if store is None:
        from .postgres import PostgresStore

        store = PostgresStore()
    pipeline = RagPipeline(store, *(models or build_models(settings)), settings)
    uploads = settings.data_dir / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    storing = threading.Lock()

    app = FastAPI(title="Lazy UI")
    # There is no login, so refuse requests that reach this server under another site's name.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts.split(","))

    @app.exception_handler(UserError)
    def user_error(request: Request, error: UserError):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    def find_document(id: uuid.UUID) -> dict:
        for document in store.list_documents():
            if document["id"] == str(id):
                return document
        raise UserError("This document no longer exists.", 404)

    def remove_document(document: dict) -> None:
        store.delete_document(document["id"])
        (uploads / (document["id"] + document["extension"])).unlink(missing_ok=True)

    def ingest(name: str, data: bytes, background: BackgroundTasks) -> dict:
        """Check and store a file now, and index it after the response is sent."""
        extension = Path(name).suffix.lower()
        digest = hashlib.sha256(data).hexdigest()
        extracted = extract(data, extension)
        with storing:  # the same file may be uploaded twice at once
            for document in store.list_documents():
                if document["sha256"] == digest:
                    if document["status"] != "failed":
                        raise UserError(f'This file is already uploaded as "{document["name"]}".', 409)
                    remove_document(document)  # uploading a failed file again retries it
            id = str(uuid.uuid4())  # the stored path never uses the uploaded name
            (uploads / (id + extension)).write_bytes(data)
            store.add_document(id, name, extension, len(extracted.pages), digest, extracted.warning)
        background.add_task(pipeline.index, id, extracted.pages)
        return find_document(uuid.UUID(id))

    @app.get("/api/documents")
    def list_documents():
        return store.list_documents()

    @app.post("/api/documents", status_code=201)
    def upload_document(file: UploadFile, background: BackgroundTasks):
        name = clean(Path((file.filename or "").replace("\\", "/")).name)[-200:]
        limit = settings.max_upload_mb * 1024 * 1024
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise UserError(f"This file is larger than {settings.max_upload_mb} MB.", 413)
        return ingest(name, data, background)

    @app.delete("/api/documents/{id}", status_code=204)
    def delete_document(id: uuid.UUID):
        remove_document(find_document(id))

    @app.get("/api/documents/{id}/file")
    def document_file(id: uuid.UUID):
        document = find_document(id)
        return FileResponse(
            uploads / (document["id"] + document["extension"]),
            media_type=_MEDIA_TYPES[document["extension"]],
            filename=document["name"],
            content_disposition_type="inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.post("/api/documents/{id}/highlight")
    def highlighted_file(id: uuid.UUID, body: CitedPassage):
        """The PDF with the passage highlighted. The stored file is not changed."""
        document = find_document(id)
        if document["extension"] != ".pdf":
            raise UserError("Only PDF files can be highlighted.", 415)
        marked = highlight((uploads / (document["id"] + ".pdf")).read_bytes(), body.page, body.text)
        if marked is None:
            raise UserError("The exact text could not be located on this page.", 422)
        return Response(marked, media_type="application/pdf")

    @app.post("/api/ask")
    def ask(body: Question):
        question = clean(body.question).strip()
        if not question:
            raise UserError("Type a question first.")
        ready = [d["id"] for d in store.list_documents() if d["status"] == "ready"]
        selected = list(dict.fromkeys(str(id) for id in body.document_ids))
        if not ready:
            raise UserError("Upload a document first, and wait until it is ready.")
        if any(id not in ready for id in selected):
            raise UserError("A selected document was deleted or is not ready yet.")
        if body.compare and not 2 <= len(selected) <= 4:
            raise UserError("Select 2 to 4 documents to compare.")

        earlier = []
        if body.conversation_id:
            earlier = [entry["result"] for entry in store.get_conversation(str(body.conversation_id))]
            if not earlier:
                raise UserError("This conversation was deleted. Start a new one.", 404)
        standalone = pipeline.standalone(question, earlier)
        language = body.reply_language or detect_language(question)  # the rewrite may change the language
        if body.compare:
            result = pipeline.compare(standalone, selected, language)
        else:
            result = pipeline.ask(standalone, selected or ready, language)
        conversation_id = str(body.conversation_id or uuid.uuid4())
        return store.add_history(
            result | {"question": question, "standalone": standalone, "conversation_id": conversation_id}
        )

    @app.get("/api/conversations")
    def list_conversations():
        return store.list_conversations()

    @app.get("/api/conversations/{id}")
    def get_conversation(id: uuid.UUID):
        return store.get_conversation(str(id))

    @app.delete("/api/conversations/{id}", status_code=204)
    def delete_conversation(id: uuid.UUID):
        store.delete_conversation(str(id))

    @app.get("/api/history")
    def list_history():
        return store.list_history()

    @app.delete("/api/history/{id}", status_code=204)
    def delete_history(id: uuid.UUID):
        store.delete_history(str(id))

    judge = OllamaLLM(settings, settings.judge_model) if settings.judge_model else pipeline.llm
    add_evaluation_routes(app, Evaluator(pipeline, judge), ingest)

    summarizer = Summarizer(pipeline)
    add_research_routes(app, summarizer, Reviewer(pipeline, summarizer), find_document)

    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
    return app
