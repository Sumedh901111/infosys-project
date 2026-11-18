from pathlib import Path


APP_JS = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")


def test_reports_view_action_opens_analysis_detail_and_pdf_is_separate_download():
    assert 'viewLink.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`' in APP_JS
    assert 'downloadPdfReport(record.analysis_id, reportBtn, "resultsNotice")' in APP_JS
    assert "loadAuthenticatedMedia(element, url)" in APP_JS
    assert "downloadAuthenticatedMedia(element, filename)" in APP_JS
    assert "requestJson(`/api/results/${encodeURIComponent(analysisId)}`)" in APP_JS
    assert '"Download original"' in APP_JS
    assert "downloadOriginalAnalysisMedia(" in APP_JS
    assert "VigilantAuth.authorizedFetch(" in APP_JS[APP_JS.index("async function downloadOriginalAnalysisMedia") : APP_JS.index("async function downloadWorkplaceSummaryPdf")]
