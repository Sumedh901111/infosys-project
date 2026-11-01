from __future__ import annotations

import re


def clean_text(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n +", "\n", text)
    return text.strip()


def preprocess_extracted_document(data: dict) -> dict:
    cleaned_pages = []
    for page in data.get("pages", []):
        page_text = clean_text(page.get("text", ""))
        if page_text:
            cleaned_pages.append({"page": page.get("page"), "text": page_text})

    full_text = "\n\n".join(page["text"] for page in cleaned_pages)
    cleaned = {
        "filename": data.get("filename"),
        "file_type": data.get("file_type"),
        "page_count": data.get("page_count"),
        "character_count": len(full_text),
        "text": full_text,
        "pages": cleaned_pages,
        "status": "completed" if full_text.strip() else "no_text_found",
    }
    return cleaned
