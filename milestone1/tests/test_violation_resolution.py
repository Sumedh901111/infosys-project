from backend import database
from pathlib import Path
import pytest


def _analysis(analysis_id, owner_uid, violations):
    violations = [{**entry, "bbox_xyxy": entry.get("bbox_xyxy", [1, 2, 10, 12])} for entry in violations]
    return {
        "analysis_id": analysis_id,
        "original_filename": f"{analysis_id}.jpg",
        "stored_filename": f"{analysis_id}.jpg",
        "media_type": "image",
        "size_bytes": 12,
        "status": "completed",
        "detections": [],
        "safety_assessment": {
            "status": "completed",
            "person_assessments": [],
            "violation_details": violations,
        },
        "owner_uid": owner_uid,
    }


def test_violation_resolution_persists_reopens_tracks_history_and_is_owner_scoped(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "resolution.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()

    database.create_analysis(_analysis("analysis-a", "user-a", [
        {"person_id": "person-1", "item": "gloves", "class_name": "no_gloves", "confidence": 0.95},
        {"person_id": "person-1", "item": "Gloves", "class_name": "No_Gloves", "confidence": 0.92},
    ]))
    database.create_analysis(_analysis("analysis-b", "user-b", [
        {"person_id": "person-2", "item": "helmet", "class_name": "no_helmet", "confidence": 0.94},
    ]))

    pending = database.list_violations(owner_uid="user-a", status="pending")
    assert len(pending) == 1
    violation = pending[0]
    assert violation["status"] == "pending"
    assert violation["evidence"] == [
        {"class_name": "no_gloves", "confidence": 0.95, "bbox_xyxy": [1, 2, 10, 12]},
        {"class_name": "No_Gloves", "confidence": 0.92, "bbox_xyxy": [1, 2, 10, 12]},
    ]
    assert database.list_violations(owner_uid="user-a", status="resolved") == []
    assert database.update_violation_status(
        violation["violation_id"], "resolved", "user-b", owner_uid="user-b"
    ) is None

    resolved = database.update_violation_status(
        violation["violation_id"], "resolved", "user-a", "Replaced damaged gloves", owner_uid="user-a"
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"]
    assert resolved["resolved_by"] == "user-a"
    assert resolved["remarks"] == "Replaced damaged gloves"
    assert database.list_violations(owner_uid="user-a", status="resolved")[0]["violation_id"] == violation["violation_id"]
    database.initialize_database()
    assert database.list_violations(owner_uid="user-a", status="resolved")[0]["violation_id"] == violation["violation_id"]
    assert len(database.get_violation_history(violation["violation_id"], owner_uid="user-a")) == 2
    assert database.update_violation_status(
        violation["violation_id"], "resolved", "user-a", owner_uid="user-a"
    ) == {"conflict": True, "status": "resolved"}

    reopened = database.update_violation_status(
        violation["violation_id"], "pending", "user-a", "Follow-up inspection required", owner_uid="user-a"
    )
    assert reopened["status"] == "pending"
    assert reopened["resolved_at"] is None
    assert reopened["resolved_by"] is None
    history = database.get_violation_history(violation["violation_id"], owner_uid="user-a")
    assert [event["new_status"] for event in history] == ["pending", "resolved", "pending"]
    assert history[1]["changed_by"] == "user-a"
    assert history[1]["remarks"] == "Replaced damaged gloves"
    assert database.get_violation_history(violation["violation_id"], owner_uid="user-b") is None
    assert len(database.list_analyses(owner_uid="user-a", resolution_status="pending")) == 1
    assert database.list_analyses(owner_uid="user-a", resolution_status="resolved") == []


def test_report_violation_filter_uses_persisted_confirmed_violation_records(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "report-filter.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    database.create_analysis(_analysis("confirmed", "user-a", [
        {"person_id": "person-1", "item": "helmet", "class_name": "no_helmet", "confidence": 0.96,
         "bbox_xyxy": [1, 2, 3, 4], "frame_index": 2},
    ]))
    database.create_analysis(_analysis("clear", "user-a", []))

    assert [row["analysis_id"] for row in database.list_analyses(owner_uid="user-a", violation=True)] == ["confirmed"]
    assert [row["analysis_id"] for row in database.list_analyses(owner_uid="user-a", violation=False)] == ["clear"]
    evidence = database.list_violations(owner_uid="user-a")[0]["evidence"]
    assert evidence == [{"class_name": "no_helmet", "confidence": 0.96, "bbox_xyxy": [1, 2, 3, 4], "frame_index": 2}]
    database.initialize_database()
    assert database.list_violations(owner_uid="user-a")[0]["evidence"] == evidence


