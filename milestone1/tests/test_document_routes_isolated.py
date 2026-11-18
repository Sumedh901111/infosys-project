from __future__ import annotations

import asyncio
import importlib
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile


@pytest.fixture

def api_module(monkeypatch):
    from backend import database
    from backend.documind import vector_store

    monkeypatch.setattr(database, "initialize_database", lambda: None)
    monkeypatch.setattr(vector_store, "is_ready", lambda: True)
    api = importlib.import_module("backend.main")
    monkeypatch.setattr(api, "is_ready", lambda: True)
    monkeypatch.setattr(api, "ensure_vector_store_ready", lambda: None)
    return api


def _request(user=None):
    return SimpleNamespace(state=SimpleNamespace(user=user or {"uid": "user-1", "role": "user"}))


def test_repository_creation_uses_verified_user_uid(api_module, monkeypatch):
    captured = {}
    monkeypatch.setattr(api_module, "list_repositories", lambda owner_uid: [])
    monkeypatch.setattr(api_module, "create_repository", lambda record: captured.update(record) or record)

    result = api_module.create_document_repository(
        api_module.RepositoryCreateRequest(name="  Site Safety  "),
        _request(),
    )

    assert result["name"] == "Site Safety"
    assert captured["owner_uid"] == "user-1"
    assert "role" not in captured


def test_repository_creation_rejects_case_insensitive_duplicate(api_module, monkeypatch):
    monkeypatch.setattr(
        api_module,
        "list_repositories",
        lambda owner_uid: [{"name": "Site Safety"}],
    )

    with pytest.raises(HTTPException) as error:
        api_module.create_document_repository(
            api_module.RepositoryCreateRequest(name="site safety"),
            _request(),
        )

    assert error.value.status_code == 409


def test_batch_upload_forwards_repository_category_and_owner(api_module, monkeypatch):
    captured = []
    monkeypatch.setattr(api_module, "get_repository", lambda repository_id, owner_uid: {"repository_id": repository_id})

    async def fake_save(file, owner_uid, **metadata):
        captured.append((file.filename, owner_uid, metadata))
        return {"stored_name": file.filename, "filename": file.filename, "path": "/private/path"}

    monkeypatch.setattr(api_module, "save_uploaded_document", fake_save)
    files = [
        UploadFile(filename="one.txt", file=BytesIO(b"one")),
        UploadFile(filename="two.txt", file=BytesIO(b"two")),
    ]

    result = asyncio.run(api_module.upload_document(
        _request(),
        file=None,
        files=files,
        repository_id="repo-1",
        category="SOPs",
    ))

    assert result["uploaded_count"] == 2
    assert [entry[1] for entry in captured] == ["user-1", "user-1"]
    assert all(entry[2]["repository_id"] == "repo-1" for entry in captured)
    assert all(entry[2]["category"] == "SOPs" for entry in captured)
    assert "path" not in result["documents"][0]


def test_document_list_passes_filter_values_and_user_scope(api_module, monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(api_module, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(api_module, "list_document_records", lambda **filters: captured.update(filters) or [])
    monkeypatch.setattr(api_module, "indexed_doc_ids", lambda owner_uid: set())

    result = api_module.list_documents(
        _request(),
        repository_id="repo-1",
        category="SOPs",
        file_type="PDF",
        status="indexed",
        title="permit",
    )

    assert result == {"documents": [], "total": 0}
    assert captured == {
        "owner_uid": "user-1",
        "repository_id": "repo-1",
        "category": "SOPs",
        "file_type": "PDF",
        "status": "indexed",
        "title": "permit",
    }


def test_semantic_search_applies_repository_and_category_filters(api_module, monkeypatch):
    captured = {}
    monkeypatch.setattr(api_module, "total_chunks", lambda owner_uid: 1)
    monkeypatch.setattr(api_module, "embed_query", lambda query: [0.1, 0.2])

    def fake_search(embedding, **filters):
        captured.update(filters)
        return [{
            "stored_name": "doc-1.pdf",
            "original_filename": "Safety Manual.pdf",
            "repository": "North Site",
            "repository_id": "repo-1",
            "category": "Safety Manuals",
            "section_heading": "Working at Height",
            "page": 4,
            "similarity": 0.82,
            "distance": 0.18,
            "text": "Use fall protection equipment.",
        }]

    monkeypatch.setattr(api_module, "vector_search", fake_search)
    result = api_module.semantic_search(
        api_module.SemanticSearchRequest(
            query="fall prevention",
            repository_id="repo-1",
            category="Safety Manuals",
        ),
        _request(),
    )

    assert captured == {
        "top_k": 8,
        "owner_uid": "user-1",
        "repository_id": "repo-1",
        "category": "Safety Manuals",
        "query_text": "fall prevention",
    }
    assert result["results"][0]["section_heading"] == "Working at Height"
    assert result["results"][0]["page"] == 4


def test_document_delete_removes_index_and_temp_files(api_module, monkeypatch, tmp_path):
    upload_dir = tmp_path / "uploads"
    extracted_dir = tmp_path / "extracted"
    upload_dir.mkdir()
    extracted_dir.mkdir()
    stored_name = "doc-1.txt"
    uploaded_file = upload_dir / stored_name
    extracted_file = extracted_dir / "doc-1.json"
    uploaded_file.write_text("source", encoding="utf-8")
    extracted_file.write_text("{}", encoding="utf-8")
    removed_chunks = []
    deleted_records = []

    monkeypatch.setattr(api_module, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(api_module, "EXTRACTED_DIR", extracted_dir)
    monkeypatch.setattr(api_module, "require_owned_document", lambda name, user: (uploaded_file, {}))
    monkeypatch.setattr(api_module, "remove_document", lambda doc_id, owner_uid: removed_chunks.append((doc_id, owner_uid)))
    monkeypatch.setattr(api_module, "delete_document_record", lambda name, owner_uid: deleted_records.append((name, owner_uid)))

    result = api_module.delete_document(stored_name, _request())

    assert result["stored_name"] == stored_name
    assert not uploaded_file.exists()
    assert not extracted_file.exists()
    assert removed_chunks == [("doc-1", "user-1")]
    assert deleted_records == [(stored_name, "user-1")]
