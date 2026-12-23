"""Routes for the slow research tasks: summaries, review tables and their progress."""

import uuid
from typing import Callable, Literal

from fastapi import BackgroundTasks, FastAPI
from fastapi.responses import Response
from pydantic import BaseModel

from .errors import UserError
from .export import to_csv, to_docx
from .jobs import Jobs
from .review import Reviewer
from .summary import Summarizer

Language = Literal["", "en", "ur", "roman"]  # empty means the paper's own language


class SummaryRequest(BaseModel):
    language: Language = ""
    again: bool = False


class ReviewRequest(BaseModel):
    document_ids: list[uuid.UUID]
    language: Literal["en", "ur", "roman"] = "en"


MAX_PAPERS = 20
_EXPORTS = {
    "csv": (to_csv, "text/csv; charset=utf-8"),
    "docx": (to_docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
}


def add_research_routes(app: FastAPI, summarizer: Summarizer, reviewer: Reviewer, find_document: Callable) -> None:
    jobs = Jobs()
    store = reviewer.store

    def find_ready(id: uuid.UUID) -> dict:
        document = find_document(id)
        if document["status"] != "ready":
            raise UserError(f'"{document["name"]}" is not ready yet.', 409)
        return document

    @app.get("/api/jobs")
    def list_jobs():
        return jobs.list()

    @app.post("/api/jobs/{id}/stop")
    def stop_job(id: uuid.UUID):
        jobs.stop(str(id))
        return {}

    @app.get("/api/documents/{id}/summary")
    def saved_summary(id: uuid.UUID, language: Language = ""):
        return {"summary": summarizer.saved(find_ready(id)["id"], language)}

    @app.post("/api/documents/{id}/summary", status_code=202)
    def start_summary(id: uuid.UUID, body: SummaryRequest, background: BackgroundTasks):
        document = find_ready(id)
        language = summarizer.resolve(document["id"], body.language)
        job, is_new = jobs.add("summary", document_ids=[document["id"]], language=language)

        def work(report) -> str:
            summarizer.summarize(document, language, report, body.again)
            return document["id"]

        if is_new:
            background.add_task(jobs.run, job["id"], work)
        return job

    @app.get("/api/reviews")
    def list_reviews():
        return store.list_records("review")[::-1]

    @app.post("/api/reviews", status_code=202)
    def start_review(body: ReviewRequest, background: BackgroundTasks):
        ids = list(dict.fromkeys(body.document_ids))
        if not 2 <= len(ids) <= MAX_PAPERS:
            raise UserError(f"Tick 2 to {MAX_PAPERS} documents for a review table.")
        documents = [find_ready(id) for id in ids]
        job, is_new = jobs.add("review", document_ids=[d["id"] for d in documents], language=body.language)

        def work(report) -> str:
            reviewer.build(job["id"], documents, body.language, report)
            return job["id"]

        if is_new:
            background.add_task(jobs.run, job["id"], work)
        return job

    @app.get("/api/reviews/{id}/export/{format}")
    def export_review(id: uuid.UUID, format: Literal["csv", "docx"]):
        for record in store.list_records("review"):
            if record["id"] == str(id):
                write, media_type = _EXPORTS[format]
                name = f"literature-review-{record['created_at'][:10]}.{format}"
                headers = {"Content-Disposition": f'attachment; filename="{name}"'}
                return Response(write(record["data"]), media_type=media_type, headers=headers)
        raise UserError("This table no longer exists.", 404)

    @app.delete("/api/reviews/{id}", status_code=204)
    def delete_review(id: uuid.UUID):
        store.delete_record("review", str(id))
