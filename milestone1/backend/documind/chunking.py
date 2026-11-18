from __future__ import annotations

import hashlib
import re
from typing import Any

DEFAULT_CHUNK_SIZE = 900
DEFAULT_CHUNK_OVERLAP = 120
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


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
    if not units:
        return []

    chunks: list[dict[str, Any]] = []
    chunk_index = 0
    for unit in units:
        page_number = unit.get("page")
        heading = unit.get("section_heading")
        section = unit.get("section")
        subsection = unit.get("subsection")
        text = unit["text"]
        for piece in _split_unit(text, chunk_size, chunk_overlap):
            chunk_id = _make_chunk_id(doc_id, chunk_index, piece)
            chunks.append({
                "chunk_id": chunk_id,
                "doc_id": doc_id,
                "source": filename,
                "filename": filename,
                "original_filename": filename,
                "file_type": extracted.get("file_type") or stored_name.rsplit(".", 1)[-1].upper(),
                "stored_name": stored_name,
                "repository_id": repository_id or "",
                "repository": repository_name or "",
                "category": category or "",
                "section": section or "",
                "subsection": subsection or "",
                "section_heading": heading or "",
                "chunk_index": chunk_index,
                "page": page_number,
                "owner_id": owner_uid or "",
                "owner_uid": owner_uid or "",
                "text": piece,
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

    if units:
        return units

    for page_entry in extracted.get("pages", []):
        page_sections = page_entry.get("sections") or []
        if page_sections:
            for section in page_sections:
                text = (section.get("text") or "").strip()
                if text:
                    units.append({
                        "page": section.get("page", page_entry.get("page")),
                        "section": (section.get("section") or section.get("heading") or "").strip(),
                        "subsection": (section.get("subsection") or "").strip(),
                        "section_heading": (section.get("heading") or section.get("section_heading") or "").strip(),
                        "text": text,
                    })
            continue
        text = (page_entry.get("text") or "").strip()
        if text:
            units.append({
                "page": page_entry.get("page"),
                "section": "",
                "subsection": "",
                "section_heading": "",
                "text": text,
            })

    if not units:
        full_text = (extracted.get("text") or "").strip()
        if full_text:
            units.append({"page": None, "section": "", "subsection": "", "section_heading": "", "text": full_text})
    return units


def _split_unit(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs:
        return []

    packed: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > chunk_size:
            if current:
                packed.append(current.strip())
                current = ""
            packed.extend(_split_long_paragraph(paragraph, chunk_size, chunk_overlap))
            continue
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            packed.append(current.strip())
            current = paragraph
    if current:
        packed.append(current.strip())
    return packed


def _split_long_paragraph(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    sentences = [part.strip() for part in SENTENCE_SPLIT.split(text) if part.strip()]
    if not sentences:
        return _character_windows(text, chunk_size, chunk_overlap)

    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > chunk_size:
            if current:
                pieces.append(current.strip())
                current = ""
            pieces.extend(_character_windows(sentence, chunk_size, chunk_overlap))
            continue
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            pieces.append(current.strip())
            current = sentence
    if current:
        pieces.append(current.strip())
    return pieces


def _character_windows(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    pieces = []
    start = 0
    step = max(1, chunk_size - chunk_overlap)
    while start < len(text):
        piece = text[start:start + chunk_size].strip()
        if piece:
            pieces.append(piece)
        start += step
    return pieces


def _make_chunk_id(doc_id: str, chunk_index: int, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    raw = f"{doc_id}::chunk::{chunk_index}::{digest}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]
