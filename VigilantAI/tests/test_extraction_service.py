from __future__ import annotations

import fitz
from docx import Document
from PIL import Image

from backend.documind.extraction import extract_document_text


SAFETY_TEXT = (
    "Workers must wear helmets and safety boots in the active construction area. "
    "Supervisors shall verify equipment before every shift."
)


def test_extract_pdf_preserves_page_and_sections(tmp_path):
    path = tmp_path / "safety.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), "SAFETY PROCEDURE", fontsize=18)
        page.insert_text((72, 112), SAFETY_TEXT, fontsize=11)
        pdf.save(path)

    result = extract_document_text(path, original_filename="safety.pdf")

    assert result["status"] == "completed"
    assert result["page_count"] == 1
    assert result["pages"][0]["page"] == 1
    assert result["sections"]
    assert "helmets" in result["text"]


def test_extract_docx_preserves_heading_and_table(tmp_path):
    path = tmp_path / "safety.docx"
    document = Document()
    document.add_heading("Personal Protective Equipment", level=1)
    document.add_paragraph(SAFETY_TEXT)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Equipment"
    table.cell(0, 1).text = "Required"
    table.cell(1, 0).text = "Helmet"
    table.cell(1, 1).text = "Yes"
    document.save(path)

    result = extract_document_text(path, original_filename="safety.docx")

    assert result["status"] == "completed"
    assert any(section["heading"] == "Personal Protective Equipment" for section in result["sections"])
    assert "Helmet | Yes" in result["text"]


def test_extract_txt_preserves_sections_and_page_absence(tmp_path):
    path = tmp_path / "safety.txt"
    path.write_text(f"SAFETY PROCEDURE\n\n{SAFETY_TEXT}", encoding="utf-8")

    result = extract_document_text(path, original_filename="safety.txt")

    assert result["status"] == "completed"
    assert result["pages"][0]["page"] is None
    assert result["sections"][0]["heading"] == "SAFETY PROCEDURE"
    assert "helmets" in result["text"]


def test_scanned_pdf_is_reported_as_ocr_required(tmp_path):
    image_path = tmp_path / "page.png"
    Image.new("RGB", (320, 220), "white").save(image_path)
    path = tmp_path / "scanned.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_image(page.rect, filename=str(image_path))
        pdf.save(path)

    result = extract_document_text(path, original_filename="scanned.pdf")

    assert result["status"] == "ocr_required"
    assert result["ocr_required"] is True
    assert result["text"] == ""


def test_repeated_pdf_header_footer_removed_from_indexable_sections(tmp_path):
    path = tmp_path / "repeated.pdf"
    with fitz.open() as pdf:
        for page_number in range(1, 4):
            page = pdf.new_page()
            page.insert_text((72, 65), "VIGILANT SAFETY MANUAL", fontsize=9)
            page.insert_text((72, 100), f"Section {page_number} PPE rules", fontsize=16)
            page.insert_text((72, 130), f"Workers must use helmets in work area {page_number}.", fontsize=11)
            page.insert_text((72, 780), f"Page {page_number}", fontsize=9)
        pdf.save(path)

    result = extract_document_text(path, original_filename="repeated.pdf")

    assert result["status"] == "completed"
    assert "VIGILANT SAFETY MANUAL" not in " ".join(section["text"] for section in result["sections"])
    assert "Page 1" not in " ".join(section["text"] for section in result["sections"])
    assert all(f"work area {number}" in " ".join(section["text"] for section in result["sections"]) for number in (1, 2, 3))
