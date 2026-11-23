from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOME = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
DASHBOARD = (ROOT / "frontend" / "analytics.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
ENTERPRISE_CSS = (ROOT / "frontend" / "enterprise.css").read_text(encoding="utf-8")


def test_home_has_only_landing_sections_and_five_recent_records():
    assert '<h1 class="home-hero-title">Workplace safety, in focus.</h1>' in HOME
    assert HOME.count('class="quick-action-card ') == 4
    assert 'id="mediaWorkflowHeading"' in HOME
    assert 'id="recentActivity"' in HOME
    assert 'id="latestAnalysisContent"' not in HOME
    assert 'class="safety-kpi' not in HOME
    assert 'class="chart-grid dashboard-chart-grid"' not in HOME
    assert 'limit=5' in APP_JS


def test_dashboard_has_saved_record_kpis_latest_review_and_analytics():
    assert 'data-page="dashboard"' in DASHBOARD
    assert '<h1>Dashboard</h1>' in DASHBOARD
    assert 'id="metricCompliance"' in DASHBOARD
    assert 'id="latestAnalysisContent"' in DASHBOARD
    assert 'id="classChart"' in DASHBOARD
    assert 'id="confirmedPpeChart"' in DASHBOARD
    assert 'id="outcomeChart"' in DASHBOARD
    assert 'requestJson("/api/results?status=completed&limit=1")' in APP_JS
    assert 'loadAuthenticatedMedia(media, mediaUrl)' in APP_JS
    assert 'requestJson(`/api/analytics?${query}`)' in APP_JS


def test_analytics_uses_saved_data_filters_and_resolution_drilldown():
    for element_id in (
        "analyticsStartDate", "analyticsEndDate", "analyticsMediaType", "analyticsStatus",
        "analyticsClass", "applyAnalyticsFilters", "metricConfirmedViolations",
        "metricResolvedViolations", "confirmedPpeChart", "classChart", "activityChart",
    ):
        assert f'id="{element_id}"' in DASHBOARD
    assert 'requestJson(`/api/analytics?${query}`)' in APP_JS
    assert 'resolution_status=resolved' in DASHBOARD
    assert 'resolution_status"' in APP_JS
    assert 'VigilantAuth.authorizedFetch("/api/reports/workplace-summary.pdf")' in APP_JS
    assert "vigilantai-analytics" in APP_JS


def test_ui_enforces_light_theme_and_compact_responsive_layout():
    assert "color-scheme: light !important" in ENTERPRISE_CSS
    assert "prefers-color-scheme" not in ENTERPRISE_CSS
    assert "@media (max-width: 780px)" in ENTERPRISE_CSS
    assert "@media (max-width: 560px)" in ENTERPRISE_CSS
    assert 'body[data-page="dashboard"] .analytics-summary-grid' in ENTERPRISE_CSS
    assert "theme-toggle" not in APP_JS
