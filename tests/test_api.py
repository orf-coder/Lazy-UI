import uuid

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import UserError
from app.main import create_app
from evaluation.memory_store import MemoryStore
from tests.fakes import FakeEmbedder, FakeLLM, FakeReranker
from tests.pdf import make_pdf


@pytest.fixture
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, max_upload_mb=1)
    app = create_app(settings, MemoryStore(), (FakeEmbedder(), FakeReranker(), FakeLLM()))
    return TestClient(app, base_url="http://localhost")


def upload(client, name, data):
    return client.post("/api/documents", files={"file": (name, data)})


def test_upload_ask_and_history(client):
    document = upload(client, "farm.txt", "The pump cost 500 rupees.".encode()).json()
    assert client.get("/api/documents").json()[0]["status"] == "ready"

    entry = client.post("/api/ask", json={"question": "What did the pump cost?"}).json()
    assert entry["result"]["found"] and "500" in entry["result"]["answer"]
    assert [e["id"] for e in client.get("/api/history").json()] == [entry["id"]]
    assert client.delete(f"/api/history/{entry['id']}").status_code == 204
    assert client.get("/api/history").json() == []

    assert client.delete(f"/api/documents/{document['id']}").status_code == 204
    assert client.get("/api/documents").json() == []
    assert client.get(f"/api/documents/{document['id']}/file").status_code == 404


def test_pdf_is_read_page_by_page_and_served(client):
    pytest.importorskip("pypdfium2")
    data = make_pdf("This first page is about tomatoes.", "The irrigation pump cost 500 rupees.")
    document = upload(client, "paper.pdf", data).json()
    result = client.post("/api/ask", json={"question": "What did the irrigation pump cost?"}).json()["result"]
    assert document["pages"] == 2
    assert [s["page"] for s in result["sources"] if s["cited"]] == [2]
    file = client.get(f"/api/documents/{document['id']}/file")
    assert file.content == data
    assert file.headers["content-type"] == "application/pdf"
    assert file.headers["content-disposition"].startswith("inline")


def test_cited_passage_is_highlighted_or_refused(client):
    pytest.importorskip("pypdfium2")
    id = upload(client, "paper.pdf", make_pdf("The irrigation pump cost 500 rupees.")).json()["id"]
    cited = client.post(f"/api/documents/{id}/highlight", json={"page": 1, "text": "The irrigation pump cost 500 rupees."})
    assert cited.status_code == 200 and b"/Highlight" in cited.content
    wrong = client.post(f"/api/documents/{id}/highlight", json={"page": 1, "text": "The pump cost 900 rupees."})
    assert wrong.status_code == 422 and "located" in wrong.json()["detail"]
    assert b"/Highlight" not in client.get(f"/api/documents/{id}/file").content  # the original is untouched


def test_helpful_upload_errors(client):
    pytest.importorskip("pypdfium2")
    assert "scan" in upload(client, "scan.pdf", make_pdf("", "")).json()["detail"]
    assert "damaged" in upload(client, "bad.pdf", b"hello").json()["detail"]
    assert upload(client, "big.txt", b"a" * (1024 * 1024 + 1)).status_code == 413
    assert upload(client, "a.txt", b"Same text.").status_code == 201
    assert upload(client, "b.txt", b"Same text.").status_code == 409
    assert len(client.get("/api/documents").json()) == 1


def test_compare_uses_every_paper(client):
    ids = [upload(client, f"{n}.txt", f"Paper {n}. The sample was {n}0 farms.".encode()).json()["id"] for n in (1, 2)]
    ids.append(upload(client, "3.txt", b"Nothing relevant here.").json()["id"])
    body = {"question": "What was the sample of farms?", "document_ids": ids, "compare": True}
    result = client.post("/api/ask", json=body).json()["result"]
    assert {s["document_id"] for s in result["sources"]} == set(ids)
    assert {s["document_id"] for s in result["sources"] if s["cited"]} == set(ids[:2])
    assert result["without_evidence"] == [ids[2]]
    assert client.post("/api/ask", json=body | {"document_ids": ids[:1]}).status_code == 400


def test_bad_requests(client):
    assert client.post("/api/ask", json={"question": "Anything?"}).status_code == 400  # nothing uploaded
    upload(client, "a.txt", b"Some text.")
    assert client.post("/api/ask", json={"question": "  "}).status_code == 400
    assert client.post("/api/ask", json={"question": "Hi?", "document_ids": [str(uuid.uuid4())]}).status_code == 400
    assert client.get("/api/documents/not-an-id/file").status_code == 422
    assert client.get("/api/documents", headers={"host": "evil.example"}).status_code == 400


