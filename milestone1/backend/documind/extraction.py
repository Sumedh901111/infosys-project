from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import fitz
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from fastapi import HTTPException

from .config import EXTRACTED_DIR
from .preprocessing import clean_text, is_meaningful_text, preprocess_extracted_document


DATE_PATTERNS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"),
    re.compile(
        r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+\d{1,2}(?:st|nd|rd|th)?,\s+\d{4}\b",
        re.I,
    ),
]
SAFETY_PATTERN = re.compile(
    r"\b(must|shall|required|ppe|helmet|hard hat|harness|goggles|gloves|boots|"
    r"hi-?vis|vest|fall protection|lockout|tagout|permit to work|emergency|"
    r"evacuation|confined space|safety procedure)\b",
    re.I,
)
HEADING_NUMBER = re.compile(r"^(\d+(\.\d+){0,4}|[A-Z]\.|appendix)\s+\S", re.I)


def extract_document_text(
    file_path: Path,
    original_filename: str | None = None,
    document_type: str | None = None,
) -> dict:
    extension = file_path.suffix.lower()
    display_name = original_filename or _lookup_original_filename(file_path.name) or file_path.name

    try:
        if extension == ".pdf":
            data = _extract_pdf(file_path, display_name, document_type)
        elif extension == ".docx":
            data = _extract_docx(file_path, display_name, document_type)
        elif extension == ".txt":
            data = _extract_txt(file_path, display_name, document_type)
        else:
            raise HTTPException(status_code=400, detail="Unsupported document format.")
    except HTTPException:
        raise
    except Exception as error:
        return preprocess_extracted_document({
            "filename": display_name,
            "original_filename": display_name,
            "stored_name": file_path.name,
            "file_type": extension[1:].upper(),
            "document_type": document_type,
            "page_count": None,
            "pages": [],
            "sections": [],
            "tables": [],
            "dates": [],
            "safety_rules": [],
            "metadata": {},
            "ocr_required": False,
            "error": str(error),
        })

    return preprocess_extracted_document(data)


