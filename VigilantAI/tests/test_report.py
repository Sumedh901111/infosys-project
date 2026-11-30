import re
from uuid import uuid4
from fastapi.testclient import TestClient

from backend.database import create_analysis, get_analysis
from backend import database
from backend.main import app
import pytest
from backend import auth

client = TestClient(app, headers={"Authorization": "Bearer test-admin-token"})


@pytest.fixture(autouse=True)
def setup_auth(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "reports.sqlite3")
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    for analysis_id, status in (
        ("4ea8918d20d5466fa40d9f93360f374a", "completed"),
        ("ce9d6f5aa5314efbae2bea0afe19a9b5", "failed"),
    ):
        create_analysis({
            "analysis_id": analysis_id,
            "original_filename": "report-test.jpg",
            "stored_filename": "report-test.jpg",
            "media_type": "image",
            "size_bytes": 1,
            "status": status,
            "detections": [],
            "owner_uid": "admin-uid",
        })
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(auth, "verify_id_token", lambda token: {"uid": "admin-uid", "email": "admin@example.com", "role": "admin"})


def test_completed_analysis_report():
    completed_id = "4ea8918d20d5466fa40d9f93360f374a"
    record = get_analysis(completed_id)
    assert record is not None, "Completed test record should exist in the database."

    response = client.get(f"/api/analyses/{completed_id}/report.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    expected_filename = f'attachment; filename="VigilantAI_Report_{completed_id}.pdf"'
    assert response.headers["content-disposition"] == expected_filename
    assert response.content.startswith(b"%PDF-")
    assert b"%%EOF" in response.content

    # Also test the alternative endpoint convention /api/results/{analysis_id}/report.pdf
    res_alt = client.get(f"/api/results/{completed_id}/report.pdf")
    assert res_alt.status_code == 200
    assert res_alt.headers["content-disposition"] == expected_filename
    assert res_alt.content.startswith(b"%PDF-")


def test_failed_analysis_report():
    failed_id = "ce9d6f5aa5314efbae2bea0afe19a9b5"
    record = get_analysis(failed_id)
    assert record is not None, "Failed test record should exist in the database."

    response = client.get(f"/api/analyses/{failed_id}/report.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")
    assert b"%%EOF" in response.content


def test_missing_analysis_returns_404():
    response = client.get("/api/analyses/non-existent-analysis-id-12345/report.pdf")
    assert response.status_code == 404
    assert response.json()["detail"] == "Analysis record not found."


def test_report_with_safety_assessment():
    # Create an in-memory analysis record with safety assessment
    test_id = f"test-assessment-pdf-{uuid4().hex}"
    create_analysis({
        "analysis_id": test_id,
        "original_filename": "safety_test.jpg",
        "stored_filename": "safety_test_stored.jpg",
        "media_type": "image",
        "size_bytes": 10240,
        "status": "completed",
        "detections": [
            {"class_id": 0, "class_name": "helmet", "confidence": 0.95, "bbox_xyxy": [10.0, 10.0, 50.0, 50.0]},
            {"class_id": 2, "class_name": "vest", "confidence": 0.88, "bbox_xyxy": [20.0, 40.0, 80.0, 120.0]},
            {"class_id": 6, "class_name": "person", "confidence": 0.92, "bbox_xyxy": [5.0, 5.0, 90.0, 150.0]},
        ],
        "annotated_filename": None,
        "safety_assessment": {
            "status": "completed",
            "rules_configured": True,
            "required_items": ["helmet", "vest"],
            "weights": {"helmet": 1.0, "vest": 1.0},
            "ppe_confidence_threshold": 0.7,
            "person_confidence_threshold": 0.4,
            "score_formula": "100 * sum(weight for present required items) / sum(weight for all required items)",
            "person_assessments": [
                {
                    "person_id": "person-1",
                    "person_bbox_xyxy": [5.0, 5.0, 90.0, 150.0],
                    "person_confidence": 0.92,
                    "status": "scored",
                    "safety_score": 100.0,
                    "risk_level": "low",
                    "assessed_items": [
                        {
                            "item": "helmet",
                            "status": "present",
                            "weight": 1.0,
                            "reason": "A PPE item detection met the configured confidence threshold.",
                            "positive_evidence": [{"class_name": "helmet", "confidence": 0.95, "bbox_xyxy": [10.0, 10.0, 50.0, 50.0]}],
                            "negative_evidence": [],
                        },
                        {
                            "item": "vest",
                            "status": "present",
                            "weight": 1.0,
                            "reason": "A PPE item detection met the configured confidence threshold.",
                            "positive_evidence": [{"class_name": "vest", "confidence": 0.88, "bbox_xyxy": [20.0, 40.0, 80.0, 120.0]}],
                            "negative_evidence": [],
                        },
                    ],
                }
            ],
            "violation_details": [],
            "unassigned_detection_count": 0,
            "message": "Rule evaluation completed.",
        },
    })

    response = client.get(f"/api/analyses/{test_id}/report.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")
    with __import__("fitz").open(stream=response.content, filetype="pdf") as document:
        report_text = "\n".join(page.get_text() for page in document)
    assert "NO VIOLATION" in report_text
    assert "ALL REQUIRED PPE VERIFIED PRESENT" in report_text


def test_report_download_contains_saved_original_annotated_media_and_decision(monkeypatch, tmp_path):
    from PIL import Image as PILImage
    from backend import main
    from backend.services import report_generator

    analysis_id = f"images-in-report-{uuid4().hex}"
    uploads = tmp_path / "uploads"
    annotated = tmp_path / "annotated"
    uploads.mkdir()
    annotated.mkdir()
    original_name = f"{analysis_id}.jpg"
    annotated_name = f"{analysis_id}-annotated.jpg"
    PILImage.new("RGB", (80, 50), "#2255aa").save(uploads / original_name)
    PILImage.new("RGB", (80, 50), "#22aa88").save(annotated / annotated_name)
    monkeypatch.setattr(main, "MEDIA_UPLOAD_DIR", uploads)
    monkeypatch.setattr(main, "ANNOTATED_DIR", annotated)
    monkeypatch.setattr(report_generator, "MEDIA_UPLOAD_DIR", uploads)
    monkeypatch.setattr(report_generator, "ANNOTATED_DIR", annotated)
    create_analysis({
        "analysis_id": analysis_id,
        "original_filename": "site-check.jpg",
        "stored_filename": original_name,
        "annotated_filename": annotated_name,
        "media_type": "image",
        "size_bytes": 500,
        "status": "completed",
        "owner_uid": "admin-uid",
        "safety_assessment": {
            "rules_configured": True,
            "configured_required_items": ["helmet"],
            "person_assessments": [{"person_id": "person-1", "configured_items": ["helmet"], "assessed_items": [{"item": "helmet", "status": "missing"}]}],
            "violation_details": [{"person_id": "person-1", "item": "helmet", "description": "Missing Helmet", "class_name": "no_helmet", "confidence": 0.95, "bbox_xyxy": [1, 2, 10, 12]}],
        },
    })

    assert client.get(f"/api/results/{analysis_id}/original").status_code == 200
    annotated_response = client.get(f"/api/results/{analysis_id}/annotated?download=true")
    assert annotated_response.status_code == 200
    assert annotated_response.headers["content-type"] == "image/jpeg"

    response = client.get(f"/api/analyses/{analysis_id}/report.pdf")
    assert response.status_code == 200
    with __import__("fitz").open(stream=response.content, filetype="pdf") as document:
        report_text = "\n".join(page.get_text() for page in document)
        embedded_images = sum(len(page.get_images(full=True)) for page in document)
    assert "CONFIRMED VIOLATION" in report_text
    assert "Missing Helmet" in report_text
    assert "Final decision time" in report_text
    assert embedded_images >= 2


def test_existing_endpoints_unbroken():
    # Health endpoint
    res_health = client.get("/api/health")
    assert res_health.status_code == 200
    assert res_health.json()["status"] == "ok"

    # Results list
    res_results = client.get("/api/results")
    assert res_results.status_code == 200
    assert "items" in res_results.json()

    # Analytics summary
    res_analytics = client.get("/api/analytics")
    assert res_analytics.status_code == 200
    assert "completed_analyses" in res_analytics.json()

    # Detail endpoint
    completed_id = "4ea8918d20d5466fa40d9f93360f374a"
    res_detail = client.get(f"/api/results/{completed_id}")
    assert res_detail.status_code == 200
    assert res_detail.json()["analysis_id"] == completed_id


def test_analytics_page_sections_removed():
    response = client.get("/analytics")
    assert response.status_code == 200
    html = response.text
    dashboard_response = client.get("/dashboard")
    assert dashboard_response.status_code == 200
    assert "<h1>Dashboard</h1>" in dashboard_response.text
    assert 'data-page="dashboard"' in dashboard_response.text

    # Unwanted sections that must be completely removed
    assert "Person-Level Scores" not in html
    assert "Score Trend" not in html
    assert "Risk Bands" not in html
    assert "Rule Evidence" not in html
    assert "Pending Work" not in html
    assert "Average person score" not in html
    assert "Explicit missing-PPE flags" not in html
    assert "metricAveragePersonScore" not in html
    assert "metricViolations" not in html
    assert "personScoreChart" not in html
    assert "scoreTrendChart" not in html
    assert "riskChart" not in html
    assert "violationChart" not in html
    assert "scheduled-jobs" not in html
    assert "queuedAnalyses" not in html

    # Useful analytics that must remain preserved
    assert "PPE CLASSES" in html
    assert "classChart" in html
    assert "ACTIVITY" in html
    assert "activityChart" in html
    assert "MEDIA DISTRIBUTION" in html
    assert "mediaChart" in html
    assert "ASSESSMENT STATUS" in html
    assert "statusChart" in html
    assert "MODEL CONFIDENCE" in html
    assert "confidenceChart" in html
    assert "metricAnalyses" in html
    assert "metricConfirmedViolations" in html
    assert "metricResolvedViolations" in html
    assert "metricCompliance" in html


if __name__ == "__main__":
    test_completed_analysis_report()
    test_failed_analysis_report()
    test_missing_analysis_returns_404()
    test_report_with_safety_assessment()
    test_existing_endpoints_unbroken()
    test_analytics_page_sections_removed()
    print("All tests passed successfully!")
