"""Routes for the evaluation dashboard: the editable test set and the saved runs."""

import json
import threading
import uuid
from pathlib import Path
from typing import Callable, Literal

from fastapi import BackgroundTasks, FastAPI
from pydantic import BaseModel, Field

from .errors import UserError
from .evaluation import Evaluator

SAMPLES = Path(__file__).parent.parent / "evaluation"


class Case(BaseModel):
    type: Literal["english", "urdu", "roman", "cross", "unanswerable"]
    question: str = Field(min_length=1, max_length=2000)
    document: str = ""
    evidence: str = Field(default="", max_length=2000)
    answer: str = Field(default="", max_length=2000)


class RunOptions(BaseModel):
    with_answers: bool = True


def add_evaluation_routes(app: FastAPI, evaluator: Evaluator, ingest: Callable) -> None:
    store = evaluator.pipeline.store
    lock = threading.Lock()
    active = {"id": "", "stop": False}

    # A run lives in this process, so one still marked as running was cut off by a restart.
    for record in store.list_records("run"):
        if record["data"]["status"] == "running":
            store.save_record("run", record["id"], record["data"] | {"status": "stopped"})

    def cases_with_problems() -> list[dict]:
        records = store.list_records("case")
        problems = evaluator.problems([r["data"] for r in records])
        return [{"id": r["id"], **r["data"], "problem": p} for r, p in zip(records, problems)]

    def save_case(id: str, case: Case) -> dict:
        data = {name: getattr(case, name).strip() for name in ("type", "question", "document", "evidence", "answer")}
        if data["type"] == "unanswerable":
            data |= {"document": "", "evidence": "", "answer": ""}
        elif not all(data.values()):
            raise UserError("Fill in the document, the expected passage and the expected answer.")
        if not data["question"]:
            raise UserError("Type a question first.")
        store.save_record("case", id, data)
        return {"id": id, **data, "problem": evaluator.problems([data])[0]}

    @app.get("/api/evaluation/cases")
    def list_cases():
        return cases_with_problems()

    @app.post("/api/evaluation/cases", status_code=201)
    def add_case(case: Case):
        return save_case(str(uuid.uuid4()), case)

    @app.put("/api/evaluation/cases/{id}")
    def edit_case(id: uuid.UUID, case: Case):
        if str(id) not in [r["id"] for r in store.list_records("case")]:
            raise UserError("This question no longer exists.", 404)
        return save_case(str(id), case)

    @app.delete("/api/evaluation/cases/{id}", status_code=204)
    def delete_case(id: uuid.UUID):
        store.delete_record("case", str(id))

    @app.post("/api/evaluation/samples", status_code=201)
    def add_samples(background: BackgroundTasks):
        """Add the sample documents and questions, leaving out any that are already here."""
        names = {d["name"] for d in store.list_documents() if d["status"] != "failed"}
        for path in sorted((SAMPLES / "documents").iterdir()):
            if path.name not in names:
                ingest(path.name, path.read_bytes(), background)
        questions = {r["data"]["question"] for r in store.list_records("case")}
        for case in json.loads((SAMPLES / "questions.json").read_text(encoding="utf-8")):
            if case["question"] not in questions:
                store.save_record("case", str(uuid.uuid4()), case)
        return {}

    @app.get("/api/evaluation/runs")
    def list_runs():
        return store.list_records("run")[::-1]

    @app.post("/api/evaluation/runs", status_code=202)
    def start_run(options: RunOptions, background: BackgroundTasks):
        cases = [r["data"] for r in store.list_records("case")]
        if not cases:
            raise UserError("Add questions to the test set first.")
        with lock:
            if active["id"]:
                raise UserError("An evaluation is already running.", 409)
            id = str(uuid.uuid4())
            active.update(id=id, stop=False)

        def save_progress(run: dict) -> bool:
            store.save_record("run", id, run)
            return not active["stop"]

        def work() -> None:
            try:
                store.save_record("run", id, evaluator.run(cases, options.with_answers, on_progress=save_progress))
            finally:
                with lock:
                    active["id"] = ""

        try:
            store.save_record("run", id, {"status": "running", "done": 0, "total": 0})
        except Exception:
            active["id"] = ""  # otherwise no evaluation could start until a restart
            raise
        background.add_task(work)
        return {"id": id}

    @app.post("/api/evaluation/runs/{id}/stop")
    def stop_run(id: uuid.UUID):
        with lock:  # so a late stop can't reach the next run
            if active["id"] == str(id):
                active["stop"] = True
        return {}

    @app.delete("/api/evaluation/runs/{id}", status_code=204)
    def delete_run(id: uuid.UUID):
        if active["id"] == str(id):
            raise UserError("Stop this run before deleting it.", 409)
        store.delete_record("run", str(id))
