from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier, Event, Lock
from types import ModuleType
import sys

from fastapi.testclient import TestClient

from backend.main import app
from backend.documind import embeddings
import pytest
from backend import auth

client = TestClient(app, headers={"Authorization": "Bearer test-admin-token"})


@pytest.fixture(autouse=True)
def setup_auth(monkeypatch):
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(auth, "verify_id_token", lambda token: {"uid": "admin-uid", "email": "admin@example.com", "role": "admin"})


def test_document_upload_extract_and_index_flow():
    payload = b"This is a sample project document about PPE compliance for construction teams. "
    payload += b"The document mentions helmets, gloves, boots, and safety vests."

    try:
        response = client.post(
            "/api/documents/upload",
            files={"file": ("sample-doc.txt", BytesIO(payload), "text/plain")},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["stored_name"].endswith(".txt")
        stored_name = body["stored_name"]
        doc_id = stored_name.split(".")[0]

        extract_response = client.post(f"/api/documents/{stored_name}/extract")
        assert extract_response.status_code == 200, extract_response.text
        assert extract_response.json()["processing_status"] in {"completed", "no_text_found"}

        text_response = client.get(f"/api/documents/{stored_name}/text")
        assert text_response.status_code == 200, text_response.text
        assert "PPE" in text_response.json()["text"]

        index_response = client.post(f"/api/documents/{stored_name}/index")
        assert index_response.status_code == 200, index_response.text
        assert index_response.json()["status"] == "indexed"

        search_response = client.post(
            "/api/knowledge/search",
            json={"query": "construction safety PPE gloves", "top_k": 3},
        )
        assert search_response.status_code == 200, search_response.text
        data = search_response.json()
        assert data["total_results"] >= 1
        assert any(result["stored_name"] == stored_name for result in data["results"])
    finally:
        if "stored_name" in locals():
            from backend.documind.config import UPLOAD_DIR, EXTRACTED_DIR
            from backend.documind.vector_store import remove_document
            from backend.database import delete_document_record
            remove_document(doc_id)
            delete_document_record(stored_name)
            (UPLOAD_DIR / stored_name).unlink(missing_ok=True)
            (EXTRACTED_DIR / f"{doc_id}.json").unlink(missing_ok=True)


def test_keyword_search_and_stats_endpoints():
    response = client.get("/api/search?q=PPE")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total_results"] >= 0

    stats = client.get("/api/knowledge/stats")
    assert stats.status_code == 200, stats.text
    body = stats.json()
    assert "total_documents" in body
    assert "indexed_documents" in body


def test_concurrent_first_use_loads_embedding_model_once(monkeypatch):
    construction_started = Event()
    release_construction = Event()
    construction_lock = Lock()
    construction_count = 0
    original_model = embeddings._model

    class FakeSentenceTransformer:
        def __init__(self, model_name):
            nonlocal construction_count
            with construction_lock:
                construction_count += 1
            construction_started.set()
            assert release_construction.wait(timeout=5)

        def get_sentence_embedding_dimension(self):
            return 384

    fake_module = ModuleType("sentence_transformers")
    fake_module.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)
    monkeypatch.setattr(embeddings, "_model", None)
    start = Barrier(3)

    def get_model():
        start.wait(timeout=5)
        return embeddings._get_model()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(get_model) for _ in range(2)]
            start.wait(timeout=5)
            assert construction_started.wait(timeout=5)
            release_construction.set()
            models = [future.result(timeout=5) for future in futures]
    finally:
        release_construction.set()
        embeddings._model = original_model

    assert construction_count == 1
    assert models[0] is models[1]
