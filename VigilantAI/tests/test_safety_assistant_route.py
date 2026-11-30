from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import auth
from backend.documind import vector_store


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(vector_store, "is_ready", lambda: True)
    module = importlib.import_module("backend.main")
    monkeypatch.setattr(module, "ownership_schema_ready", lambda: True)
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(auth, "verify_id_token", lambda token: {"uid": "route-user", "role": "user"})
    return module


def test_unified_route_requires_firebase_auth(api):
    with TestClient(api.app) as client:
        response = client.post("/api/safety-assistant", data={"question": "What PPE is required?"})
    assert response.status_code == 401


def test_document_question_routes_through_graph_with_owner_and_filters(api, monkeypatch):
    captured = {}

    class Graph:
        def invoke(self, state):
            captured.update(state)
            return {
                "query_intent": "document_question", "workflow": "documents_only",
                "answer": "Wear a helmet [S1].", "generation_status": "completed",
                "sources": [{"citation": "S1", "filename": "Safety.pdf"}],
                "retrieved_sources": [{"citation": "S1", "filename": "Safety.pdf", "text": "Wear a helmet."}],
                "zone_relevance": {"classification": "zone_not_specified"},
                "execution": ["query_analysis", "document_retrieval", "evidence_fusion", "answer_generation", "answer_validation", "final_response"],
                "validation": {"status": "completed", "grounding_status": "grounded"},
            }

    monkeypatch.setattr(api, "build_safety_workflow", lambda: Graph())
    with TestClient(api.app) as client:
        response = client.post(
            "/api/safety-assistant",
            headers={"Authorization": "Bearer valid"},
            data={"question": "What PPE is required?", "repository_id": "repo-1", "category": "SOPs", "top_k": 3},
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert captured["query"] == "What PPE is required?"
    assert captured["owner_uid"] == "route-user"
    assert captured["repository_id"] == "repo-1"
    assert captured["category"] == "SOPs"
    assert result["query_intent"] == "document_question"
    assert result["retrieved_sources"][0]["text"] == "Wear a helmet."
    assert result["workflow_steps"][-1] == "final_response"


def test_generation_failure_still_returns_visuals_and_sources(api, monkeypatch):
    source = {"citation": "S1", "filename": "Safety.pdf", "text": "Wear a helmet."}

    class Graph:
        def invoke(self, _state):
            return {
                "query_intent": "image_and_policy", "workflow": "image_and_documents",
                "answer": "", "generation_status": "failed",
                "generation_error": "The AI answer service is temporarily rate-limited.",
                "detections": [{"class_name": "helmet", "confidence": .9}],
                "visual_evidence": {"detections": [{"class_name": "helmet"}]},
                "safety_assessment": {"status": "completed", "person_assessments": []},
                "sources": [], "retrieved_sources": [source],
                "execution": ["query_analysis", "visual_detection", "document_retrieval", "evidence_fusion", "answer_generation", "answer_validation", "final_response"],
                "validation": {"status": "generation_failed", "grounding_status": "answer_unavailable"},
            }

    monkeypatch.setattr(api, "build_safety_workflow", lambda: Graph())
    with TestClient(api.app) as client:
        response = client.post(
            "/api/safety-assistant",
            headers={"Authorization": "Bearer valid"},
            data={"question": "What policy applies?"},
        )
    assert response.status_code == 200
    result = response.json()
    assert result["generation_status"] == "failed"
    assert result["generation_error"]
    assert result["detections"][0]["class_name"] == "helmet"
    assert result["retrieved_sources"] == [source]


def test_image_question_persists_analysis_for_protected_annotation(api, monkeypatch, tmp_path):
    image_path = tmp_path / "image.jpg"
    image_path.write_bytes(b"validated-image")
    saved = {
        "path": image_path, "filename": "stored-image.jpg", "original_filename": "site.jpg",
        "media_type": "image", "size_bytes": len(b"validated-image"),
    }
    async def fake_save(_upload):
        return saved

    registered = []
    records = []
    monkeypatch.setattr(api, "save_validated_upload", fake_save)
    monkeypatch.setattr(api, "register_media_upload", lambda name, uid, zone=None: registered.append((name, uid, zone)))

    def create_record(record):
        records.append(record)
        return {**record, "analysis_id": record["analysis_id"]}

    monkeypatch.setattr(api, "create_analysis", create_record)

    class Graph:
        def invoke(self, state):
            assert state["image_path"] == str(image_path)
            assert state["zone"] == "Welding Zone"
            assert "query_intent" not in state  # intent is assigned by the graph node
            return {
                "query_intent": "image_analysis", "workflow": "visual_only",
                "answer": "### 1. Direct Answer\nOne person is visible.",
                "generation_status": "completed", "detections": [{"class_name": "person", "confidence": .9}],
                "safety_assessment": {"status": "insufficient_data", "person_assessments": []},
                "annotated_filename": "annotated.jpg", "sources": [], "retrieved_sources": [],
                "execution": ["query_analysis", "visual_detection", "answer_generation", "answer_validation", "final_response"],
                "validation": {"status": "completed", "grounding_status": "visual_only"},
            }

    monkeypatch.setattr(api, "build_safety_workflow", lambda: Graph())
    with TestClient(api.app) as client:
        response = client.post(
            "/api/safety-assistant",
            headers={"Authorization": "Bearer valid"},
            data={"question": "How many people are visible?", "zone": "  Welding   Zone "},
            files={"image": ("site.jpg", b"image-bytes", "image/jpeg")},
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert registered == [("stored-image.jpg", "route-user", "Welding Zone")]
    assert records[0]["zone"] == "Welding Zone"
    assert records[0]["owner_uid"] == "route-user"
    assert result["annotated_image_url"] == f"/api/results/{records[0]['analysis_id']}/annotated"
    assert result["detections"][0]["class_name"] == "person"
    assert image_path.exists()
