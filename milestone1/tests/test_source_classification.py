from backend.repositories import classify_source_type


def test_source_type_classification_is_conservative_and_uses_existing_category():
    assert classify_source_type("Safety Manuals", "ppe.pdf") == "authoritative_safety"
    assert classify_source_type("Audit Reports", "audit.pdf") == "inspection_report"
    assert classify_source_type("Other Documents", "VigilantAI_Report_abc.pdf") == "generated_analysis"
    assert classify_source_type("Other Documents", "unknown.pdf") == "general_document"
