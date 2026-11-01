from __future__ import annotations

import json
from pathlib import Path

from fastapi import HTTPException

from .config import EXTRACTED_DIR


def keyword_search_documents(query: str, owner_uid: str | None = None) -> list[dict]:
    query_text = query.strip().lower()
    if not query_text:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    from backend.database import list_document_records

    allowed_doc_ids = {
        record["stored_name"].rsplit(".", 1)[0]
        for record in list_document_records(owner_uid=owner_uid)
    }
    results = []
    for json_path in EXTRACTED_DIR.glob("*.json"):
        if json_path.stem not in allowed_doc_ids:
            continue
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        for page in data.get("pages", []):
            page_text = page.get("text", "")
            if query_text not in page_text.lower():
                continue
            text_lower = page_text.lower()
            position = text_lower.find(query_text)
            start = max(0, position - 100)
            end = min(len(page_text), position + len(query_text) + 200)
            results.append({
                "filename": data.get("filename", json_path.name),
                "page": page.get("page"),
                "snippet": page_text[start:end].strip(),
            })
    return results


def get_document_chunks_by_name(stored_name: str, doc_store: object) -> list[dict]:
    if Path(stored_name).name != stored_name:
        raise HTTPException(status_code=400, detail="Invalid document filename.")
    doc_id = stored_name.rsplit(".", 1)[0]
    return doc_store.get_document_chunks(doc_id)
