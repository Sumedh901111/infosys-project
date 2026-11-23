from pathlib import Path


FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
HOME = (FRONTEND / "index.html").read_text(encoding="utf-8")
DASHBOARD = (FRONTEND / "analytics.html").read_text(encoding="utf-8")
WORKFLOW = (FRONTEND / "workflow.html").read_text(encoding="utf-8")
APP_JS = (FRONTEND / "app.js").read_text(encoding="utf-8")
STYLES = (FRONTEND / "enterprise.css").read_text(encoding="utf-8")


def test_dashboard_adds_only_compact_latest_saved_analysis_section():
    assert "LATEST SAVED ANALYSIS" in DASHBOARD
    assert "Latest PPE review" in DASHBOARD
    assert 'href="/reports.html"' in DASHBOARD
    assert 'id="latestAnalysisContent"' in DASHBOARD
    assert 'id="latestAnalysisNotice"' in DASHBOARD
    assert 'id="dashboardStartDate"' not in DASHBOARD
    assert 'id="dashboardMediaType"' not in DASHBOARD
    assert "Review Required" not in DASHBOARD
    assert 'id="recentViolations"' not in DASHBOARD
    assert 'id="latestAnalysisContent"' not in HOME
    assert 'id="recentActivity"' in HOME


def test_latest_analysis_uses_authenticated_saved_record_media_and_report_id():
    assert 'requestJson("/api/results?status=completed&limit=1")' in APP_JS
    assert "renderLatestSavedAnalysis(container, record)" in APP_JS
    assert "previewLink.href = analysisHref" in APP_JS
    assert "loadAuthenticatedMedia(media, mediaUrl)" in APP_JS
    assert 'downloadPdfReport(record.analysis_id, reportButton, "latestAnalysisNotice")' in APP_JS
    assert "assessment?.violation_details" in APP_JS
    assert "PPE detections" in APP_JS


def test_workflow_page_describes_three_user_facing_milestones():
    for title in ("Visual PPE Detection", "Document Intelligence", "Safety Assistant"):
        assert title in WORKFLOW
    assert WORKFLOW.count("class=\"workflow-step-card\"") == 18
    assert "Milestone 4" not in WORKFLOW
    assert "Visual Policy Analysis" not in WORKFLOW
    for internal_detail in ("YOLOv8", "ChromaDB", "Sentence Transformers", "SQLite", "Groq", "FastAPI", "API endpoint"):
        assert internal_detail not in WORKFLOW
    assert 'key: "safety-assistant", label: "Safety Assistant", href: "/safety-assistant"' in APP_JS


def test_latest_panel_and_workflow_have_compact_responsive_light_styles():
    assert "color-scheme: light" in STYLES
    assert ".dashboard-latest-layout" in STYLES
    assert "@media (max-width: 780px)" in STYLES
    assert "@media (max-width: 560px)" in STYLES
    assert ".workflow-steps-seven" in STYLES
    assert "grid-template-columns: minmax(0,1fr)" in STYLES
