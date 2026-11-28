from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile
from io import BytesIO
import pytest

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import database
from backend.services.violation_report_service import (
    generate_violations_csv_report,
    generate_violations_pdf_report,
    generate_violations_xlsx_report,
)


def _sample_analysis(analysis_id, owner_uid, violations, zone=None):
    # These are explicit synthetic PPE findings for database/API tests. Keep
    # the class signal present so tests exercise the same confirmation contract.
    class_for_item = {"helmet": "no_helmet", "vest": "no_vest", "gloves": "no_gloves", "boots": "no_boots", "goggles": "no_goggles"}
    violations = [{**entry, "class_name": entry.get("class_name") or class_for_item.get(entry.get("item")), "confidence": entry.get("confidence", 0.95), "bbox_xyxy": entry.get("bbox_xyxy", [1, 2, 10, 12])} for entry in violations]
    return {
        "analysis_id": analysis_id,
        "original_filename": f"{analysis_id}.jpg",
        "stored_filename": f"{analysis_id}.jpg",
        "media_type": "image",
        "size_bytes": 1024,
        "status": "completed",
        "created_at": "2026-11-20T10:00:00Z",
        "detections": [],
        "safety_assessment": {
            "status": "completed",
            "person_assessments": [],
            "violation_details": violations,
        },
        "owner_uid": owner_uid,
        "zone": zone,
    }


@pytest.fixture
def test_db(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "violations_test.sqlite3")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    return tmp_path


