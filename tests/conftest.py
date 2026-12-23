import pytest

from app.config import Settings
from app.rag import RagPipeline
from evaluation.memory_store import MemoryStore
from tests.fakes import FakeEmbedder, FakeLLM, FakeReranker


@pytest.fixture
def pipeline():
    return RagPipeline(MemoryStore(), FakeEmbedder(), FakeReranker(), FakeLLM(), Settings())


@pytest.fixture
def add(pipeline):
    def add_document(id: str, *pages: str) -> str:
        pipeline.store.add_document(id, f"{id}.txt", ".txt", len(pages), id, "")
        pipeline.index(id, list(pages))
        return id

    return add_document