def test_analytics_exposes_persisted_pending_and_resolved_counts(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "resolution-analytics.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    database.create_analysis(_analysis("analysis-a", "user-a", [
        {"person_id": "person-1", "item": "boots", "class_name": "no_boots", "confidence": 0.91},
    ]))
    violation = database.list_violations(owner_uid="user-a")[0]
    database.update_violation_status(violation["violation_id"], "resolved", "user-a", owner_uid="user-a")

    summary = database.analytics_summary(owner_uid="user-a")
    assert summary["confirmed_violation_count"] == 1
    assert summary["resolved_violation_count"] == 1
    assert summary["pending_violation_count"] == 0
    assert summary["resolution_percentage"] == 100
    assert summary["violation_distribution"] == [{"label": "Missing Boots", "count": 1}]
    assert database.analytics_summary(owner_uid="user-b")["confirmed_violation_count"] == 0


def test_saved_assessment_reconstructs_explicit_legacy_findings_and_attaches_resolved_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "legacy-migration.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    record = _analysis("legacy", "user-a", [])
    record["safety_assessment"]["person_assessments"] = [{
        "person_id": "person-1",
        "all_supported_items": [{
            "item": "boots",
            "status": "explicitly_missing",
            "negative_evidence": [{
                "class_name": "no_boots", "confidence": 0.93, "bbox_xyxy": [4, 5, 10, 14],
            }],
        }],
    }]
    database.create_analysis(record)
    violation = database.list_violations(owner_uid="user-a")[0]
    assert (violation["item"], violation["person_id"], violation["status"]) == ("boots", "person-1", "pending")

    database.update_violation_status(violation["violation_id"], "resolved", "user-a", owner_uid="user-a")
    detail = database.get_analysis("legacy", owner_uid="user-a")
    saved = detail["safety_assessment"]["violation_details"]
    assert len(saved) == 1
    assert saved[0]["violation_id"] == violation["violation_id"]
    assert saved[0]["resolution_status"] == "resolved"
    assert saved[0]["resolved_at"]

    # Re-initialization is idempotent and does not reset a recorded resolution.
    database.initialize_database()
    assert len(database.list_violations(owner_uid="user-a")) == 1
    assert database.list_violations(owner_uid="user-a")[0]["status"] == "resolved"


def test_database_enforces_violation_foreign_key(monkeypatch, tmp_path):
    import sqlite3

    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "foreign-keys.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    with pytest.raises(sqlite3.IntegrityError):
        with database.database_connection() as connection:
            connection.execute(
                "INSERT INTO violations (violation_id, analysis_id, person_id, item, status, created_at) "
                "VALUES ('orphan', 'missing-analysis', 'person-1', 'helmet', 'pending', '2026-01-01T00:00:00Z')"
            )


