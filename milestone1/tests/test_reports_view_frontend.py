from pathlib import Path


APP_JS = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
REPORTS_HTML = (Path(__file__).resolve().parents[1] / "frontend" / "reports.html").read_text(encoding="utf-8")
ENTERPRISE_CSS = (Path(__file__).resolve().parents[1] / "frontend" / "enterprise.css").read_text(encoding="utf-8")


def test_reports_view_action_opens_analysis_detail_and_pdf_is_separate_download():
    assert 'view.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`' in APP_JS
    assert 'downloadPdfReport(record.analysis_id, pdf, "resultsNotice")' in APP_JS
    assert "fetchAuthenticatedBlob(path)" in APP_JS
    assert 'makeElement(video ? "video" : "img", "report-table-preview")' in APP_JS
    assert 'class="report-table"' in REPORTS_HTML
    assert "Media / Filename" in REPORTS_HTML
    assert "Annotated Preview" in REPORTS_HTML
    assert "Download Annotated Media" in APP_JS
    assert "requestJson(`/api/results/${encodeURIComponent(analysisId)}`)" in APP_JS
    assert '"Download original"' in APP_JS
    assert 'id="needsReviewRows"' in REPORTS_HTML
    assert 'id="confirmedReportsRows"' in REPORTS_HTML
    assert 'id="noViolationRows"' in REPORTS_HTML
    assert "media_type === \"video\" ? \"Video\" : \"Image\"" in APP_JS
    assert "min-width: 1480px" in ENTERPRISE_CSS
    assert "overflow-x: auto" in ENTERPRISE_CSS
    assert "overflow-wrap: break-word; word-break: normal" in ENTERPRISE_CSS
    assert 'id="assessmentReviewDecision"' not in REPORTS_HTML
    assert 'id="confirmViolationReview"' in REPORTS_HTML
    assert 'id="markNoViolationReview"' in REPORTS_HTML
    assert 'Previous Reports' in REPORTS_HTML
    assert 'report-outcome-grid' not in REPORTS_HTML
    assert "VigilantAuth.authorizedFetch(" in APP_JS[APP_JS.index("async function downloadOriginalAnalysisMedia") : APP_JS.index("async function downloadWorkplaceSummaryPdf")]


def test_confirmed_and_uncertain_ppe_are_rendered_in_separate_report_columns():
    assert REPORTS_HTML.count("<th>Needs Review</th>") == 3
    assert "const needsReviewSummary = (record, outcome) =>" in APP_JS
    assert 'outcome !== "confirmed_violation" || !violations.length' in APP_JS
    assert 'makeElement("span", "muted-copy", "—")' in APP_JS
    assert 'reviewCell.append(needsReviewSummary(record, outcome))' in APP_JS
    assert "row.append(mediaCell, typeCell, dateCell, statusCell, missingCell, reviewCell, previewCell, actionsCell)" in APP_JS
    assert 'confirmedViolations.some((violation) => violation.person_id === person.person_id' in APP_JS
    assert 'confirmedMissing ? "Confirmed Missing" : "Needs review"' in APP_JS
