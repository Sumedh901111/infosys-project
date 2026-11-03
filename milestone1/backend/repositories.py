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
