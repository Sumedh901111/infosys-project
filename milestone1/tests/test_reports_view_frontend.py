from pathlib import Path


APP_JS = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")


def test_report_view_uses_authenticated_pdf_blob_and_cleans_up_tab_url():
    view = APP_JS[APP_JS.index("async function viewPdfReport") : APP_JS.index("async function downloadWorkplaceSummaryPdf")]
    assert 'window.open("about:blank", "_blank")' in view
    assert "VigilantAuth.authorizedFetch(endpoint)" in view
    assert "reportTab.location.replace(objectUrl)" in view
    assert "responseError(response)" in view
    assert "URL.revokeObjectURL(objectUrl)" in view
    assert '"Your sign-in expired. Sign in again, then retry viewing the report."' in view


def test_reports_view_action_keeps_pdf_download_and_annotated_media_routes():
    assert 'viewPdfReport(record.analysis_id, viewButton, "resultsNotice")' in APP_JS
    assert 'downloadPdfReport(record.analysis_id, reportBtn, "resultsNotice")' in APP_JS
    assert "loadAuthenticatedMedia(element, url)" in APP_JS
    assert "downloadAuthenticatedMedia(element, filename)" in APP_JS
