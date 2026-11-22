from backend import database
import pytest


def _analysis(analysis_id, assessment, media_type="image", owner_uid="reviewer-user"):
    return {
        "analysis_id": analysis_id,
        "original_filename": f"{analysis_id}.{ 'mp4' if media_type == 'video' else 'jpg' }",
        "stored_filename": f"{analysis_id}.jpg",
        "media_type": media_type,
        "size_bytes": 12,
        "status": "completed",
        "detections": [],
        "safety_assessment": assessment,
        "owner_uid": owner_uid,
    }


def _all_present_assessment():
    required = ["helmet", "vest", "gloves", "boots", "goggles"]
    classes = {"helmet": "helmet", "vest": "safety vest", "gloves": "gloves", "boots": "boots", "goggles": "goggles"}
    return {
        "status": "completed",
        "rules_configured": True,
        "configured_required_items": required,
        "person_assessments": [{
            "person_id": "person-1",
            "all_supported_items": [{"item": item, "status": "present", "positive_evidence": [{"class_name": classes[item], "confidence": 0.8, "bbox_xyxy": [1, 2, 10, 12]}]} for item in required],
        }],
        "violation_details": [],
    }


def _use_database(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "assessment-outcomes.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()


def test_assessment_outcome_requires_all_required_items_to_be_positively_present():
    assessment = _all_present_assessment()
    assert database.derive_assessment_outcome(assessment, "image") == "no_violation"
    assessment["person_assessments"][0]["all_supported_items"][4]["status"] = "insufficient_evidence"
    assert database.derive_assessment_outcome(assessment, "image") == "needs_review"
    assert database.derive_assessment_outcome(assessment, "video") == "needs_review"
    invalid_positive = _all_present_assessment()
    invalid_positive["person_assessments"][0]["all_supported_items"][0]["positive_evidence"][0]["bbox_xyxy"] = [5, 5, 5, 5]
    assert database.derive_assessment_outcome(invalid_positive, "image") == "needs_review"


def test_create_analysis_persists_each_assessment_outcome_and_filters(monkeypatch, tmp_path):
    _use_database(monkeypatch, tmp_path)
    compliant = _all_present_assessment()
    uncertain = _all_present_assessment()
    uncertain["person_assessments"][0]["all_supported_items"][0]["status"] = "insufficient_evidence"
    confirmed = _all_present_assessment()
    confirmed["violation_details"] = [{"person_id": "person-1", "item": "helmet", "class_name": "no_helmet", "confidence": 0.95, "bbox_xyxy": [1, 2, 10, 12]}]
    for analysis_id, assessment in (("compliant", compliant), ("uncertain", uncertain), ("confirmed", confirmed)):
        database.create_analysis(_analysis(analysis_id, assessment))
    assert database.get_analysis("compliant", "reviewer-user")["outcome"] == "no_violation"
    assert database.get_analysis("uncertain", "reviewer-user")["outcome"] == "needs_review"
    assert database.get_analysis("confirmed", "reviewer-user")["outcome"] == "confirmed_violation"
    assert [row["analysis_id"] for row in database.list_analyses(owner_uid="reviewer-user", outcome="no_violation")] == ["compliant"]
    assert [row["analysis_id"] for row in database.list_analyses(owner_uid="reviewer-user", outcome="needs_review")] == ["uncertain"]
    assert len(database.list_violations(owner_uid="reviewer-user")) == 1
    distribution = {row["outcome"]: row["count"] for row in database.analytics_summary(owner_uid="reviewer-user")["assessment_outcome_distribution"]}
    assert distribution == {"confirmed_violation": 1, "no_violation": 1, "needs_review": 1}


def test_reviewer_decision_persists_audit_and_violation_and_stays_owner_scoped(monkeypatch, tmp_path):
    _use_database(monkeypatch, tmp_path)
    uncertain = _all_present_assessment()
    uncertain["person_assessments"][0]["all_supported_items"][0]["status"] = "insufficient_evidence"
    database.create_analysis(_analysis("review-me", uncertain))
    assert database.record_assessment_review("review-me", "no_violation", "verified", "reviewer-user", owner_uid="other-user") is None
    result = database.record_assessment_review(
        "review-me", "confirmed_violation", "Helmet visibly absent in the original image.", "admin-user",
        person_id="person-1", item="helmet", owner_uid="reviewer-user",
    )
    assert result["decision"] == "confirmed_violation"
    record = database.get_analysis("review-me", "reviewer-user")
    assert record["outcome"] == "confirmed_violation"
    assert len(record["review_history"]) == 1
    violations = database.list_violations(owner_uid="reviewer-user")
    assert len(violations) == 1
    assert violations[0]["item"] == "helmet"
    assert violations[0]["evidence"][0]["source"] == "authorized_human_review"
    metrics = database.analytics_summary(owner_uid="reviewer-user")
    assert metrics["confirmed_violation_analysis_count"] == 1
    assert metrics["assessment_outcome_distribution"][0] == {"outcome": "confirmed_violation", "count": 1}
    with pytest.raises(ValueError):
        database.record_assessment_review("review-me", "no_violation", "", "admin-user", owner_uid="reviewer-user")


def test_no_violation_human_review_requires_no_confirmed_violation_records(monkeypatch, tmp_path):
    _use_database(monkeypatch, tmp_path)
    assessment = _all_present_assessment()
    assessment["violation_details"] = [{"person_id": "person-1", "item": "boots", "class_name": "no_boots", "confidence": 0.94, "bbox_xyxy": [1, 2, 10, 12]}]
    database.create_analysis(_analysis("already-confirmed", assessment))
    with pytest.raises(ValueError, match="Only analyses in the Needs Review queue"):
        database.record_assessment_review("already-confirmed", "no_violation", "Reviewed", "admin-user", owner_uid="reviewer-user")


def test_multi_person_review_creates_one_record_per_unique_finding(monkeypatch, tmp_path):
    _use_database(monkeypatch, tmp_path)
    assessment = _all_present_assessment()
    assessment["person_assessments"].append({**assessment["person_assessments"][0], "person_id": "person-2"})
    assessment["person_assessments"][0]["all_supported_items"][0]["status"] = "insufficient_evidence"
    database.create_analysis(_analysis("multi-review", assessment))
    result = database.record_assessment_review(
        "multi-review", "confirmed_violation", "Verified on original media.", "admin-user",
        findings=[
            {"person_id": "person-1", "item": "helmet"},
            {"person_id": "person-1", "item": "gloves"},
            {"person_id": "person-2", "item": "boots"},
            {"person_id": "person-1", "item": "helmet"},
        ], owner_uid="reviewer-user",
    )
    rows = database.list_violations(owner_uid="reviewer-user")
    assert {(row["person_id"], row["item"]) for row in rows} == {
        ("person-1", "helmet"), ("person-1", "gloves"), ("person-2", "boots")
    }
    assert len(result["findings"]) == 3
    assert len(database.get_analysis("multi-review", "reviewer-user")["review_history"]) == 3


def test_untrusted_or_low_confidence_negative_details_do_not_create_violations(monkeypatch, tmp_path):
    _use_database(monkeypatch, tmp_path)
    for key, label, confidence in (("unknown", "none", 0.99), ("low", "no_helmet", 0.2)):
        assessment = _all_present_assessment()
        assessment["violation_details"] = [{
            "person_id": "person-1", "item": "helmet", "class_name": label,
            "confidence": confidence, "bbox_xyxy": [1, 1, 10, 10],
        }]
        database.create_analysis(_analysis(key, assessment))
    assert database.list_violations(owner_uid="reviewer-user") == []


def test_legacy_synthetic_metadata_is_removed_once_and_real_values_survive(monkeypatch, tmp_path):
    _use_database(monkeypatch, tmp_path)
    assessment = _all_present_assessment()
    assessment["violation_details"] = [
        {"person_id": "person-1", "item": "helmet", "class_name": "no_helmet", "confidence": 0.95, "bbox_xyxy": [1, 2, 10, 12]},
        {"person_id": "person-1", "item": "vest", "class_name": "no_vest", "confidence": 0.95, "bbox_xyxy": [1, 2, 10, 12]},
    ]
    database.create_analysis(_analysis("legacy-metadata", assessment))
    with database.database_connection() as connection:
        connection.execute("UPDATE violations SET location = ?, department = ? WHERE item = 'helmet'", (
            database._legacy_workplace_location("legacy-metadata"),
            database._legacy_workplace_department("legacy-metadata", "helmet"),
        ))
        connection.execute("UPDATE violations SET location = 'North Plant', department = 'Maintenance' WHERE item = 'vest'")
        connection.execute("DELETE FROM schema_migrations WHERE migration_id = '2026_11_remove_fabricated_workplace_metadata'")
    database.initialize_database()
    rows = {row["item"]: row for row in database.list_violations(owner_uid="reviewer-user")}
    # Legacy descriptive metadata remains stored for historical integrity, but
    # is not presented as a user-supplied Workplace Zone.
    assert rows["helmet"]["zone"] is None and rows["vest"]["zone"] is None
    assert "location" not in rows["vest"] and "department" not in rows["vest"]
    filtered = database.query_violations(owner_uid="reviewer-user", zone="Not provided")
    assert filtered["total"] == 2 and {item["item"] for item in filtered["items"]} == {"helmet", "vest"}
    assert database.violation_monitoring_metrics(owner_uid="reviewer-user")["available_zones"] == ["Not provided"]


def test_outcome_and_review_api_enforces_reviewer_role(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main as api

    _use_database(monkeypatch, tmp_path)
    uncertain = _all_present_assessment()
    uncertain["person_assessments"][0]["all_supported_items"][2]["status"] = "insufficient_evidence"
    database.create_analysis(_analysis("api-review", uncertain))
    multi = _all_present_assessment()
    multi["person_assessments"].append({**multi["person_assessments"][0], "person_id": "person-2"})
    multi["person_assessments"][0]["all_supported_items"][0]["status"] = "insufficient_evidence"
    database.create_analysis(_analysis("api-multi-review", multi))
    monkeypatch.setattr(api, "ownership_schema_ready", lambda: True)

    def mock_auth(request):
        if request.headers.get("Authorization") == "Bearer admin":
            return {"uid": "admin-user", "role": "admin"}
        return {"uid": "reviewer-user", "role": "user"}

    monkeypatch.setattr(api, "get_current_user", mock_auth)
    with TestClient(api.app) as client:
        user = {"Authorization": "Bearer user"}
        admin = {"Authorization": "Bearer admin"}
        assert {record["analysis_id"] for record in client.get("/api/results?outcome=needs_review", headers=user).json()["items"]} == {"api-review", "api-multi-review"}
        assert client.get("/api/results?outcome=no_violation", headers=user).json()["items"] == []
        assert client.get("/api/results/api-review/review-history", headers=user).status_code == 403
        assert client.post("/api/results/api-review/review", headers=user, json={
            "decision": "no_violation", "notes": "A regular owner cannot make a review decision."
        }).status_code == 403
        response = client.post(
            "/api/results/api-review/review",
            headers=admin,
            json={"decision": "no_violation", "notes": "Reviewer inspected the original image and verified required items.", "verified_present": [{"person_id": "person-1", "item": "gloves"}]},
        )
        assert response.status_code == 200
        assert response.json()["outcome"] == "no_violation"
        assert {record["analysis_id"] for record in client.get("/api/results?outcome=needs_review", headers=admin).json()["items"]} == {"api-multi-review"}
        assert client.get("/api/results?outcome=no_violation", headers=admin).json()["items"][0]["outcome"] == "no_violation"
        history = client.get("/api/results/api-review/review-history", headers=admin)
        assert history.status_code == 200
        assert history.json()["reviews"][0]["changed_by"] == "admin-user"
        multi_response = client.post("/api/results/api-multi-review/review", headers=admin, json={
            "decision": "confirmed_violation", "notes": "Reviewed each worker in the original frame.",
            "findings": [
                {"person_id": "person-1", "item": "helmet"},
                {"person_id": "person-1", "item": "gloves"},
                {"person_id": "person-2", "item": "boots"},
            ],
        })
        assert multi_response.status_code == 200
        assert len(multi_response.json()["review"]["findings"]) == 3
        persisted = database.list_violations(owner_uid="reviewer-user")
        assert {(entry["person_id"], entry["item"]) for entry in persisted} == {
            ("person-1", "helmet"), ("person-1", "gloves"), ("person-2", "boots")
        }
