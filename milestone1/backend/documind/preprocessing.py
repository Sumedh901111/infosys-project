from __future__ import annotations

import re
from collections import Counter


MIN_MEANINGFUL_CHARS = 40
HEADER_FOOTER_MIN_PAGES = 3


def clean_text(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n +", "\n", text)
    text = re.sub(r" *\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _line_signature(line: str) -> str:
    return re.sub(r"\d+", "#", line.strip().lower())


def strip_repeated_headers_footers(pages: list[dict]) -> list[dict]:
    text_pages = [page for page in pages if (page.get("text") or "").strip()]
    if len(text_pages) < HEADER_FOOTER_MIN_PAGES:
        return pages

    header_counts: Counter[str] = Counter()
    footer_counts: Counter[str] = Counter()
    for page in text_pages:
        lines = [line.strip() for line in page["text"].splitlines() if line.strip()]
        if not lines:
            continue
        header_counts[_line_signature(lines[0])] += 1
        footer_counts[_line_signature(lines[-1])] += 1
        if len(lines) > 1:
            footer_counts[_line_signature(lines[-2])] += 1

    threshold = max(2, len(text_pages) * 0.6)
    repeated_headers = {key for key, count in header_counts.items() if count >= threshold and key}
    repeated_footers = {key for key, count in footer_counts.items() if count >= threshold and key}

    cleaned_pages = []
    for page in pages:
        lines = (page.get("text") or "").splitlines()
        kept = []
        for index, line in enumerate(lines):
            signature = _line_signature(line)
            is_edge = index < 2 or index >= len(lines) - 2
            if is_edge and signature in repeated_headers | repeated_footers:
                continue
            if re.fullmatch(r"(page\s*)?#+\s*(of\s*#+)?", signature):
                continue
            kept.append(line)
        cleaned_pages.append({**page, "text": clean_text("\n".join(kept))})
    return cleaned_pages


def is_meaningful_text(text: str) -> bool:
    letters = re.sub(r"[^A-Za-z0-9]", "", text or "")
    return len(letters) >= MIN_MEANINGFUL_CHARS


def preprocess_extracted_document(data: dict) -> dict:
    cleaned_pages = []
    for page in strip_repeated_headers_footers(data.get("pages", [])):
        page_text = clean_text(page.get("text", ""))
        if not page_text:
            continue
        cleaned = {
            "page": page.get("page"),
            "text": page_text,
        }
        if page.get("sections"):
            cleaned["sections"] = page["sections"]
        if page.get("tables"):
            cleaned["tables"] = page["tables"]
        cleaned_pages.append(cleaned)

    full_text = "\n\n".join(page["text"] for page in cleaned_pages)
    ocr_required = bool(data.get("ocr_required"))
    error = data.get("error")
    if error:
        status = "failed"
    elif ocr_required and not is_meaningful_text(full_text):
        status = "ocr_required"
    elif not is_meaningful_text(full_text):
        status = "no_text_found"
    else:
        status = "completed"

    cleaned = {
        "filename": data.get("filename"),
        "original_filename": data.get("original_filename") or data.get("filename"),
        "stored_name": data.get("stored_name"),
        "file_type": data.get("file_type"),
        "title": data.get("title") or data.get("original_filename") or data.get("filename"),
        "document_type": data.get("document_type"),
        "page_count": data.get("page_count"),
        "character_count": len(full_text),
        "text": full_text if status == "completed" else full_text,
        "pages": cleaned_pages,
        "sections": data.get("sections") or [],
        "tables": data.get("tables") or [],
        "dates": data.get("dates") or [],
        "metadata": data.get("metadata") or {},
        "safety_rules": data.get("safety_rules") or [],
        "ocr_required": ocr_required,
        "ocr_page_count": data.get("ocr_page_count") or 0,
        "error": error,
        "status": status,
    }
    if status != "completed":
        cleaned["character_count"] = len(full_text)
    return cleaned
