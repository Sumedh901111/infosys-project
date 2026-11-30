from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import auth
from backend.documind import vector_store
from backend.services.detector import (
    MODEL_PPE_CATEGORIES,
    UNSUPPORTED_PPE_CATEGORIES,
    RETRAINING_REQUIREMENTS,
    get_detection_capabilities,
    detector_status,
    _load_model,
)
from backend.services.safety_rules import evaluate_safety
from backend.services.visual_summary import build_visual_summary
from backend.rag.workflow import build_safety_workflow


def test_model_detection_capabilities():
    # Trigger model loading explicitly; status and health reads remain lightweight.
    _load_model()
    caps = get_detection_capabilities()
    assert "supported_classes" in caps
    assert "unsupported_classes" in caps
    assert "retraining_requirements" in caps

    # Verify model supported positive and negative classes
    supported = caps["supported_classes"]
    assert "helmet" in supported
    assert "vest" in supported
    assert "gloves" in supported
    assert "boots" in supported
    assert "goggles" in supported
    assert "no_helmet" in supported
    assert "no_gloves" in supported
    assert "no_boots" in supported
    assert "no_goggle" in supported

    # Verify unsupported categories are explicitly recognized
    unsupported = caps["unsupported_classes"]
    assert "hearing_protection" in unsupported
    assert "respirator_mask" in unsupported
    assert "face_shield" in unsupported
    assert "safety_harness" in unsupported
    assert "no_vest" in unsupported

    # Verify detector status includes capabilities
    status = detector_status()
    assert "classes" in status
    assert status["available"] is True


def test_six_raw_detections_split_into_qualifying_and_low_confidence():
    """Requirement 3: 6 raw detections -> 4 qualifying (>= 0.40), 2 low-confidence (< 0.40), 0 duplicates, 4 unique."""
    raw_detections = [
        {"class_name": "Person", "confidence": 0.725, "bbox_xyxy": [100.0, 100.0, 200.0, 400.0]},
        {"class_name": "Person", "confidence": 0.688, "bbox_xyxy": [250.0, 100.0, 350.0, 400.0]},
        {"class_name": "Person", "confidence": 0.673, "bbox_xyxy": [400.0, 100.0, 500.0, 400.0]},
        {"class_name": "Person", "confidence": 0.647, "bbox_xyxy": [550.0, 100.0, 650.0, 400.0]},
        {"class_name": "Person", "confidence": 0.374, "bbox_xyxy": [700.0, 100.0, 800.0, 400.0]},
        {"class_name": "Person", "confidence": 0.282, "bbox_xyxy": [850.0, 100.0, 950.0, 400.0]},
        {"class_name": "helmet", "confidence": 0.85, "bbox_xyxy": [120.0, 100.0, 180.0, 160.0]},
        {"class_name": "vest", "confidence": 0.88, "bbox_xyxy": [110.0, 160.0, 190.0, 300.0]},
    ]

    result = evaluate_safety(raw_detections, {"person_confidence_threshold": 0.40, "ppe_confidence_threshold": 0.70})
    counts = result["person_counts"]

    assert counts["raw_detections"] == 6
    assert counts["qualifying_detections"] == 4
    assert counts["low_confidence_detections"] == 2
    assert counts["duplicate_detections"] == 0
    assert counts["unique_people"] == 4
    assert result["unique_person_count"] == 4
    assert len(result["person_assessments"]) == 4
    assert counts["underestimate_explanation"] is not None
    assert "4 unique people" in counts["underestimate_explanation"]
    assert "2 low-confidence" in counts["underestimate_explanation"]


def test_duplicate_person_box_suppression():
    """Overlapping boxes (IoU > 0.50) must be suppressed without phantom duplicates."""
    raw_detections = [
        {"class_name": "Person", "confidence": 0.90, "bbox_xyxy": [100.0, 100.0, 200.0, 400.0]},
        # Nearly identical box with lower confidence
        {"class_name": "Person", "confidence": 0.75, "bbox_xyxy": [105.0, 102.0, 202.0, 398.0]},
    ]
    result = evaluate_safety(raw_detections, {"person_confidence_threshold": 0.40})
    counts = result["person_counts"]
    assert counts["raw_detections"] == 2
    assert counts["qualifying_detections"] == 2
    assert counts["duplicate_detections"] == 1
    assert counts["unique_people"] == 1
    assert result["unique_person_count"] == 1


