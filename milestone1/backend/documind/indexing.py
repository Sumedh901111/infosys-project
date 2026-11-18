from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.database import get_document_record, update_document_index_state
from backend.repositories import classify_source_type
from .chunking import chunk_document
from .embeddings import embed_texts, get_model_name
from .vector_store import add_chunks, get_document_chunk_ids, is_document_indexed, remove_ids


def index_extracted_document(
    stored_name: str,
    extracted: dict[str, Any],
    *,
    owner_uid: str,
    reindex: bool = False,
    persist_status: bool = True,
) -> dict[str, Any]:
    doc_id = stored_name.rsplit(".", 1)[0]
    record = get_document_record(stored_name) or {}
    if not reindex and is_document_indexed(doc_id, owner_uid=None):
        existing_ids = get_document_chunk_ids(doc_id)
        return {
            "message": f"Document is already indexed with {len(existing_ids)} chunks.",
            "stored_name": stored_name,
            "doc_id": doc_id,
            "chunk_count": len(existing_ids),
            "embedding_model": record.get("embedding_model") or get_model_name(),
            "indexed_at": record.get("indexed_at"),
            "status": "already_indexed",
            "indexed": True,
        }

    full_text = (extracted.get("text") or "").strip()
    if extracted.get("status") != "completed" or not full_text:
        status = extracted.get("status") or "no_text_found"
        if status == "ocr_required":
            raise HTTPException(
                status_code=422,
                detail="This PDF appears scanned. OCR is required before indexing.",
            )
        raise HTTPException(status_code=422, detail="Document contains no extractable text.")

    chunks = chunk_document(
        extracted,
        stored_name=stored_name,
        repository_id=record.get("repository_id"),
        repository_name=record.get("repository_name"),
        category=record.get("category"),
        owner_uid=owner_uid,
        upload_timestamp=record.get("created_at"),
        source_type=classify_source_type(
            record.get("category"),
            record.get("original_filename") or extracted.get("original_filename"),
            extracted.get("title") or record.get("title"),
        ),
    )
    if not chunks:
        raise HTTPException(status_code=422, detail="No chunks produced from document text.")

    texts = [chunk["text"] for chunk in chunks]
    try:
        vectors = embed_texts(texts)
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Embedding generation failed: {error}") from error

    existing_ids = get_document_chunk_ids(doc_id)
    new_ids = [chunk["chunk_id"] for chunk in chunks]
    metadatas = [
        {
            "chunk_id": chunk["chunk_id"],
            "doc_id": chunk["doc_id"],
            "document_id": chunk.get("document_id") or chunk["doc_id"],
            "source": chunk.get("source") or chunk.get("original_filename") or chunk["filename"],
            "filename": chunk["filename"],
            "original_filename": chunk.get("original_filename") or chunk["filename"],
            "file_type": chunk.get("file_type") or "",
            "document_type": chunk.get("document_type") or "",
            "source_type": chunk.get("source_type") or "general_document",
            "stored_name": chunk["stored_name"],
            "repository_id": chunk.get("repository_id") or "",
            "repository": chunk.get("repository") or "",
            "category": chunk.get("category") or "",
            "section": chunk.get("section") or "",
            "subsection": chunk.get("subsection") or "",
            "section_heading": chunk.get("section_heading") or "",
            "chunk_index": chunk["chunk_index"],
            "page": "" if chunk.get("page") is None else chunk["page"],
            "page_number": "" if chunk.get("page") is None else chunk["page"],
            "upload_timestamp": chunk.get("upload_timestamp") or "",
            "owner_id": owner_uid,
            "owner_uid": owner_uid,
        }
        for chunk in chunks
    ]

    try:
        added = add_chunks(new_ids, texts, vectors, metadatas)
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Vector store error; existing index was left unchanged: {error}",
        ) from error

    stale_ids = [chunk_id for chunk_id in existing_ids if chunk_id not in set(new_ids)]
    if stale_ids:
        try:
            remove_ids(stale_ids)
        except Exception as error:
            raise HTTPException(
                status_code=500,
                detail=f"Indexed new chunks but failed to remove stale chunks: {error}",
            ) from error

    indexed_at = datetime.now(timezone.utc).isoformat()
    if persist_status:
        update_document_index_state(
            stored_name,
            indexed=True,
            indexing_status="indexed",
            chunk_count=added,
            embedding_model=get_model_name(),
            indexed_at=indexed_at,
            owner_uid=owner_uid,
        )
    return {
        "message": "Document indexed successfully.",
        "stored_name": stored_name,
        "doc_id": doc_id,
        "chunk_count": added,
        "embedding_model": get_model_name(),
        "indexed_at": indexed_at,
        "status": "indexed",
        "indexed": True,
    }


def extracted_json_path(extracted_dir: Path, stored_name: str) -> Path:
    return extracted_dir / f"{stored_name.rsplit('.', 1)[0]}.json"
