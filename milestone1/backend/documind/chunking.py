from __future__ import annotations

import hashlib
from typing import Any

DEFAULT_CHUNK_SIZE = 800
DEFAULT_CHUNK_OVERLAP = 150


def chunk_document(extracted: dict[str, Any], *, stored_name: str, chunk_size: int = DEFAULT_CHUNK_SIZE, chunk_overlap: int = DEFAULT_CHUNK_OVERLAP) -> list[dict[str, Any]]:
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    if chunk_overlap < 0:
        raise ValueError("chunk_overlap must be >= 0")
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be < chunk_size")

    pages: list[dict[str, Any]] = extracted.get("pages", [])
    filename: str = extracted.get("original_filename") or extracted.get("filename") or stored_name
    doc_id: str = stored_name.rsplit(".", 1)[0]

    segments: list[tuple[int | None, str]] = []
    for page_entry in pages:
        text = (page_entry.get("text") or "").strip()
        if text:
            segments.append((page_entry.get("page"), text))

    if not segments:
        full_text = (extracted.get("text") or "").strip()
        if full_text:
            segments.append((None, full_text))

    if not segments:
        return []

    chunks: list[dict[str, Any]] = []
    chunk_index = 0
    for page_number, page_text in segments:
        start = 0
        while start < len(page_text):
            end = start + chunk_size
            chunk_text = page_text[start:end].strip()
            if chunk_text:
                chunk_id = _make_chunk_id(doc_id, chunk_index)
                chunks.append({
                    "chunk_id": chunk_id,
                    "doc_id": doc_id,
                    "filename": filename,
                    "original_filename": filename,
                    "stored_name": stored_name,
                    "chunk_index": chunk_index,
                    "page": page_number,
                    "text": chunk_text,
                })
                chunk_index += 1
            step = max(1, chunk_size - chunk_overlap)
            start += step
    return chunks


def _make_chunk_id(doc_id: str, chunk_index: int) -> str:
    raw = f"{doc_id}::chunk::{chunk_index}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]