def test_violation_monitoring_database_schema_and_reviewed_status(test_db):
    database.create_analysis(
        _sample_analysis(
            "ana-1",
            "user-1",
            [
                {
                    "person_id": "worker-1",
                    "item": "helmet",
                    "class_name": "no_helmet",
                    "confidence": 0.95,
                }
            ],
            zone="Fabrication Zone",
        )
    )

    records = database.list_violations(owner_uid="user-1")
    assert len(records) == 1
    v = records[0]
    assert v["status"] == "pending"
    assert v["item"] == "helmet"
    assert v["zone"] == "Fabrication Zone"
    assert v["severity"] == "Critical"

    # Update to 'reviewed'
    reviewed = database.update_violation_status(
        v["violation_id"],
        status="reviewed",
        changed_by="user-1",
        remarks="Supervisor notified, inspecting zone",
        corrective_action="Inspection scheduled",
        owner_uid="user-1",
    )
    assert reviewed["status"] == "reviewed"
    assert reviewed["remarks"] == "Supervisor notified, inspecting zone"
    assert reviewed["corrective_action"] == "Inspection scheduled"
    assert reviewed["resolved_at"] is None

    # Check history
    history = database.get_violation_history(v["violation_id"], owner_uid="user-1")
    assert len(history) == 2
    assert history[1]["previous_status"] == "pending"
    assert history[1]["new_status"] == "reviewed"
    assert "Supervisor notified" in history[1]["remarks"]

    # Update to 'resolved'
    resolved = database.update_violation_status(
        v["violation_id"],
        status="resolved",
        changed_by="user-1",
        remarks="Hardhat issued on site",
        corrective_action="Mandatory hardhat issued immediately on site",
        owner_uid="user-1",
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"] is not None
    assert resolved["resolved_by"] == "user-1"
    assert resolved["corrective_action"] == "Mandatory hardhat issued immediately on site"


def test_query_violations_filters_sorting_and_pagination(test_db):
    database.create_analysis(
        _sample_analysis(
            "ana-alpha",
            "owner-1",
            [
                {"person_id": "person-1", "item": "helmet", "confidence": 0.9},
                {"person_id": "person-2", "item": "vest", "confidence": 0.88},
            ],
            zone="Fabrication Zone",
        )
    )
    database.create_analysis(
        _sample_analysis(
            "ana-beta",
            "owner-1",
            [
                {"person_id": "person-3", "item": "boots", "confidence": 0.85},
            ],
            zone="Assembly Zone",
        )
    )
    with database.database_connection() as connection:
        connection.execute("UPDATE violations SET created_at = ? WHERE analysis_id = ?", ("2026-10-01T00:00:00Z", "ana-alpha"))
        connection.execute("UPDATE violations SET created_at = ? WHERE analysis_id = ?", ("2026-12-01T00:00:00Z", "ana-beta"))

    # All items
    res_all = database.query_violations(owner_uid="owner-1")
    assert res_all["total"] == 3
    assert len(res_all["items"]) == 3
    assert res_all["page"] == 1
    assert res_all["items"][0]["analysis_id"] == "ana-beta"
    assert database.query_violations(owner_uid="owner-1", sort_order="asc")["items"][0]["analysis_id"] == "ana-alpha"

    # Filter by item
    res_vest = database.query_violations(owner_uid="owner-1", item="vest")
    assert res_vest["total"] == 1
    assert res_vest["items"][0]["item"] == "vest"

    # Filter by the user supplied workplace zone
    res_zone = database.query_violations(owner_uid="owner-1", zone="Assembly Zone")
    assert res_zone["total"] == 1
    assert res_zone["items"][0]["person_id"] == "person-3"

    # Search keyword
    res_search = database.query_violations(owner_uid="owner-1", search="person-2")
    assert res_search["total"] == 1
    assert res_search["items"][0]["item"] == "vest"

    # Pagination
    res_page = database.query_violations(owner_uid="owner-1", limit=1, page=2)
    assert res_page["total"] == 3
    assert len(res_page["items"]) == 1
    assert res_page["page"] == 2
    assert res_page["pages"] == 3


def test_violation_filters_combine_search_literals_dates_and_owner_scope(test_db):
    database.create_analysis(_sample_analysis(
        "safety%_review-a", "owner-filter-a",
        [{"person_id": "Worker-42", "item": "helmet"}], zone="East Sector",
    ))
    database.create_analysis(_sample_analysis(
        "safety%_review-b", "owner-filter-b",
        [{"person_id": "Worker-42", "item": "helmet"}], zone="East Sector",
    ))
    owner_rows = database.list_violations(owner_uid="owner-filter-a")
    assert len(owner_rows) == 1
    violation = owner_rows[0]
    detected_day = violation["created_at"][:10]
    database.update_violation_status(
        violation["violation_id"], "resolved", "owner-filter-a", "Crane %_100 verified",
        owner_uid="owner-filter-a",
    )

    combined = database.query_violations(
        owner_uid="owner-filter-a", status="resolved", item="helmet", zone="East Sector",
        severity="Critical", start_date=detected_day, end_date=detected_day,
        search="MISSING HELMET", sort_by="created_at", sort_order="desc", page=1, limit=10,
    )
    assert combined["total"] == 1
    assert combined["items"][0]["violation_id"] == violation["violation_id"]

    assert database.query_violations(owner_uid="owner-filter-a", search="safety%_review")["total"] == 1
    assert database.query_violations(owner_uid="owner-filter-a", search="Crane %_100")["total"] == 1
    assert database.query_violations(owner_uid="owner-filter-a", search="crane")["total"] == 1
    assert database.query_violations(owner_uid="owner-filter-a", search="' OR 1=1 --")["total"] == 0
    assert database.violation_monitoring_metrics(
        owner_uid="owner-filter-a", status="resolved", item="helmet", zone="East Sector",
        severity="Critical", start_date=detected_day, end_date=detected_day, search="missing helmet",
    )["total_violations"] == 1
    assert database.query_violations(owner_uid="owner-filter-a", search="%_missing")["total"] == 0

    with pytest.raises(ValueError, match="valid YYYY-MM-DD"):
        database.query_violations(owner_uid="owner-filter-a", start_date="2026-02-30")
    with pytest.raises(ValueError, match="on or before"):
        database.violation_monitoring_metrics(owner_uid="owner-filter-a", start_date="2026-11-21", end_date="2026-11-20")


def test_workplace_zone_normalization_and_upload_isolation(test_db):
    from backend.services.workplace_zone import normalize_workplace_zone

    assert normalize_workplace_zone("  Fabrication   Zone  ") == "Fabrication Zone"
    assert normalize_workplace_zone("  ") is None
    with pytest.raises(ValueError):
        normalize_workplace_zone("x" * 121)

    database.create_analysis(_sample_analysis("zone-one", "owner-zones", [
        {"person_id": "worker-1", "item": "helmet"},
        {"person_id": "worker-2", "item": "gloves"},
    ], zone="Fabrication Zone"))
    database.create_analysis(_sample_analysis("zone-two", "owner-zones", [
        {"person_id": "worker-1", "item": "vest"},
    ], zone=None))

    rows = database.list_violations(owner_uid="owner-zones")
    assert {row["zone"] for row in rows} == {"Fabrication Zone", None}
    assert len([row for row in rows if row["zone"] == "Fabrication Zone"]) == 2
    assert len(database.query_violations(owner_uid="owner-zones", zone="Not provided")["items"]) == 1


def test_violation_monitoring_metrics_computations(test_db):
    database.create_analysis(
        _sample_analysis(
            "m-1",
            "user-metrics",
            [
                {"person_id": "p-1", "item": "helmet", "confidence": 0.9},
                {"person_id": "p-2", "item": "vest", "confidence": 0.9},
                {"person_id": "p-3", "item": "gloves", "confidence": 0.9},
            ],
            zone="Zone A - Framing",
        )
    )

    all_v = database.list_violations(owner_uid="user-metrics")
    assert len(all_v) == 3

    # Mark one reviewed and one resolved
    database.update_violation_status(all_v[0]["violation_id"], "reviewed", "user-metrics", "In review", owner_uid="user-metrics")
    database.update_violation_status(all_v[1]["violation_id"], "resolved", "user-metrics", "Resolved", corrective_action="Vest provided", owner_uid="user-metrics")

    metrics = database.violation_monitoring_metrics(owner_uid="user-metrics")
    assert metrics["total_violations"] == 3
    assert metrics["pending_violations"] == 1
    assert metrics["reviewed_violations"] == 1
    assert metrics["resolved_violations"] == 1
    assert metrics["resolution_rate"] == 33.3
    assert metrics["corrective_action_stats"]["recorded_count"] == 1
    assert {row["item"] for row in metrics["by_category"]} == {
        "helmet", "vest", "gloves", "boots", "goggles"
    }
    assert {row["item"]: row["count"] for row in metrics["by_category"]} == {
        "helmet": 1, "vest": 1, "gloves": 1, "boots": 0, "goggles": 0
    }
    assert len(metrics["by_zone"]) == 1
    assert metrics["by_zone"][0] == {"zone": "Zone A - Framing", "count": 3}

    resolved_metrics = database.violation_monitoring_metrics(
        owner_uid="user-metrics", status="resolved"
    )
    assert resolved_metrics["total_violations"] == 1
    assert resolved_metrics["resolved_violations"] == 1
    assert resolved_metrics["pending_violations"] == 0
    assert sum(category["count"] for category in resolved_metrics["by_category"]) == 1

    searched_metrics = database.violation_monitoring_metrics(
        owner_uid="user-metrics", search="p-2"
    )
    assert searched_metrics["total_violations"] == 1
    assert searched_metrics["by_category"][0]["item"] == "vest"


def test_violation_report_service_pdf_xlsx_csv(test_db):
    records = [
        {
            "violation_id": "v-100",
            "analysis_id": "a-100",
            "created_at": "2026-11-20T12:00:00Z",
            "item": "helmet",
            "person_id": "worker-42",
            "zone": "Fabrication Zone",
            "severity": "Critical",
            "status": "resolved",
            "corrective_action": "Hardhat issued",
            "remarks": "Site safety compliance met",
            "resolved_at": "2026-11-20T12:30:00Z",
            "resolved_by": "supervisor-1",
            "original_filename": "site_photo.jpg",
        }
    ]
    metrics = {
        "total_violations": 1,
        "pending_violations": 0,
        "reviewed_violations": 0,
        "resolved_violations": 1,
        "resolution_rate": 100.0,
        "by_category": [{"category": "Missing Helmet", "count": 1}],
        "by_zone": [{"zone": "Fabrication Zone", "count": 1}],
    }

    # PDF
    pdf_bytes = generate_violations_pdf_report(records, metrics, {"status": "all"})
    assert isinstance(pdf_bytes, bytes)
    assert pdf_bytes.startswith(b"%PDF")

    # XLSX
    xlsx_bytes = generate_violations_xlsx_report(records, metrics, {"status": "all"})
    assert isinstance(xlsx_bytes, bytes)
    assert len(xlsx_bytes) > 500

    # CSV
    csv_str = generate_violations_csv_report(records)
    assert "Violation ID" in csv_str
    assert "v-100" in csv_str
    assert "Missing Helmet" in csv_str
    assert "Workplace Zone" in csv_str
    assert "Fabrication Zone" in csv_str
    with ZipFile(BytesIO(xlsx_bytes)) as workbook:
        assert any(b"Fabrication Zone" in workbook.read(name) for name in workbook.namelist() if name.endswith(".xml"))


def test_violation_api_routes(test_db, monkeypatch):
    from backend import main as api

    monkeypatch.setattr(api, "ownership_schema_ready", lambda: True)
    monkeypatch.setattr(api, "ensure_vector_store_ready", lambda: None)

    def mock_auth(request):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token == "token-valid":
            return {"uid": "user-test", "role": "user"}
        raise HTTPException(status_code=401, detail="Unauthorized")

    monkeypatch.setattr(api, "get_current_user", mock_auth)

    database.create_analysis(
        _sample_analysis(
            "api-media",
            "user-test",
            [
                {"person_id": "p-api-1", "item": "helmet", "confidence": 0.94},
            ],
            zone="Welding Zone",
        )
    )

    with TestClient(api.app) as client:
        # Unauthenticated
        resp_unauth = client.get("/api/violations")
        assert resp_unauth.status_code == 401

        # Authenticated list
        headers = {"Authorization": "Bearer token-valid"}
        resp = client.get("/api/violations", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        v_id = data["items"][0]["violation_id"]
        detected_day = data["items"][0]["created_at"][:10]
        assert data["items"][0]["zone"] == "Welding Zone"
        filtered_zone = client.get("/api/violations?zone=Welding%20Zone", headers=headers)
        assert filtered_zone.status_code == 200 and filtered_zone.json()["total"] == 1
        combined_filters = client.get(
            f"/api/violations?status=pending&item=helmet&zone=Welding%20Zone&severity=Critical&start_date={detected_day}&end_date={detected_day}&search=MISSING%20HELMET",
            headers=headers,
        )
        assert combined_filters.status_code == 200 and combined_filters.json()["total"] == 1
        assert combined_filters.json()["items"][0]["violation_id"] == v_id
        assert client.get("/api/violations?start_date=2026-02-30", headers=headers).status_code == 400
        assert client.get("/api/violations?start_date=2026-11-21&end_date=2026-11-20", headers=headers).status_code == 400
        assert client.get("/api/violations/metrics?start_date=2026-11-21&end_date=2026-11-20", headers=headers).status_code == 400
        reports = client.get("/api/results?limit=10", headers=headers)
        assert reports.status_code == 200
        assert reports.json()["items"][0]["zone"] == "Welding Zone"
        invalid_zone = client.get("/api/violations?zone=" + ("x" * 121), headers=headers)
        assert invalid_zone.status_code == 400

        # Detail endpoint
        resp_detail = client.get(f"/api/violations/{v_id}", headers=headers)
        assert resp_detail.status_code == 200
        assert resp_detail.json()["violation_id"] == v_id

        # Metrics endpoint
        resp_metrics = client.get("/api/violations/metrics", headers=headers)
        assert resp_metrics.status_code == 200
        assert resp_metrics.json()["total_violations"] == 1

        filtered_metrics = client.get(
            "/api/violations/metrics?status=pending&search=p-api-1",
            headers=headers,
        )
        assert filtered_metrics.status_code == 200
        assert filtered_metrics.json()["total_violations"] == 1
        assert filtered_metrics.json()["pending_violations"] == 1

        # Patch status
        resp_patch = client.patch(
            f"/api/violations/{v_id}/status",
            headers=headers,
            json={
                "status": "reviewed",
                "remarks": "Reviewed by site inspector",
                "corrective_action": "Inspector assigned",
            },
        )
        assert resp_patch.status_code == 200
        assert resp_patch.json()["status"] == "reviewed"

        # History endpoint
        resp_hist = client.get(f"/api/violations/{v_id}/history", headers=headers)
        assert resp_hist.status_code == 200
        assert len(resp_hist.json()["items"]) == 2

        # Export PDF
        resp_pdf = client.get("/api/violations/export/pdf", headers=headers)
        assert resp_pdf.status_code == 200
        assert resp_pdf.headers["content-type"] == "application/pdf"
        assert resp_pdf.content.startswith(b"%PDF")

        # Export Excel
        resp_excel = client.get("/api/violations/export/excel", headers=headers)
        assert resp_excel.status_code == 200
        assert "spreadsheetml" in resp_excel.headers["content-type"]

        # Export CSV
        resp_csv = client.get("/api/violations/export/csv", headers=headers)
        assert resp_csv.status_code == 200
        assert "text/csv" in resp_csv.headers["content-type"]

        # Page route
        resp_page = client.get("/violations")
        assert resp_page.status_code == 200
        assert "Violation Monitoring" in resp_page.text


def test_violations_html_and_app_navigation():
    frontend = Path(__file__).resolve().parents[1] / "frontend"
    violations_html = (frontend / "violations.html").read_text(encoding="utf-8")
    app_js = (frontend / "app.js").read_text(encoding="utf-8")

    assert 'data-page="violations"' in violations_html
    assert 'id="metricTotalViolations"' in violations_html
    assert 'id="metricPendingViolations"' in violations_html
    assert 'id="metricReviewedViolations"' in violations_html
    assert 'id="metricResolvedViolations"' in violations_html
    assert 'id="metricResolutionRate"' in violations_html
    assert 'id="categoryChart"' in violations_html
    assert 'id="zoneChart"' in violations_html
    assert 'id="violationFilterZone"' in violations_html
    assert 'id="violationFilterSeverity"' in violations_html
    assert 'id="violationFilterFrom"' in violations_html and 'id="violationFilterTo"' in violations_html
    assert "Search Worker ID, filename, zone, PPE type, or notes" in violations_html
    assert 'id="applyViolationsFilterBtn"' in violations_html and 'id="resetViolationsFilterBtn"' in violations_html
    assert 'id="violationsPageInfo"' in violations_html
    assert "by_zone" in app_js
    assert 'params.set("zone", zoneFilter.value)' in app_js
    assert 'params.set("search", searchInput.value.trim())' in app_js
    assert 'params.set("start_date", fromFilter.value)' in app_js
    assert 'params.set("end_date", toFilter.value)' in app_js
    assert 'query.set("page", String(currentPage))' in app_js
    assert "From date must be on or before To date." in app_js
    assert 'requestJson(`/api/violations/metrics${filterParams.size ? `?${filterParams.toString()}` : ""}`)' in app_js
    assert "Location" not in violations_html
    assert "Department" not in violations_html
    assert 'id="trendChart"' in violations_html
    assert 'id="statusChart"' in violations_html
    assert 'id="violationReviewModal"' in violations_html
    assert 'id="violationExportModal"' in violations_html
    assert 'id="violationMediaModal"' in violations_html
    for status in ("all", "pending", "reviewed", "resolved"):
        assert f'data-violation-status="{status}"' in violations_html
    assert 'id="violationsTablePanel"' in violations_html

    # Check app.js navigation
    assert 'key: "violations"' in app_js
    assert 'label: "Violation Monitoring"' in app_js
    assert 'href: "/violations"' in app_js
    assert 'initViolationMonitoringPage' in app_js
    assert 'if (pageName === "violations") initViolationMonitoringPage();' in app_js
    assert "function applyKpiStatus(status)" in app_js
    assert 'tablePanel?.scrollIntoView({ behavior: "smooth"' in app_js
    assert 'makeElement("span", "thumb-video-label", "▶ Video")' in app_js
    reports_html = (frontend / "reports.html").read_text(encoding="utf-8")
    assert '<option value="vest">Missing Safety Vest</option>' in reports_html
