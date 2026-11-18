from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.documind import indexing


def _extracted_document() -> dict:
    text = (
        "Workers must wear a helmet and safety boots while entering the active "
        "construction area. Supervisors shall verify equipment before each shift."
    )
    return {
        "status": "completed",
        "text": text,
        "original_filename": "site-safety.txt",
        "sections": [{"heading": "Personal Protective Equipment", "text": text, "page": 2}],
    }


def test_reindex_upserts_metadata_before_removing_stale_chunks(monkeypatch):
    added_chunks = {}
    removed_ids = []
    updated_state = {}
    monkeypatch.setattr(
        indexing,
        "get_document_record",
        lambda stored_name: {
            "repository_id": "repo-1",
            "repository_name": "North Site",
            "category": "Safety Manuals",
        },
    )
    monkeypatch.setattr(indexing, "get_document_chunk_ids", lambda doc_id: ["old-chunk"])
    monkeypatch.setattr(indexing, "embed_texts", lambda texts: [[0.1] * 384 for _ in texts])
    monkeypatch.setattr(indexing, "get_model_name", lambda: "test-model")
    monkeypatch.setattr(
        indexing,
        "add_chunks",
        lambda ids, texts, vectors, metadatas: (
            added_chunks.update(ids=ids, texts=texts, metadatas=metadatas) or len(ids)
        ),
    )
    monkeypatch.setattr(indexing, "remove_ids", lambda ids: removed_ids.extend(ids) or len(ids))
    monkeypatch.setattr(
        indexing,
        "update_document_index_state",
        lambda stored_name, **state: updated_state.update(state),
    )

    result = indexing.index_extracted_document(
        "doc-1.txt",
        _extracted_document(),
        owner_uid="firebase-user-1",
        reindex=True,
    )

    assert result["status"] == "indexed"
    assert len(added_chunks["ids"]) == result["chunk_count"]
    metadata = added_chunks["metadatas"][0]
    assert metadata["chunk_id"] == added_chunks["ids"][0]
    assert metadata["original_filename"] == "site-safety.txt"
    assert metadata["repository"] == "North Site"
    assert metadata["repository_id"] == "repo-1"
    assert metadata["category"] == "Safety Manuals"
    assert metadata["section_heading"] == "Personal Protective Equipment"
    assert metadata["page"] == 2
    assert metadata["page_number"] == 2
    assert metadata["document_id"] == "doc-1"
    assert metadata["owner_uid"] == "firebase-user-1"
    assert metadata["document_type"] == "Safety Manuals"
    assert metadata["source_type"] == "authoritative_safety"
    assert metadata["upload_timestamp"] == ""
    assert removed_ids == ["old-chunk"]
    assert updated_state["chunk_count"] == result["chunk_count"]
    assert updated_state["embedding_model"] == "test-model"


def test_embedding_failure_preserves_existing_chunks(monkeypatch):
    removed_ids = []
    monkeypatch.setattr(indexing, "get_document_record", lambda stored_name: {})
    monkeypatch.setattr(indexing, "get_document_chunk_ids", lambda doc_id: ["existing-chunk"])
    monkeypatch.setattr(
        indexing,
        "embed_texts",
        lambda texts: (_ for _ in ()).throw(RuntimeError("model unavailable")),
    )
    monkeypatch.setattr(indexing, "remove_ids", lambda ids: removed_ids.extend(ids))

    with pytest.raises(HTTPException, match="Embedding generation failed"):
        indexing.index_extracted_document(
            "doc-1.txt",
            _extracted_document(),
            owner_uid="firebase-user-1",
            reindex=True,
        )

    assert removed_ids == []


def test_existing_document_is_not_indexed_twice(monkeypatch):
    monkeypatch.setattr(indexing, "get_document_record", lambda stored_name: {})
    monkeypatch.setattr(indexing, "is_document_indexed", lambda doc_id, owner_uid: True)
    monkeypatch.setattr(indexing, "get_document_chunk_ids", lambda doc_id: ["chunk-1", "chunk-2"])
    monkeypatch.setattr(
        indexing,
        "embed_texts",
        lambda texts: pytest.fail("duplicate indexing must not regenerate embeddings"),
    )

    result = indexing.index_extracted_document(
        "doc-1.txt",
        _extracted_document(),
        owner_uid="firebase-user-1",
    )

    assert result["status"] == "already_indexed"
    assert result["chunk_count"] == 2
