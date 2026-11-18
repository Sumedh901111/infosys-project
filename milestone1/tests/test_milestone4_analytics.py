from __future__ import annotations

from backend import database


def _record(analysis_id, owner_uid, media_type, detections, assessment):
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
            "violation_details": [{"person_id": "person-1", "item": "gloves", "class_name": "no_gloves"}],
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
                {"person_id": "person-1", "item": "helmet", "class_name": "no_helmet"},
                {"person_id": "person-1", "item": "gloves", "class_name": "no_gloves"},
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
    assert result["ppe_detection_count"] == 2
    assert result["ppe_class_distribution"] == [
        {"label": "Helmet", "count": 1},
        {"label": "No_Gloves", "count": 1},
    ]
    assert result["confirmed_violation_count"] == 1
    assert result["model_indicated_violation_count"] == 1
    assert result["violation_distribution"] == [{"label": "gloves", "count": 1}]
    assert result["assessed_person_count"] == 1


def test_dashboard_and_analytics_surfaces_expose_requested_saved_record_views():
    from pathlib import Path

    frontend = Path(__file__).resolve().parents[1] / "frontend"
    dashboard = (frontend / "index.html").read_text(encoding="utf-8")
    analytics = (frontend / "analytics.html").read_text(encoding="utf-8")
    app_script = (frontend / "app.js").read_text(encoding="utf-8")

    for element_id in ("homeAnalyses", "homePeople", "homeViolations", "homeDocuments"):
        assert f'id="{element_id}"' in dashboard
    assert dashboard.count('class="quick-action-card"') == 4
    for chart_id in ("dashboardPpeChart", "dashboardViolationChart", "dashboardHistoryChart"):
        assert f'id="{chart_id}"' in dashboard
    for element_id in ("metricPeople", "metricAssessments", "metricConfirmedViolations", "metricDocuments"):
        assert f'id="{element_id}"' in analytics
    assert 'id="confirmedPpeChart"' in analytics
    assert 'requestJson("/api/knowledge/stats")' in app_script
