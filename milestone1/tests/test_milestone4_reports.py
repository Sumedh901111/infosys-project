from __future__ import annotations

import asyncio
from types import SimpleNamespace

import fitz

from backend import main
from backend.services.summary_report_generator import generate_workplace_summary_pdf


def _summary():
    return {
        "data_range": {"first_date": "2026-01-01", "last_date": "2026-01-03"},
        "completed_analyses": 2,
        "failed_analyses": 1,
        "images_analyzed": 2,
        "videos_analyzed": 0,
        "total_people_detected": 3,
        "total_detections": 8,
        "ppe_detection_count": 7,
        "confirmed_violation_count": 1,
        "assessed_analyses_count": 2,
        "assessed_person_count": 3,
        "safety_rules_configured": True,
        "class_distribution": [
            {"label": "Helmet", "count": 5},
            {"label": "Gloves", "count": 3},
        ],
        "ppe_class_distribution": [
            {"label": "Helmet", "count": 5},
            {"label": "Gloves", "count": 2},
        ],
        "violation_distribution": [{"label": "gloves", "count": 1}],
        "assessment_outcome_distribution": [
            {"outcome": "confirmed_violation", "count": 1},
            {"outcome": "no_violation", "count": 1},
            {"outcome": "needs_review", "count": 0},
        ],
        "activity": [{"date": "2026-01-01", "count": 1}, {"date": "2026-01-03", "count": 1}],
    }


def test_workplace_summary_pdf_contains_only_supplied_aggregate_statistics():
    pdf = generate_workplace_summary_pdf(_summary())
    assert pdf.startswith(b"%PDF-")
    with fitz.open(stream=pdf, filetype="pdf") as document:
        text = "\n".join(page.get_text() for page in document)
    for expected in (
        "Workplace Safety Summary",
        "Historical analysis statistics",
        "PPE detection distribution",
        "Confirmed violation statistics",
        "Assessment outcomes",
        "Confirmed Violation",
        "No Violation",
        "Needs Review (excluded from both final outcomes)",
        "Analysis history",
        "Safety observations",
        "Helmet",
        "gloves",
        "2026-01",
    ):
        assert expected in text
    assert "100% compliance" not in text


def test_workplace_summary_route_scopes_aggregate_to_verified_user(monkeypatch):
    captured = {}
    summary = _summary()
    monkeypatch.setattr(main, "load_rule_config", lambda: {"required_items": ["helmet", "gloves"]})

    def aggregate(**kwargs):
        captured.update(kwargs)
        return summary

    monkeypatch.setattr(main, "analytics_summary", aggregate)
    monkeypatch.setattr(main, "generate_workplace_summary_pdf", lambda payload: b"%PDF-test")

    async def inline_threadpool(function, *args):
        return function(*args)

    monkeypatch.setattr(main, "run_in_threadpool", inline_threadpool)
    request = SimpleNamespace(state=SimpleNamespace(user={"uid": "verified-user", "role": "user"}))
    response = asyncio.run(main.workplace_summary_report_pdf(request))

    assert captured["owner_uid"] == "verified-user"
    assert captured["safety_rules_configured"] is True
    assert response.media_type == "application/pdf"
    assert response.body == b"%PDF-test"
    assert "attachment" in response.headers["content-disposition"]
