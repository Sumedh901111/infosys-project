"""Document repository categories and validation."""

from __future__ import annotations

DOCUMENT_CATEGORIES = (
    "SOPs",
    "Safety Manuals",
    "Inspection Reports",
    "Audit Reports",
    "Policies and Guidelines",
    "Training Documents",
    "Other Documents",
)

CATEGORY_DESCRIPTIONS = {
    "SOPs": "Standard Operating Procedures",
    "Safety Manuals": "Workplace safety manuals and handbooks",
    "Inspection Reports": "Site and equipment inspection reports",
    "Audit Reports": "Internal and external audit reports",
    "Policies and Guidelines": "Policies, codes of practice, and guidelines",
    "Training Documents": "Training material and competency records",
    "Other Documents": "Unclassified workplace documents",
}


def normalize_category(value: str | None) -> str:
    if not value:
        return "Other Documents"
    trimmed = value.strip()
    for category in DOCUMENT_CATEGORIES:
        if trimmed.lower() == category.lower():
            return category
    raise ValueError(
        "Unsupported document category. Choose one of: " + ", ".join(DOCUMENT_CATEGORIES)
    )


def classify_source_type(category: str | None, filename: str | None = None, title: str | None = None) -> str:
    """Conservatively classify sources without treating unknown uploads as policy."""
    name = (filename or "").casefold()
    title_text = (title or "").casefold()
    if name.startswith("vigilantai_report") or "generated inspection report" in title_text:
        return "generated_analysis"
    category_name = (category or "").casefold()
    if category_name in {"sops", "safety manuals", "policies and guidelines", "training documents"}:
        return "authoritative_safety"
    if category_name in {"inspection reports", "audit reports"}:
        return "inspection_report"
    return "general_document"