def persist_extracted_document(file_path: Path, result: dict) -> Path:
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    output_path = EXTRACTED_DIR / f"{file_path.stem}.json"
    temporary_path = EXTRACTED_DIR / f"{file_path.stem}.tmp"
    try:
        temporary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary_path.replace(output_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return output_path


def _lookup_original_filename(stored_name: str) -> str | None:
    try:
        from backend.database import get_document_record
        record = get_document_record(stored_name)
        if record and record.get("original_filename"):
            return record["original_filename"]
    except Exception:
        return None
    return None


def _extract_dates(text: str) -> list[str]:
    found: list[str] = []
    for pattern in DATE_PATTERNS:
        for match in pattern.findall(text):
            if match not in found:
                found.append(match)
    return found[:40]


def _extract_safety_rules(text: str) -> list[str]:
    rules = []
    for raw in re.split(r"(?<=[.!?])\s+|\n+", text):
        sentence = clean_text(raw)
        if 24 <= len(sentence) <= 400 and SAFETY_PATTERN.search(sentence):
            rules.append(sentence)
        if len(rules) >= 40:
            break
    return rules


def _guess_title(candidates: list[str], fallback: str) -> str:
    for candidate in candidates:
        value = clean_text(candidate or "")
        if 6 <= len(value) <= 180 and not value.lower().startswith("page "):
            return value
    return fallback


def _extract_pdf(file_path: Path, display_name: str, document_type: str | None) -> dict:
    pages = []
    sections: list[dict] = []
    tables: list[dict] = []
    ocr_page_count = 0
    metadata = {}
    with fitz.open(file_path) as pdf:
        metadata = {
            key: value
            for key, value in (pdf.metadata or {}).items()
            if value
        }
        for page_number, page in enumerate(pdf, start=1):
            page_result = _extract_pdf_page(page, page_number)
            if page_result["ocr_required"]:
                ocr_page_count += 1
            pages.append({
                "page": page_number,
                "text": page_result["text"],
                "sections": page_result["sections"],
                "tables": page_result["tables"],
            })
            for section in page_result["sections"]:
                sections.append({**section, "page": page_number})
            for table in page_result["tables"]:
                tables.append({**table, "page": page_number})

    full_text = "\n\n".join(page["text"] for page in pages if page.get("text"))
    ocr_required = bool(pages) and ocr_page_count >= max(1, int(len(pages) * 0.5)) and not is_meaningful_text(full_text)
    title = _guess_title(
        [metadata.get("title", ""), next((section["heading"] for section in sections if section.get("heading")), "")],
        Path(display_name).stem.replace("_", " "),
    )
    return {
        "filename": display_name,
        "original_filename": display_name,
        "stored_name": file_path.name,
        "file_type": "PDF",
        "title": title,
        "document_type": document_type,
        "page_count": len(pages),
        "pages": pages,
        "sections": sections,
        "tables": tables,
        "dates": _extract_dates(full_text),
        "safety_rules": _extract_safety_rules(full_text),
        "metadata": metadata,
        "ocr_required": ocr_required,
        "ocr_page_count": ocr_page_count,
        "error": None,
    }


def _extract_pdf_page(page: fitz.Page, page_number: int) -> dict:
    dict_data = page.get_text("dict")
    spans = []
    sizes = []
    for block in dict_data.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            line_text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
            if not line_text:
                continue
            max_size = max((span.get("size", 0) for span in line.get("spans", [])), default=0)
            spans.append({
                "text": line_text,
                "size": max_size,
                "y": line.get("bbox", [0, 0, 0, 0])[1],
            })
            sizes.append(max_size)

    body_size = sorted(sizes)[len(sizes) // 2] if sizes else 11
    sections = []
    paragraphs: list[str] = []
    current_heading = None
    current_lines: list[str] = []

    def flush_section() -> None:
        text = clean_text("\n".join(current_lines))
        if text:
            sections.append({"heading": current_heading, "text": text, "page": page_number})
            paragraphs.append(text)
        current_lines.clear()

    for span in spans:
        is_heading = (
            span["size"] >= body_size + 1.4
            or HEADING_NUMBER.match(span["text"])
            or (span["text"] == span["text"].upper() and 8 <= len(span["text"]) <= 80)
        ) and len(span["text"].split()) <= 16
        if is_heading:
            flush_section()
            current_heading = span["text"]
            continue
        current_lines.append(span["text"])
    flush_section()

    table_texts = []
    try:
        for index, table in enumerate(page.find_tables().tables, start=1):
            markdown = table.to_markdown()
            if markdown and markdown.strip():
                table_texts.append({"table_index": index, "text": markdown.strip()})
    except Exception:
        pass

    text_parts = [section["text"] for section in sections]
    for table in table_texts:
        text_parts.append(table["text"])
    page_text = clean_text("\n\n".join(text_parts)) or clean_text(page.get_text("text"))

    image_count = sum(1 for block in dict_data.get("blocks", []) if block.get("type") == 1)
    ocr_required = image_count > 0 and not is_meaningful_text(page_text)
    return {
        "text": page_text,
        "sections": sections,
        "tables": table_texts,
        "ocr_required": ocr_required,
    }


def _iter_docx_blocks(parent):
    body = parent.element.body
    for child in body.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, parent)
        elif child.tag.endswith("}tbl"):
            yield Table(child, parent)


def _extract_docx(file_path: Path, display_name: str, document_type: str | None) -> dict:
    document = Document(file_path)
    sections: list[dict] = []
    tables: list[dict] = []
    heading_path: list[str] = []
    current_lines: list[str] = []
    title_candidates = []

    def flush() -> None:
        text = clean_text("\n".join(current_lines))
        if text:
            sections.append({
                "heading": " > ".join(heading_path) or None,
                "section": heading_path[0] if heading_path else None,
                "subsection": " > ".join(heading_path[1:]) or None,
                "text": text,
                "page": None,
            })
        current_lines.clear()

    for block in _iter_docx_blocks(document):
        if isinstance(block, Paragraph):
            text = clean_text(block.text)
            if not text:
                continue
            style_name = (block.style.name if block.style is not None else "") or ""
            if style_name.startswith("Heading") or HEADING_NUMBER.match(text):
                flush()
                style_level = re.search(r"heading\s*(\d+)", style_name, re.I)
                number_level = HEADING_NUMBER.match(text)
                if style_level:
                    level = int(style_level.group(1))
                elif number_level:
                    level = max(1, number_level.group(1).count(".") + (0 if number_level.group(1).endswith(".") else 1))
                else:
                    level = 1
                heading_path = heading_path[:max(0, level - 1)]
                heading_path.append(text)
                title_candidates.append(text)
                continue
            current_lines.append(text)
        else:
            rows = []
            for row in block.rows:
                cells = [clean_text(cell.text) for cell in row.cells]
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                table_text = "\n".join(rows)
                tables.append({"table_index": len(tables) + 1, "text": table_text, "page": None})
                current_lines.append(table_text)
    flush()

    core = document.core_properties
    metadata = {
        key: value
        for key, value in {
            "title": core.title,
            "author": core.author,
            "created": core.created.isoformat() if isinstance(core.created, datetime) else core.created,
            "subject": core.subject,
        }.items()
        if value
    }
    pages = [{
        "page": None,
        "text": "\n\n".join(section["text"] for section in sections),
        "sections": sections,
        "tables": tables,
    }]
    full_text = pages[0]["text"]
    title = _guess_title(
        [metadata.get("title", ""), *title_candidates],
        Path(display_name).stem.replace("_", " "),
    )
    return {
        "filename": display_name,
        "original_filename": display_name,
        "stored_name": file_path.name,
        "file_type": "DOCX",
        "title": title,
        "document_type": document_type,
        "page_count": None,
        "pages": pages,
        "sections": sections,
        "tables": tables,
        "dates": _extract_dates(full_text),
        "safety_rules": _extract_safety_rules(full_text),
        "metadata": metadata,
        "ocr_required": False,
        "ocr_page_count": 0,
        "error": None,
    }


def _extract_txt(file_path: Path, display_name: str, document_type: str | None) -> dict:
    text = clean_text(file_path.read_text(encoding="utf-8"))
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    sections = []
    current_heading = None
    current_lines: list[str] = []
    for paragraph in paragraphs:
        first_line = paragraph.splitlines()[0]
        if HEADING_NUMBER.match(first_line) or (len(first_line) <= 80 and first_line.isupper()):
            if current_lines:
                sections.append({
                    "heading": current_heading,
                    "section": current_heading,
                    "subsection": None,
                    "text": clean_text("\n".join(current_lines)),
                    "page": None,
                })
                current_lines = []
            current_heading = first_line
            remainder = "\n".join(paragraph.splitlines()[1:]).strip()
            if remainder:
                current_lines.append(remainder)
            continue
        current_lines.append(paragraph)
    if current_lines:
        sections.append({
            "heading": current_heading,
            "section": current_heading,
            "subsection": None,
            "text": clean_text("\n".join(current_lines)),
            "page": None,
        })
    pages = [{"page": None, "text": text, "sections": sections, "tables": []}]
    return {
        "filename": display_name,
        "original_filename": display_name,
        "stored_name": file_path.name,
        "file_type": "TXT",
        "title": _guess_title([paragraphs[0] if paragraphs else ""], Path(display_name).stem),
        "document_type": document_type,
        "page_count": None,
        "pages": pages,
        "sections": sections,
        "tables": [],
        "dates": _extract_dates(text),
        "safety_rules": _extract_safety_rules(text),
        "metadata": {},
        "ocr_required": False,
        "ocr_page_count": 0,
        "error": None,
    }
