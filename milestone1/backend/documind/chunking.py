from __future__ import annotations

import hashlib
import re
from typing import Any

# Word-like tokens are a deterministic, dependency-free approximation. The
# embedding model's tokenizer is unavailable here without loading the model.
DEFAULT_CHUNK_SIZE = 450
DEFAULT_CHUNK_OVERLAP = 75
TOKEN_PATTERN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def chunk_document(
    extracted: dict[str, Any],
    *,
    stored_name: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    repository_id: str | None = None,
    repository_name: str | None = None,
    category: str | None = None,
    owner_uid: str | None = None,
    upload_timestamp: str | None = None,
    source_type: str | None = None,
) -> list[dict[str, Any]]:
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    if chunk_overlap < 0:
        raise ValueError("chunk_overlap must be >= 0")
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be < chunk_size")

    filename: str = extracted.get("original_filename") or extracted.get("filename") or stored_name
    doc_id: str = stored_name.rsplit(".", 1)[0]
    units = _section_units(extracted)
    chunks: list[dict[str, Any]] = []
    chunk_index = 0
    for unit in units:
        page_number = unit.get("page")
        heading = unit.get("section_heading") or ""
        prefix = f"Section: {heading}\n\n" if heading else ""
        for piece in _split_unit(unit["text"], chunk_size, chunk_overlap):
            contextual_text = prefix + piece
            chunks.append({
                "chunk_id": _make_chunk_id(doc_id, chunk_index, contextual_text),
                "doc_id": doc_id,
                "document_id": doc_id,
                "source": filename,
                "filename": filename,
                "original_filename": filename,
                "file_type": extracted.get("file_type") or stored_name.rsplit(".", 1)[-1].upper(),
                "document_type": extracted.get("document_type") or category or "",
                "source_type": source_type or "general_document",
                "stored_name": stored_name,
                "repository_id": repository_id or "",
                "repository": repository_name or "",
                "category": category or "",
                "section": unit.get("section") or "",
                "subsection": unit.get("subsection") or "",
                "section_heading": heading,
                "chunk_index": chunk_index,
                "page": page_number,
                "page_number": page_number,
                "upload_timestamp": upload_timestamp or "",
                "owner_id": owner_uid or "",
                "owner_uid": owner_uid or "",
                "text": contextual_text,
            })
            chunk_index += 1
    return chunks


def _section_units(extracted: dict[str, Any]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    sections = extracted.get("sections") or []
    for section in sections:
        text = (section.get("text") or "").strip()
        if not text:
            continue
        heading = (section.get("heading") or section.get("section_heading") or "").strip()
        section_name = (section.get("section") or heading).strip()
        subsection = (section.get("subsection") or "").strip()
        units.append({
            "page": section.get("page"),
            "section": section_name,
            "subsection": subsection,
            "section_heading": heading or " > ".join(part for part in (section_name, subsection) if part),
            "text": text,
        })

    if not units:
        for page_entry in extracted.get("pages", []):
            page_sections = page_entry.get("sections") or []
            if page_sections:
                for section in page_sections:
                    text = (section.get("text") or "").strip()
                    if text:
                        heading = (section.get("heading") or section.get("section_heading") or "").strip()
                        units.append({
                            "page": section.get("page", page_entry.get("page")),
                            "section": (section.get("section") or heading).strip(),
                            "subsection": (section.get("subsection") or "").strip(),
                            "section_heading": heading,
                            "text": text,
                        })
                continue
            text = (page_entry.get("text") or "").strip()
            if text:
                units.append({
                    "page": page_entry.get("page"), "section": "", "subsection": "",
                    "section_heading": "", "text": text,
                })

    if not units:
        full_text = (extracted.get("text") or "").strip()
        if full_text:
            units.append({"page": None, "section": "", "subsection": "", "section_heading": "", "text": full_text})

    # PDF tables are kept separately by extraction. Include them as coherent
    # passages, while avoiding duplicate DOCX tables already embedded in sections.
    existing_text = [re.sub(r"\s+", " ", unit["text"]).casefold() for unit in units]
    for table in extracted.get("tables", []):
        text = (table.get("text") or "").strip()
        normalized = re.sub(r"\s+", " ", text).casefold()
        if not normalized or any(normalized in existing for existing in existing_text):
            continue
        page = table.get("page")
        heading = table.get("heading") or f"Table {table.get('table_index', '')}".strip()
        units.append({
            "page": page, "section": heading, "subsection": "", "section_heading": heading,
            "text": f"Table contents:\n{text}",
        })
        existing_text.append(normalized)
    return units


def _token_spans(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in TOKEN_PATTERN.finditer(text)]


def _token_count(text: str) -> int:
    return len(_token_spans(text))


def _split_unit(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for paragraph in paragraphs:
        para_tokens = _token_count(paragraph)
        if para_tokens > chunk_size:
            if current:
                chunks.append("\n\n".join(current))
                current, current_tokens = [], 0
            chunks.extend(_split_long_paragraph(paragraph, chunk_size, chunk_overlap))
            continue
        candidate_tokens = current_tokens + para_tokens
        if current and candidate_tokens > chunk_size:
            chunks.append("\n\n".join(current))
            overlap = _tail_by_tokens(current, chunk_overlap)
            current = [overlap, paragraph] if overlap else [paragraph]
            current_tokens = _token_count(overlap) + para_tokens
        else:
            current.append(paragraph)
            current_tokens = candidate_tokens
    if current:
        chunks.append("\n\n".join(current))
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def _split_long_paragraph(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    sentences = [part.strip() for part in SENTENCE_SPLIT.split(text) if part.strip()]
    if not sentences:
        sentences = [text]
    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for sentence in sentences:
        sentence_tokens = _token_count(sentence)
        if sentence_tokens > chunk_size:
            if current:
                chunks.append(" ".join(current))
                current, current_tokens = [], 0
            chunks.extend(_split_by_token_windows(sentence, chunk_size, chunk_overlap))
            continue
        if current and current_tokens + sentence_tokens > chunk_size:
            chunks.append(" ".join(current))
            overlap = _tail_by_tokens(current, chunk_overlap)
            current = [overlap, sentence] if overlap else [sentence]
            current_tokens = _token_count(overlap) + sentence_tokens
        else:
            current.append(sentence)
            current_tokens += sentence_tokens
    if current:
        chunks.append(" ".join(current))
    return chunks


def _split_by_token_windows(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    spans = _token_spans(text)
    if not spans:
        return []
    step = max(1, chunk_size - chunk_overlap)
    result = []
    for start in range(0, len(spans), step):
        end = min(start + chunk_size, len(spans))
        result.append(text[spans[start][0]:spans[end - 1][1]].strip())
        if end == len(spans):
            break
    return result


def _tail_by_tokens(parts: list[str], overlap: int) -> str:
    if overlap <= 0:
        return ""
    joined = " ".join(parts)
    spans = _token_spans(joined)
    if len(spans) <= overlap:
        return joined
    return joined[spans[-overlap][0]:].strip()


def _make_chunk_id(doc_id: str, chunk_index: int, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    raw = f"{doc_id}::chunk::{chunk_index}::{digest}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]