def test_evaluation_test_set_and_runs(client):
    assert client.post("/api/evaluation/runs", json={}).status_code == 400  # no questions yet
    assert client.post("/api/evaluation/samples", json={}).status_code == 201
    cases = client.get("/api/evaluation/cases").json()
    assert len(cases) == 33 and not any(c["problem"] for c in cases)
    client.post("/api/evaluation/samples", json={})
    assert len(client.get("/api/evaluation/cases").json()) == 33  # adding twice changes nothing

    url = f"/api/evaluation/cases/{cases[0]['id']}"
    body = {k: cases[0][k] for k in ("type", "question", "document", "evidence", "answer")}
    assert client.put(url, json=body | {"evidence": "not in there"}).json()["problem"] == "passage_missing"
    assert client.put(url, json=body | {"evidence": " "}).status_code == 400
    assert client.put(url, json=body).json()["problem"] == ""
    assert client.delete(url).status_code == 204

    id = client.post("/api/evaluation/runs", json={"with_answers": True}).json()["id"]
    run = client.get("/api/evaluation/runs").json()[0]
    assert run["id"] == id and run["data"]["status"] == "done"
    assert run["data"]["question_count"] == 32 and run["data"]["failures"]
    assert client.delete(f"/api/evaluation/runs/{id}").status_code == 204
    assert client.get("/api/evaluation/runs").json() == []


def test_reply_language(client):
    upload(client, "a.txt", b"Tomatoes are red.")
    body = {"question": "library ka director kaun hai?"}
    assert client.post("/api/ask", json=body).json()["result"]["language"] == "roman"
    assert client.post("/api/ask", json=body | {"reply_language": "ur"}).json()["result"]["language"] == "ur"


def test_command_line_evaluation(monkeypatch, capsys):
    from evaluation import run

    monkeypatch.setattr(run, "build_models", lambda settings: (FakeEmbedder(), FakeReranker(), FakeLLM()))
    monkeypatch.setattr("sys.argv", ["run", "--retrieval"])
    run.main()
    output = capsys.readouterr().out
    assert "33 questions" in output and "vector_rerank" in output


def test_summary_is_made_once_and_kept(client):
    id = upload(client, "paper.txt", b"We used nets. We found 5 birds.").json()["id"]
    url = f"/api/documents/{id}/summary"
    assert client.get(url).json() == {"summary": None}
    job = client.post(url, json={}).json()
    assert [j["status"] for j in client.get("/api/jobs").json() if j["id"] == job["id"]] == ["done"]
    summary = client.get(url).json()["summary"]
    assert summary["fields"]["results"]["points"][0]["sources"][0]["page"] == 1
    assert summary["fields"]["limitations"]["state"] == "not_stated"
    assert client.get(f"{url}?language=ur").json() == {"summary": None}
    assert client.get(f"{url}?language=xx").status_code == 422
    client.delete(f"/api/documents/{id}")
    assert client.get(url).status_code == 404


def test_review_table_and_exports(client):
    ids = [upload(client, f"{n}.txt", f"We found {n} birds.".encode()).json()["id"] for n in (3, 4)]
    assert client.post("/api/reviews", json={"document_ids": ids[:1]}).status_code == 400
    job = client.post("/api/reviews", json={"document_ids": ids, "language": "en"}).json()
    done = next(j for j in client.get("/api/jobs").json() if j["id"] == job["id"])
    assert done["status"] == "done" and done["papers"] == 2
    record = client.get("/api/reviews").json()[0]
    assert [r["document_name"] for r in record["data"]["rows"]] == ["3.txt", "4.txt"]
    url = f"/api/reviews/{record['id']}"
    file = client.get(f"{url}/export/csv")
    assert "We found 4 birds. [section 1]" in file.text and "attachment" in file.headers["content-disposition"]
    assert client.get(f"{url}/export/docx").content[:2] == b"PK"
    assert client.get(f"{url}/export/exe").status_code == 422
    client.delete(f"/api/documents/{ids[0]}")
    assert client.get("/api/reviews").json() == [record]  # the table keeps its own copy
    assert client.delete(url).status_code == 204 and client.get("/api/reviews").json() == []


def test_same_file_uploaded_twice_at_once(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    import app.main

    together, extract = Barrier(2), app.main.extract

    def slow_extract(*args):
        together.wait(5)  # both uploads are being read before either is stored
        return extract(*args)

    monkeypatch.setattr(app.main, "extract", slow_extract)
    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(lambda name: upload(client, name, b"Same text.").status_code, ["a.txt", "b.txt"]))
    assert sorted(codes) == [201, 409] and len(client.get("/api/documents").json()) == 1


def test_failed_start_does_not_block_later_evaluations(tmp_path):
    class Unreliable(MemoryStore):
        broken = False

        def save_record(self, *args):
            if self.broken:
                raise UserError("Database unavailable.", 503)
            super().save_record(*args)

    store = Unreliable()
    app = create_app(Settings(data_dir=tmp_path), store, (FakeEmbedder(), FakeReranker(), FakeLLM()))
    client = TestClient(app, base_url="http://localhost")
    client.post("/api/evaluation/samples", json={})
    store.broken = True
    assert client.post("/api/evaluation/runs", json={"with_answers": False}).status_code == 503
    store.broken = False
    assert client.post("/api/evaluation/runs", json={"with_answers": False}).status_code == 202


def test_summaries_never_enter_a_conversation(client):
    id = upload(client, "paper.txt", b"We used nets. We found 5 birds.").json()["id"]
    first = client.post("/api/ask", json={"question": "What was used, nets?"}).json()["result"]
    client.post(f"/api/documents/{id}/summary", json={})
    entries = client.get(f"/api/conversations/{first['conversation_id']}").json()
    assert [e["result"]["question"] for e in entries] == ["What was used, nets?"]
    assert len(client.get("/api/conversations").json()) == 1
