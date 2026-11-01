from __future__ import annotations

import json
from pathlib import Path

import fitz
from docx import Document

from fastapi import HTTPException

from .config import EXTRACTED_DIR
from .preprocessing import preprocess_extracted_document


def extract_document_text(file_path: Path, original_filename: str | None = None) -> dict:
    extension = file_path.suffix.lower()
    pages = []

    if not original_filename:
        try:
            from backend.database import get_document_record
            rec = get_document_record(file_path.name)
            if rec and rec.get("original_filename"):
                original_filename = rec["original_filename"]
        except Exception:
            pass

    display_name = original_filename or file_path.name

    if extension == ".pdf":
        with fitz.open(file_path) as pdf:
            for page_number, page in enumerate(pdf, start=1):
                page_text = page.get_text("text").strip()
                if page_text:
                    pages.append({"page": page_number, "text": page_text})
    elif extension == ".docx":
        doc = Document(file_path)
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs if paragraph.text.strip())
        pages.append({"page": None, "text": text})
    elif extension == ".txt":
        text = file_path.read_text(encoding="utf-8")
        pages.append({"page": None, "text": text})
    else:
        raise HTTPException(status_code=400, detail="Unsupported document format.")

    data = {
        "filename": display_name,
        "original_filename": display_name,
        "stored_name": file_path.name,
        "file_type": extension[1:].upper(),
        "page_count": len(pages) if extension == ".pdf" else None,
        "text": "\n\n".join(page["text"] for page in pages if page.get("text")),
        "pages": pages,
    }
    return preprocess_extracted_document(data)


def persist_extracted_document(file_path: Path, result: dict) -> Path:
    output_path = EXTRACTED_DIR / f"{file_path.stem}.json"
    temporary_path = EXTRACTED_DIR / f"{file_path.stem}.tmp"

    try:
        temporary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary_path.replace(output_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return output_path
