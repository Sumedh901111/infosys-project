from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOME = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
ANALYTICS = (ROOT / "frontend" / "analytics.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
ENTERPRISE_CSS = (ROOT / "frontend" / "enterprise.css").read_text(encoding="utf-8")


def test_dashboard_has_saved_record_kpis_and_latest_review():
    assert 'id="homeCompliance"' in HOME
    assert 'id="latestAnalysisContent"' in HOME
    assert 'id="dashboardViolationChart"' in HOME
    assert 'id="dashboardPpeChart"' in HOME
    assert 'requestJson("/api/analytics")' in APP_JS
    assert 'requestJson("/api/results?status=completed&limit=1")' in APP_JS
    assert 'loadAuthenticatedMedia(media, mediaUrl)' in APP_JS
    assert "Saved workplace metrics could not be loaded from the API." in APP_JS


def test_analytics_uses_saved_data_filters_and_resolution_drilldown():
    for element_id in (
        "analyticsStartDate", "analyticsEndDate", "analyticsMediaType", "analyticsStatus",
        "analyticsClass", "applyAnalyticsFilters", "metricConfirmedViolations",
        "metricResolvedViolations", "confirmedPpeChart", "classChart", "activityChart",
    ):
        assert f'id="{element_id}"' in ANALYTICS
    assert 'requestJson(`/api/analytics?${query}`)' in APP_JS
    assert 'resolution_status=resolved' in ANALYTICS
    assert 'resolution_status"' in APP_JS
    assert 'VigilantAuth.authorizedFetch("/api/reports/workplace-summary.pdf")' in APP_JS
    assert "vigilantai-analytics" in APP_JS


def test_ui_enforces_light_theme_and_compact_responsive_layout():
    assert "color-scheme: light !important" in ENTERPRISE_CSS
    assert "prefers-color-scheme" not in ENTERPRISE_CSS
    assert "@media (max-width: 780px)" in ENTERPRISE_CSS
    assert "@media (max-width: 560px)" in ENTERPRISE_CSS
    assert ".home-metric-grid" in ENTERPRISE_CSS
    assert "theme-toggle" not in APP_JS