def test_authenticated_violation_routes_are_owner_scoped(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    try:
        import tiktoken
        monkeypatch.setattr(tiktoken, "get_encoding", lambda _name: SimpleNamespace(encode=lambda text, **_kwargs: list(text)))
    except ModuleNotFoundError:
        import sys
        tiktoken = SimpleNamespace(get_encoding=lambda _name: SimpleNamespace(encode=lambda text, **_kwargs: list(text)))
        monkeypatch.setitem(sys.modules, "tiktoken", tiktoken)
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "api-resolution.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    database.create_analysis(_analysis("api-analysis-a", "user-a", [
        {"person_id": "person-1", "item": "helmet", "class_name": "no_helmet", "confidence": 0.96},
    ]))
    database.create_analysis(_analysis("api-analysis-b", "user-b", [
        {"person_id": "person-2", "item": "gloves", "class_name": "no_gloves", "confidence": 0.94},
    ]))
    video_record = _analysis("api-analysis-c", "user-a", [])
    video_record["media_type"] = "video"
    video_record["original_filename"] = "North site inspection, east access corridor, evening shift - full walkthrough.mp4"
    video_record["stored_filename"] = "api-analysis-c.mp4"
    database.create_analysis(video_record)

    from backend import main as api

    monkeypatch.setattr(api, "ownership_schema_ready", lambda: True)
    monkeypatch.setattr(api, "ensure_vector_store_ready", lambda: None)

    def authenticated_user(request):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        users = {"token-a": {"uid": "user-a", "role": "user"}, "token-b": {"uid": "user-b", "role": "user"}}
        if token not in users:
            raise HTTPException(status_code=401, detail="Missing authentication token.")
        return users[token]

    monkeypatch.setattr(api, "get_current_user", authenticated_user)
    first = database.list_violations(owner_uid="user-a")[0]
    second = database.list_violations(owner_uid="user-b")[0]

    with TestClient(api.app) as client:
        assert client.get("/api/violations").status_code == 401
        headers_a = {"Authorization": "Bearer token-a"}
        headers_b = {"Authorization": "Bearer token-b"}
        listed_a = client.get("/api/violations?status=pending", headers=headers_a)
        assert listed_a.status_code == 200
        assert [item["violation_id"] for item in listed_a.json()["items"]] == [first["violation_id"]]
        assert client.patch(
            f"/api/violations/{second['violation_id']}/status",
            headers=headers_a,
            json={"status": "resolved"},
        ).status_code == 404
        resolved = client.patch(
            f"/api/violations/{first['violation_id']}/status",
            headers=headers_a,
            json={"status": "resolved", "remarks": "Checked and replaced"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["resolved_by"] == "user-a"
        assert len(client.get("/api/violations?status=resolved", headers=headers_a).json()["items"]) == 1
        assert client.get("/api/violations?status=resolved", headers=headers_b).json()["items"] == []
        assert client.get(f"/api/violations/{first['violation_id']}/history", headers=headers_b).status_code == 404
        result_rows = client.get("/api/results?resolution_status=resolved", headers=headers_a).json()["items"]
        assert [row["analysis_id"] for row in result_rows] == ["api-analysis-a"]
        category_rows = client.get("/api/results?violation_category=helmet", headers=headers_a).json()["items"]
        assert [row["analysis_id"] for row in category_rows] == ["api-analysis-a"]
        assert client.get("/api/results?violation_category=gloves", headers=headers_a).json()["items"] == []
        confirmed_rows = client.get("/api/results?violations=true", headers=headers_a).json()["items"]
        assert [row["analysis_id"] for row in confirmed_rows] == ["api-analysis-a"]
        no_violation_rows = client.get("/api/results?violations=false", headers=headers_a).json()["items"]
        assert [row["analysis_id"] for row in no_violation_rows] == ["api-analysis-c"]
        mixed_media = client.get("/api/results?status=completed", headers=headers_a).json()
        assert {row["media_type"] for row in mixed_media["items"]} == {"image", "video"}
        assert any("full walkthrough" in row["original_filename"] for row in mixed_media["items"])
        first_page = client.get("/api/results?limit=1&offset=0", headers=headers_a).json()
        second_page = client.get("/api/results?limit=1&offset=1", headers=headers_a).json()
        assert first_page["has_more"] is True
        assert first_page["total_count"] == 2
        assert len(first_page["items"]) == len(second_page["items"]) == 1
        assert first_page["items"][0]["analysis_id"] != second_page["items"][0]["analysis_id"]
        assert client.get("/api/results?status=queued", headers=headers_a).status_code == 200


def test_dashboard_reports_and_analysis_detail_expose_resolution_workflow():
    frontend = Path(__file__).resolve().parents[1] / "frontend"
    home = (frontend / "index.html").read_text(encoding="utf-8")
    dashboard = (frontend / "analytics.html").read_text(encoding="utf-8")
    reports = (frontend / "reports.html").read_text(encoding="utf-8")
    analytics = (frontend / "analytics.html").read_text(encoding="utf-8")
    app_script = (frontend / "app.js").read_text(encoding="utf-8")
    styles = (frontend / "enterprise.css").read_text(encoding="utf-8")

    assert 'href="/reports.html?violations=true"' in dashboard
    assert 'href="/reports.html?violations=true"' in analytics
    assert dashboard.count('class="metric safety-kpi safety-kpi-link"') == 3
    assert 'id="homeResolutionProgress"' not in home
    assert 'id="metricNoViolation"' in dashboard
    assert 'id="metricNeedsReview"' in dashboard
    assert 'id="outcomeChart"' in dashboard
    assert 'id="filterResolutionStatus"' in reports
    assert 'id="filterViolationCategory"' in reports
    assert 'id="resultsPrevious"' in reports
    assert 'id="resultsNext"' in reports
    assert "resultsPageStatus" in reports
    assert 'id="resultsPageStatus"' in reports
    assert 'id="retryResults"' in reports
    assert 'limit: String(pageSize), offset: String(currentOffset)' in app_script
    assert "timeoutMs: 20000" in app_script
    assert "TimeoutError" in app_script
    assert 'retryButton?.addEventListener("click", load)' in app_script
    assert 'query.set("violation_category", categoryFilter.value)' in app_script
    assert 'query.set("resolution_status", resolutionFilter.value)' in app_script
    assert 'method: "PATCH"' in app_script
    assert "/api/violations/" in app_script
    assert '"Reopen violation"' in app_script
    assert '"Mark as resolved"' in app_script
    assert "resolution-badge.resolution-resolved" in styles
    assert ".results-panel table { min-width: 1120px; }" in styles


def test_analytics_chart_headings_have_consistent_contextual_icons():
    frontend = Path(__file__).resolve().parents[1] / "frontend"
    analytics = (frontend / "analytics.html").read_text(encoding="utf-8")
    styles = (frontend / "enterprise.css").read_text(encoding="utf-8")
    assert analytics.count("analytics-heading-icon") >= 8
    assert "analytics-heading-icon.icon-teal" in styles
    assert "analytics-heading-icon.icon-red" in styles
    assert "analytics-heading-icon.icon-blue" in styles


def test_reports_page_handles_initial_status_filters_without_user_facing_unknown_category():
    frontend = Path(__file__).resolve().parents[1] / "frontend"
    reports = (frontend / "reports.html").read_text(encoding="utf-8")
    analytics = (frontend / "analytics.html").read_text(encoding="utf-8")
    app_script = (frontend / "app.js").read_text(encoding="utf-8")
    assert 'id="filterStatus"' in reports
    assert 'get("status")' in app_script
    assert 'get("violations")' in app_script
    assert 'id="filterOutcome"' in reports
    assert 'id="assessmentReviewModal"' in reports
    assert 'id="metricNoViolation"' in analytics
    assert 'id="metricNeedsReview"' in analytics
    assert 'id="outcomeChart"' in analytics
    assert "No confirmed violations. Assessment:" not in app_script
    assert "SAFE · No Violation" in app_script
    assert "Needs Review" in app_script
    assert '<option value="no_violation">No Violation</option>' in reports
    assert "Insufficient evidence to confirm missing PPE" not in app_script