def test_explicit_ppe_association_states():
    """Requirement 4: Explicit states present, detected_below_threshold, ambiguous_association, not_detected, explicitly_missing."""
    detections = [
        {"class_name": "Person", "confidence": 0.90, "bbox_xyxy": [100.0, 100.0, 200.0, 400.0]},
        {"class_name": "Person", "confidence": 0.85, "bbox_xyxy": [300.0, 100.0, 400.0, 400.0]},
        # Person 1 has a qualifying helmet (>= 0.70)
        {"class_name": "helmet", "confidence": 0.85, "bbox_xyxy": [120.0, 100.0, 180.0, 160.0]},
        # A positive detection below the confirmation threshold is inconclusive.
        {"class_name": "vest", "confidence": 0.55, "bbox_xyxy": [310.0, 160.0, 390.0, 300.0]},
        # Explicit missing boots signal on Person 2
        {"class_name": "no_boots", "confidence": 0.75, "bbox_xyxy": [320.0, 350.0, 380.0, 395.0]},
    ]
    result = evaluate_safety(detections, {"person_confidence_threshold": 0.40, "ppe_confidence_threshold": 0.70})

    p1 = result["person_assessments"][0]
    p1_items = {it["item"]: it["status"] for it in p1["assessed_items"]}
    assert p1_items["helmet"] == "present"
    assert p1_items["vest"] in ("not_detected", "insufficient_evidence")

    p2 = result["person_assessments"][1]
    p2_all_items = {it["item"]: it["status"] for it in p2["all_supported_items"]}
    assert p2_all_items["vest"] == "detected_below_threshold"
    assert p2_all_items["boots"] in ("explicitly_missing", "missing")

    # Person 2 has explicit negative detection recorded in violation_details
    assert len(result["violation_details"]) >= 1
    viol = result["violation_details"][0]
    assert viol["person_id"] == p2["person_id"]
    assert viol["item"] == "boots"


def test_ambiguous_ppe_association_between_overlapping_people():
    """When a PPE item is equally contained or overlapped by multiple people, mark ambiguous_association."""
    detections = [
        {"class_name": "Person", "confidence": 0.88, "bbox_xyxy": [100.0, 100.0, 250.0, 400.0]},
        {"class_name": "Person", "confidence": 0.85, "bbox_xyxy": [150.0, 100.0, 300.0, 400.0]},
        # Helmet precisely in the middle overlap
        {"class_name": "helmet", "confidence": 0.82, "bbox_xyxy": [170.0, 105.0, 230.0, 155.0]},
    ]
    result = evaluate_safety(detections, {"person_confidence_threshold": 0.40, "ppe_confidence_threshold": 0.70})
    for p in result["person_assessments"]:
        p_items = {it["item"]: it["status"] for it in p["assessed_items"]}
        # Both share the ambiguous helmet, so neither claims it as cleanly present
        assert p_items["helmet"] in ("ambiguous_association", "insufficient_evidence", "not_detected")


def test_ppe_box_center_inside_multiple_people_is_never_tie_broken():
    detections = [
        {"class_name": "Person", "confidence": 0.88, "bbox_xyxy": [0, 0, 200, 400]},
        {"class_name": "Person", "confidence": 0.85, "bbox_xyxy": [0, 0, 100, 200]},
        {"class_name": "helmet", "confidence": 0.90, "bbox_xyxy": [10, 20, 90, 80]},
    ]
    result = evaluate_safety(detections, {"person_confidence_threshold": 0.40, "ppe_confidence_threshold": 0.70})
    assert result["unassigned_detection_count"] == 1
    assert all(
        item["status"] != "present"
        for person in result["person_assessments"]
        for item in person["assessed_items"]
        if item["item"] == "helmet"
    )


def test_capabilities_are_not_claimed_when_checkpoint_cannot_load(monkeypatch):
    from backend.services import detector

    monkeypatch.setattr(detector, "detector_status", lambda: {"available": False, "configured": True})
    caps = detector.get_detection_capabilities()
    assert caps["supported_classes"] == []
    assert caps["supported_classes_verified"] is False


