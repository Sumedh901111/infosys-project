from __future__ import annotations

from backend import database


def _record(analysis_id, owner_uid, media_type, detections, assessment):
    if isinstance(assessment, dict):
        assessment = {**assessment, "violation_details": [
            {**entry, "bbox_xyxy": entry.get("bbox_xyxy", [1, 2, 10, 12])}
            if isinstance(entry, dict) and entry.get("class_name") and entry.get("confidence") is not None else entry
            for entry in assessment.get("violation_details", [])
        ]}
    return {
        "analysis_id": analysis_id,
        "original_filename": f"{analysis_id}.jpg",
        "stored_filename": f"{analysis_id}.jpg",
        "media_type": media_type,
        "size_bytes": 10,
        "status": "completed",
        "detections": detections,
        "safety_assessment": assessment,
        "owner_uid": owner_uid,
    }


def test_analytics_people_and_confirmed_violations_are_saved_and_user_scoped(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "analytics.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()

    database.create_analysis(_record(
        "image-user-a",
        "user-a",
        "image",
        [
            {"class_name": "person", "confidence": 0.9},
            {"class_name": "person", "confidence": 0.5},
            {"class_name": "helmet", "confidence": 0.95},
            {"class_name": "no_gloves", "confidence": 0.92},
        ],
        {
            "status": "completed",
            "unique_person_count": 1,
            "person_assessments": [{"person_id": "person-1", "safety_score": 50, "risk_level": "high"}],
            "violation_details": [{"person_id": "person-1", "item": "gloves", "class_name": "no_gloves", "confidence": 0.92}],
        },
    ))
    database.create_analysis(_record(
        "video-user-a",
        "user-a",
        "video",
        [
            {"class_name": "person", "confidence": 0.8},
            {"class_name": "person", "confidence": 0.82},
        ],
        {"status": "not_available", "person_assessments": [], "violation_details": []},
    ))
    database.create_analysis(_record(
        "image-user-b",
        "user-b",
        "image",
        [{"class_name": "person", "confidence": 0.95}],
        {
            "status": "completed",
            "unique_person_count": 1,
            "person_assessments": [{"person_id": "person-1", "safety_score": 0, "risk_level": "high"}],
            "violation_details": [
                {"person_id": "person-1", "item": "helmet", "class_name": "no_helmet", "confidence": 0.94},
                {"person_id": "person-1", "item": "gloves", "class_name": "no_gloves", "confidence": 0.92},
            ],
        },
    ))

    result = database.analytics_summary(
        owner_uid="user-a",
        safety_rules_configured=True,
        safety_rule_config={"required_items": ["helmet", "gloves"]},
    )

    assert result["completed_analyses"] == 2
    assert result["total_people_detected"] == 4
    assert result["ppe_detection_count"] == 1
    assert result["ppe_class_distribution"] == [
        {"label": "Helmet", "count": 1},
        {"label": "Vest", "count": 0},
        {"label": "Gloves", "count": 0},
        {"label": "Boots", "count": 0},
        {"label": "Goggles", "count": 0},
    ]
    assert result["confirmed_violation_count"] == 1
    assert result["model_indicated_violation_count"] == 1
    assert result["violation_distribution"] == [{"label": "Missing Gloves", "count": 1}]
    assert result["assessed_person_count"] == 1


def test_analytics_normalizes_five_ppe_categories_and_deduplicates_confirmed_assessment_items(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "canonical.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()

    database.create_analysis(_record(
        "canonical-user-a",
        "user-a",
        "image",
        [
            {"class_name": "Helmet", "confidence": 0.96},
            {"class_name": "Safety Vest", "confidence": 0.91},
            {"class_name": "GLOVES", "confidence": 0.88},
            {"class_name": "safety_boots", "confidence": 0.84},
            {"class_name": "Goggles", "confidence": 0.83},
            {"class_name": "No_Gloves", "confidence": 0.97},
            {"class_name": "No_Boots", "confidence": 0.95},
            {"class_name": "No_Helmet", "confidence": 0.94},
            {"class_name": "No_Goggle", "confidence": 0.93},
        ],
        {
            "status": "completed",
            "person_assessments": [{"person_id": "worker-1", "safety_score": 75, "risk_level": "moderate"}],
            "violation_details": [
                {"person_id": "worker-1", "item": "gloves", "class_name": "no_gloves", "confidence": 0.97},
                {"person_id": "worker-1", "item": "Gloves", "class_name": "No_Gloves", "confidence": 0.97},
                {"person_id": "worker-1", "item": "boots", "class_name": "no_boots", "confidence": 0.95},
            ],
        },
    ))

    result = database.analytics_summary(owner_uid="user-a", safety_rules_configured=True)
    assert result["ppe_detection_count"] == 5
    assert result["ppe_class_distribution"] == [
        {"label": "Helmet", "count": 1},
        {"label": "Vest", "count": 1},
        {"label": "Gloves", "count": 1},
        {"label": "Boots", "count": 1},
        {"label": "Goggles", "count": 1},
    ]
    assert result["confirmed_violation_count"] == 2
    assert result["violation_distribution"] == [
        {"label": "Missing Gloves", "count": 1},
        {"label": "Missing Boots", "count": 1},
    ]
    assert result["configured_ppe_score_percent"] == 75
    assert result["resolution_tracking_available"] is True
    assert result["resolved_violation_count"] == 0
    assert result["pending_violation_count"] == 2


def test_dashboard_and_analytics_surfaces_expose_requested_saved_record_views():
    from pathlib import Path

    frontend = Path(__file__).resolve().parents[1] / "frontend"
    dashboard = (frontend / "index.html").read_text(encoding="utf-8")
    analytics = (frontend / "analytics.html").read_text(encoding="utf-8")
    app_script = (frontend / "app.js").read_text(encoding="utf-8")

    for element_id in ("homeAnalyses", "homeViolations", "homeResolvedViolations", "homeCompliance"):
        assert f'id="{element_id}"' in dashboard
    assert dashboard.count('class="quick-action-card"') == 4
    for chart_id in ("dashboardPpeChart", "dashboardViolationChart", "dashboardHistoryChart"):
        assert f'id="{chart_id}"' in dashboard
    for element_id in ("metricAnalyses", "metricConfirmedViolations", "metricResolvedViolations", "metricCompliance", "metricPeople", "metricAssessments", "metricDocuments"):
        assert f'id="{element_id}"' in analytics
    assert 'id="confirmedPpeChart"' in analytics
    assert 'requestJson("/api/knowledge/stats")' in app_script
