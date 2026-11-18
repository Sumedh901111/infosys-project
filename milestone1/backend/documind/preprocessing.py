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
    value = line.strip().casefold()
    # Normalize explicit page counters, but preserve numbers in actual content
    # (for example, PPE rules for a numbered zone) to avoid deleting it as boilerplate.
    value = re.sub(r"\bpage\s*\d+(?:\s+of\s+\d+)?\b", "page #", value)
    if re.fullmatch(r"\d+", value):
        return "#"
    return value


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
        if len(lines[0]) <= 120 and not re.search(r"[.!?;:]$", lines[0]):
            header_counts[_line_signature(lines[0])] += 1
        if len(lines[-1]) <= 120 and not re.search(r"[.!?;:]$", lines[-1]):
            footer_counts[_line_signature(lines[-1])] += 1
        if len(lines) > 1:
            if len(lines[-2]) <= 120 and not re.search(r"[.!?;:]$", lines[-2]):
                footer_counts[_line_signature(lines[-2])] += 1

    threshold = max(2, len(text_pages) * 0.6)
    repeated_headers = {key for key, count in header_counts.items() if count >= threshold and key}
    repeated_footers = {key for key, count in footer_counts.items() if count >= threshold and key}

    cleaned_pages = []
    repeated = repeated_headers | repeated_footers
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
        cleaned_page = {**page, "text": clean_text("\n".join(kept))}

        def clean_units(units: list[dict]) -> list[dict]:
            result = []
            for unit in units:
                text_lines = (unit.get("text") or "").splitlines()
                text = clean_text("\n".join(
                    line for line in text_lines
                    if _line_signature(line) not in repeated
                ))
                if text:
                    result.append({**unit, "text": text})
            return result

        if page.get("sections"):
            cleaned_page["sections"] = clean_units(page["sections"])
        if page.get("tables"):
            cleaned_page["tables"] = clean_units(page["tables"])
        cleaned_pages.append(cleaned_page)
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
    # Keep the top-level indexing representation in sync with cleaned page text;
    # otherwise chunking can reintroduce headers and footers stripped above.
    cleaned_sections = []
    cleaned_tables = []
    for page in cleaned_pages:
        page_number = page.get("page")
        for section in page.get("sections", []):
            cleaned_sections.append({**section, "page": section.get("page", page_number)})
        for table in page.get("tables", []):
            cleaned_tables.append({**table, "page": table.get("page", page_number)})
    sections = cleaned_sections or [
        {**section, "text": clean_text(section.get("text", ""))}
        for section in data.get("sections", [])
        if clean_text(section.get("text", ""))
    ]
    tables = cleaned_tables or [
        {**table, "text": clean_text(table.get("text", ""))}
        for table in data.get("tables", [])
        if clean_text(table.get("text", ""))
    ]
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
        "sections": sections,
        "tables": tables,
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