def test_visual_detection_answer_does_not_claim_all_items_absent_when_detected():
    summary = build_visual_summary(
        "Are gloves, boots and safety goggles detected?",
        [
            {"class_name": "gloves"},
            {"class_name": "boots"},
            {"class_name": "goggles"},
        ],
        {},
    )
    assert "gloves: 1 detected" in summary["direct_answer"]
    assert "boots: 1 detected" in summary["direct_answer"]
    assert "safety goggles: 1 detected" in summary["direct_answer"]
    assert "No, safety gloves" not in summary["direct_answer"]


def test_configured_ppe_assessment_score_label_and_withholding():
    """Requirement 5: Limited score labeling and withholding when positive evidence is missing."""
    detections = [
        {"class_name": "Person", "confidence": 0.80, "bbox_xyxy": [100.0, 100.0, 200.0, 400.0]},
        # Helmet detected below threshold (0.65 < 0.70)
        {"class_name": "helmet", "confidence": 0.65, "bbox_xyxy": [120.0, 100.0, 180.0, 160.0]},
    ]
    result = evaluate_safety(detections, {"person_confidence_threshold": 0.40, "ppe_confidence_threshold": 0.70})
    assert result["score_label"] == "Configured PPE Assessment Score"
    p = result["person_assessments"][0]
    # Since helmet is below threshold and vest is not detected, positive evidence is insufficient
    assert p["safety_score"] is None
    assert "insufficient" in p["risk_level"].lower()


def test_visual_summary_deterministic_answers():
    """Requirement 6: Structured visual summary deterministically answers core questions."""
    assessment = {
        "status": "completed",
        "unique_person_count": 4,
        "person_counts": {
            "raw_detections": 6,
            "qualifying_detections": 4,
            "low_confidence_detections": 2,
            "duplicate_detections": 0,
            "unique_people": 4,
            "underestimate_explanation": "4 unique individuals qualifying.",
        },
        "person_assessments": [
            {
                "person_id": "Person 1",
                "safety_score": 100.0,
                "assessed_items": [{"item": "helmet", "status": "present"}, {"item": "vest", "status": "present"}],
            },
            {
                "person_id": "Person 2",
                "safety_score": None,
                "assessed_items": [{"item": "helmet", "status": "detected_below_threshold"}, {"item": "vest", "status": "not_detected"}],
            },
        ],
        "violation_details": [],
        "all_supported_items": ["helmet", "vest", "gloves", "boots", "goggles"],
        "unsupported_ppe_categories": ["hearing_protection", "respirator", "face_shield", "safety_harness", "no_vest"],
    }
    detections = [
        {"class_name": "Person", "confidence": 0.75, "bbox_xyxy": [100, 100, 200, 400]},
        {"class_name": "helmet", "confidence": 0.85, "bbox_xyxy": [120, 100, 180, 160]},
        {"class_name": "vest", "confidence": 0.80, "bbox_xyxy": [120, 160, 180, 300]},
    ]

    # Question 1: How many people?
    s1 = build_visual_summary(detections, assessment, query="How many people are present in this image?")
    assert "4 unique" in s1["direct_answer"].lower()
    assert "6 raw person detections" in s1["direct_answer"]
    assert "2 low-confidence" in s1["direct_answer"]

    # Question 2: Are all workers wearing helmets?
    s2 = build_visual_summary(detections, assessment, query="Are all workers wearing helmets?")
    assert "helmet" in s2["direct_answer"].lower()

    # Question 3: Are all workers wearing safety vests?
    s3 = build_visual_summary(detections, assessment, query="Are all workers wearing safety vests?")
    assert "vest" in s3["direct_answer"].lower()

    # Question 4: Are gloves, boots and safety goggles detected?
    s4 = build_visual_summary(detections, assessment, query="Are gloves, boots and safety goggles detected?")
    assert "not detected (0 detections)" in s4["direct_answer"]
    assert "cannot be verified" in s4["direct_answer"].lower()


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(vector_store, "is_ready", lambda: True)
    module = importlib.import_module("backend.main")
    monkeypatch.setattr(module, "ownership_schema_ready", lambda: True)
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(auth, "verify_id_token", lambda token: {"uid": "test-user-audit", "role": "user"})
    return module


