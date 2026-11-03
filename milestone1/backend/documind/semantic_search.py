from __future__ import annotations

import json
from pathlib import Path

from fastapi import HTTPException

from .config import EXTRACTED_DIR


def keyword_search_documents(
    query: str,
    owner_uid: str | None = None,
    repository_id: str | None = None,
    category: str | None = None,
) -> list[dict]:
    query_text = query.strip().lower()
    if not query_text:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    from backend.database import list_document_records

    records = {
        record["stored_name"]: record
        for record in list_document_records(
            owner_uid=owner_uid,
            repository_id=repository_id,
            category=category,
        )
    }
    allowed_doc_ids = {
        stored_name.rsplit(".", 1)[0]: record
        for stored_name, record in records.items()
    }
    results = []
    for json_path in EXTRACTED_DIR.glob("*.json"):
        record = allowed_doc_ids.get(json_path.stem)
        if not record:
            continue
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        filename = record.get("original_filename") or data.get("filename") or json_path.name
        for page in data.get("pages", []):
            page_units = page.get("sections") or [{"heading": None, "text": page.get("text", "")}]
            for unit in page_units:
                page_text = unit.get("text") or ""
                if query_text not in page_text.lower():
                    continue
                text_lower = page_text.lower()
                position = text_lower.find(query_text)
                start = max(0, position - 120)
                end = min(len(page_text), position + len(query_text) + 240)
                results.append({
                    "filename": filename,
                    "original_filename": filename,
                    "stored_name": record["stored_name"],
                    "repository": record.get("repository_name") or "",
                    "repository_id": record.get("repository_id") or "",
                    "category": record.get("category") or "",
                    "section_heading": unit.get("heading") or "",
                    "page": page.get("page"),
                    "snippet": page_text[start:end].strip(),
                    "text": page_text,
                    "similarity": None,
                    "mode": "keyword",
                })
    return results


def get_document_chunks_by_name(stored_name: str, doc_store: object) -> list[dict]:
    if Path(stored_name).name != stored_name:
        raise HTTPException(status_code=400, detail="Invalid document filename.")
    doc_id = stored_name.rsplit(".", 1)[0]
    return doc_store.get_document_chunks(doc_id)
