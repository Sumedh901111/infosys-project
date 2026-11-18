from backend.documind.chunking import _token_count, chunk_document


def test_chunker_keeps_heading_context_and_uses_token_sized_windows():
    text = " ".join(
        f"Workers must wear a helmet while entering the active construction area under condition {index}."
        for index in range(90)
    )
    chunks = chunk_document(
        {
            "status": "completed",
            "file_type": "TXT",
            "original_filename": "site-safety.txt",
            "sections": [{"heading": "Personal Protective Equipment", "page": 2, "text": text}],
        },
        stored_name="doc-id.txt",
        owner_uid="user-1",
    )

    assert len(chunks) > 1
    assert all(chunk["text"].startswith("Section: Personal Protective Equipment") for chunk in chunks)
    assert all(_token_count(chunk["text"]) <= 475 for chunk in chunks)
    assert all(chunk["page"] == 2 and chunk["owner_uid"] == "user-1" for chunk in chunks)
    assert all("condition" in chunk["text"] for chunk in chunks)


def test_pdf_tables_are_indexed_without_duplicating_tables_in_sections():
    extracted = {
        "sections": [{"heading": "PPE", "text": "Use helmets in the work area.", "page": 3}],
        "tables": [{"table_index": 1, "text": "Item | Required\nHelmet | Yes", "page": 3}],
    }
    chunks = chunk_document(extracted, stored_name="doc.pdf")
    assert len(chunks) == 2
    table_chunk = next(chunk for chunk in chunks if "Table contents:" in chunk["text"])
    assert "Helmet | Yes" in table_chunk["text"]
    assert table_chunk["page"] == 3

    duplicated = {
        "sections": [{"heading": "PPE", "text": "Helmet | Yes", "page": 3}],
        "tables": [{"table_index": 1, "text": "Helmet | Yes", "page": 3}],
    }
    assert len(chunk_document(duplicated, stored_name="doc.docx")) == 1