def test_auth_scoping_and_unauthenticated_rejection(api, monkeypatch):
    class MockGraph:
        def invoke(self, state):
            return {
                "query_intent": "document_question",
                "workflow": "documents_only",
                "answer": "Wear a helmet in the fabrication zone [S1].",
                "generation_status": "completed",
                "sources": [{"citation": "S1", "filename": "Safety_Policy.pdf", "title": "Safety Policy", "page": 1}],
                "retrieved_sources": [{"citation": "S1", "filename": "Safety_Policy.pdf", "title": "Safety Policy", "page": 1, "text": "Wear a helmet."}],
                "zone_relevance": {"classification": "zone_match", "summary": "Zone matches Fabrication Zone."},
                "execution": ["query_analysis", "document_retrieval", "evidence_fusion", "answer_generation", "answer_validation", "final_response"],
                "validation": {"status": "completed", "grounding_status": "grounded"},
            }

    monkeypatch.setattr(api, "build_safety_workflow", lambda: MockGraph())

    with TestClient(api.app) as client:
        # 1. Unauthenticated request must return 401
        res = client.post("/api/safety-assistant", data={"question": "What PPE is required?"})
        assert res.status_code == 401

        # 2. Authenticated request succeeds
        res_auth = client.post(
            "/api/safety-assistant",
            headers={"Authorization": "Bearer valid-token"},
            data={"question": "What PPE is required in the fabrication zone?", "zone": "Fabrication Zone"},
        )
        assert res_auth.status_code == 200
        data = res_auth.json()
        assert "answer" in data
        assert "workflow_steps" in data
        assert data["zone_relevance"]["classification"] == "zone_match"


def test_langgraph_workflow_paths():
    """Requirement 8: Text-only, image-only, and combined LangGraph paths."""
    called = []

    def mock_inspect(state):
        called.append("inspect")
        return {"visual_evidence": {"detections": []}, "executed_nodes": {"visual_detection"}}

    def mock_retrieve(state):
        called.append("retrieve")
        return {"hits": [{"chunk_id": "c1", "text": "Helmet policy"}], "executed_nodes": {"document_retrieval"}}

    def mock_fuse(state):
        called.append("fuse")
        return {"sources": [], "context": "policy evidence", "executed_nodes": {"evidence_fusion"}}

    def mock_answer(state):
        called.append("answer")
        return {"answer": "Wear a helmet.", "executed_nodes": {"answer_generation"}}

    def mock_validate(state):
        called.append("validate")
        return {"validation": {"status": "completed"}, "executed_nodes": {"answer_validation"}, "execution": list(state.get("executed_nodes", []))}

    workflow = build_safety_workflow(services={
        "inspect": mock_inspect,
        "retrieve": mock_retrieve,
        "fuse": mock_fuse,
        "answer": mock_answer,
        "validate": mock_validate,
    })

    # 1. Text-only question
    called.clear()
    text_state = workflow.invoke({
        "query": "Which PPE items are required by the supplied workplace policy?",
        "image_path": None,
        "owner_uid": "test-user",
        "top_k": 3,
    })
    assert text_state["workflow"] == "documents_only"
    assert "retrieve" in called
    assert "inspect" not in called
    assert "fuse" in called

    # 2. Image-only question
    called.clear()
    image_state = workflow.invoke({
        "query": "How many people are in this image?",
        "image_path": "/tmp/test.jpg",
        "owner_uid": "test-user",
    })
    assert image_state["workflow"] == "visual_only"
    assert "inspect" in called
    assert "retrieve" not in called

    # 3. Combined image + policy question
    called.clear()
    combined_state = workflow.invoke({
        "query": "Are workers in this fabrication zone compliant with policy?",
        "image_path": "/tmp/test.jpg",
        "zone": "Fabrication Zone",
        "owner_uid": "test-user",
    })
    assert combined_state["workflow"] in ("image_and_documents", "multimodal_policy_and_visual")
    assert "inspect" in called
    assert "retrieve" in called
    assert "fuse" in called
