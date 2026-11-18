from pathlib import Path


PAGE = (Path(__file__).resolve().parents[1] / "frontend" / "knowledge.html").read_text(encoding="utf-8")


def test_knowledge_results_show_source_type_and_open_source_through_authenticated_fetch():
    assert 'id="knowledgeSourceType"' in PAGE
    assert "source_type: document.getElementById(\"knowledgeSourceType\").value || null" in PAGE
    assert 'VigilantAuth.authorizedFetch(`/api/documents/${encodeURIComponent(result.stored_name)}/download`)' in PAGE
    assert 'textContent = "Open original source"' in PAGE
    assert "Read full passage" in PAGE
    assert "URL.revokeObjectURL(objectUrl)" in PAGE
