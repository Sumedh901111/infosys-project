from __future__ import annotations

import importlib
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from backend import auth
from backend import database
from backend.documind.semantic_search import classify_zone_relevance, extract_zone_references
from backend.documind import vector_store
from backend.services import detector


def _make_dummy_image() -> bytes:
    buf = BytesIO()
    img = Image.new("RGB", (100, 100), color=(73, 109, 137))
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def test_setup(monkeypatch, tmp_path):
    # Keep API integration tests isolated from the user's saved workspace DB.
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test-vigilantai.sqlite3")
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    monkeypatch.setattr(vector_store, "is_ready", lambda: True)
    api = importlib.import_module("backend.main")
    monkeypatch.setattr(api, "ensure_vector_store_ready", lambda: None)
    monkeypatch.setattr(api, "ownership_schema_ready", lambda: True)
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    return api


def _authenticate(monkeypatch, uid="user-1", email="user1@example.com", role="user"):
    claims = {"uid": uid, "email": email, "role": role}
    monkeypatch.setattr(auth, "verify_id_token", lambda token: claims)
    return {"Authorization": f"Bearer token-{uid}"}


@pytest.mark.parametrize(
    ("hits", "expected"),
    [
        ([{"chunk_id": "a", "text": "Zone 3 - Construction: PPE required."}], "exact_zone_match"),
        ([{"chunk_id": "a", "text": "Zone 2 – Fabrication: PPE required."}], "zone_mismatch"),
        ([{"chunk_id": "a", "text": "General PPE requirements apply to all employees."}], "zone_not_specified"),
        ([{"chunk_id": "a", "text": "Safety rules apply across different zones."}], "zone_not_specified"),
        ([], "zone_not_specified"),
    ],
)
def test_zone_relevance_classification(hits, expected):
    result = classify_zone_relevance("Zone 3 – Construction", hits)

    assert result["classification"] == expected
    if expected == "exact_zone_match":
        assert result["confirmed_sources"] == ["a"]
    elif expected == "zone_mismatch":
        assert result["mismatched_sources"] == ["a"]
    elif not hits:
        assert result["summary"].startswith("No policy evidence was retrieved")


@pytest.mark.parametrize("generic", ["zone", "zones", "area", "workplace", "location"])
def test_generic_location_words_are_not_zone_identifiers(generic):
    assert extract_zone_references(f"Safety rules apply across different {generic}.") == []


def test_named_zone_labels_and_punctuation_normalize_for_matching():
    assert classify_zone_relevance(
        "Zone 3 – Construction",
        [{"chunk_id": "same", "text": "Zone 3 - Construction has stricter PPE."}],
    )["classification"] == "exact_zone_match"
    assert extract_zone_references("Construction Zone requires helmets.") == ["Construction Zone"]
    assert extract_zone_references("Fabrication Area requires goggles.") == ["Fabrication Area"]
    assert classify_zone_relevance(
        "Fabrication Zone A",
        [{"chunk_id": "fab", "text": "Workers in Fabrication Zone A must wear helmets."}],
    )["classification"] == "exact_zone_match"


def test_person_ids_are_contiguous_after_dedup_and_ambiguous_ppe_is_unassigned():
    from backend.services.safety_rules import evaluate_safety

    detections = [
        {"class_name": "person", "confidence": .8, "bbox_xyxy": [0, 0, 100, 200]},
        {"class_name": "person", "confidence": .95, "bbox_xyxy": [1, 0, 101, 200]},
        {"class_name": "person", "confidence": .9, "bbox_xyxy": [80, 0, 180, 200]},
        {"class_name": "helmet", "confidence": .95, "bbox_xyxy": [90, 10, 100, 30]},
    ]
    result = evaluate_safety(detections, "image")
    assert result["raw_person_detection_count"] == 3
    assert result["unique_person_count"] == 2
    assert [p["person_id"] for p in result["person_assessments"]] == ["person-1", "person-2"]
    assert result["unassigned_detection_count"] == 1


def test_visual_count_answers_use_real_detections_and_person_associations():
    from backend.services.visual_summary import build_visual_summary

    assessment = {
        "raw_person_detection_count": 2,
        "unique_person_count": 1,
        "person_assessments": [{"person_id": "person-1", "observed_ppe": {
            "helmet": [{"class_name": "hardhat", "confidence": .9}],
        }}],
        "violation_details": [],
    }
    summary = build_visual_summary(
        "How many workers are wearing helmets?",
        [{"class_name": "person"}, {"class_name": "person"}, {"class_name": "hardhat"}],
        assessment,
    )
    assert summary["unique_person_count"] == 1
    assert "1 unique person" in summary["direct_answer"]
    assert "1 helmet detection" in summary["direct_answer"]


def test_vector_search_deduplicates_copies_before_top_k(monkeypatch):
    class FakeCollection:
        def count(self, where=None):
            return 3

        def query(self, **kwargs):
            assert kwargs["n_results"] == 3
            assert kwargs["where"] == {
                "$and": [
                    {"owner_uid": "owner"},
                    {"repository_id": "repo"},
                    {"category": "safety"},
                ]
            }
            return {
                "ids": [["copy-a", "copy-b", "distinct"]],
                "documents": [["Shared PPE rule!", " shared   PPE rule. ", "Different rule"]],
                "metadatas": [[
                    {"stored_name": "one.pdf", "original_filename": "Policy.pdf", "doc_id": "doc-1"},
                    {"stored_name": "two.pdf", "original_filename": "Policy copy.pdf", "doc_id": "doc-2"},
                    {"stored_name": "one.pdf", "original_filename": "Policy.pdf", "doc_id": "doc-1"},
                ]],
                "distances": [[0.1, 0.2, 0.3]],
            }

    monkeypatch.setattr(vector_store, "_ensure_ready", lambda: FakeCollection())
    hits = vector_store.search([0.1], top_k=2, owner_uid="owner", repository_id="repo", category="safety")

    assert [hit["text"] for hit in hits] == ["Shared PPE rule!", "Different rule"]
    assert hits[0]["similarity"] == 0.9
    assert hits[0]["duplicate_sources"][0]["stored_name"] == "two.pdf"
    assert hits[1]["stored_name"] == "one.pdf"


def test_vector_search_deduplicates_near_copies_but_keeps_different_policy(monkeypatch):
    near_a = (
        "Workers must wear approved hard hats in the fabrication work area at all times. "
        "Supervisors shall inspect helmets before each shift and replace damaged protective "
        "equipment immediately. These requirements apply to contractors and employees."
    )
    near_b = near_a.replace("approved hard hats", "approved safety hard hats").replace(
        "before each shift", "before every shift"
    )
    different_policy = (
        "Chemical storage cabinets must remain locked and clearly labeled. Staff handling "
        "corrosive liquids must use face shields, gloves, and spill response equipment. "
        "Report leaks to the supervisor immediately."
    )

    class FakeCollection:
        def count(self, where=None):
            return 3

        def query(self, **kwargs):
            return {
                "ids": [["best-copy", "near-copy", "other-policy"]],
                "documents": [[near_a, near_b, different_policy]],
                "metadatas": [[
                    {"stored_name": "report-copy-a.pdf", "original_filename": "Report.pdf"},
                    {"stored_name": "report-copy-b.pdf", "original_filename": "Report copy.pdf"},
                    {"stored_name": "safety-policy.pdf", "original_filename": "Safety policy.pdf"},
                ]],
                "distances": [[0.1, 0.12, 0.15]],
            }

    monkeypatch.setattr(vector_store, "_ensure_ready", lambda: FakeCollection())
    hits = vector_store.search([0.1], top_k=3, owner_uid="owner")

    assert [hit["chunk_id"] for hit in hits] == ["best-copy", "other-policy"]
    assert hits[0]["similarity"] == 0.9
    assert hits[0]["stored_name"] == "report-copy-a.pdf"
    assert hits[0]["duplicate_sources"][0]["stored_name"] == "report-copy-b.pdf"


def test_vector_search_prefers_relevant_sections_and_keeps_distinct_scopes(monkeypatch):
    class FakeCollection:
        def count(self, where=None):
            return 3

        def query(self, **kwargs):
            return {
                "ids": [["a", "b", "c"]],
                "documents": [[
                    "Document control approved by manager effective date 2024 revision history.",
                    "When welding, wear a face shield and welding gloves in the fabrication area.",
                    "For chemical handling, wear a face shield, chemical gloves, and apron.",
                ]],
                "metadatas": [[
                    {"doc_id": "d", "stored_name": "policy.pdf", "section_heading": "Document control"},
                    {"doc_id": "d", "stored_name": "policy.pdf", "section_heading": "Welding PPE", "page": "4"},
                    {"doc_id": "d", "stored_name": "policy.pdf", "section_heading": "Chemical PPE", "page": "8"},
                ]],
                "distances": [[0.08, 0.15, 0.17]],
            }

    monkeypatch.setattr(vector_store, "_ensure_ready", lambda: FakeCollection())
    hits = vector_store.search([0.1], top_k=3, owner_uid="owner", query_text="welding face shield")
    assert [hit["chunk_id"] for hit in hits] == ["b", "c", "a"]
    assert hits[0]["page"] == 4
    assert hits[0]["section"] == "Welding PPE"


# 1. The new endpoint requires Firebase authentication.
def test_analyze_with_policy_requires_authentication(test_setup):
    api = test_setup
    with TestClient(api.app) as client:
        # No Authorization header
        response = client.post(
            "/api/analyze-with-policy",
            files={"file": ("test.jpg", _make_dummy_image(), "image/jpeg")},
            data={"zone": "Zone A"},
        )
        assert response.status_code == 401
        assert "authentication" in response.json()["detail"].lower()


# 2. Valid image upload reaches the inference pipeline.
def test_valid_image_upload_reaches_inference_pipeline(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="worker-42")

    inference_called = {}
    mock_detections = [
        {"class_id": 0, "class_name": "helmet", "confidence": 0.95, "bbox_xyxy": [10, 10, 50, 50]},
        {"class_id": 6, "class_name": "person", "confidence": 0.92, "bbox_xyxy": [5, 5, 90, 150]},
    ]

    def fake_inference(path, media_type):
        inference_called["path"] = path
        inference_called["media_type"] = media_type
        return {"detections": mock_detections, "annotated_filename": "annotated_test.jpg"}

    llm_called = {}

    def fake_llm(question, visual_evidence, context):
        llm_called["question"] = question
        llm_called["visual_evidence"] = visual_evidence
        llm_called["context"] = context
        return "### 1. Visual Evidence\nHelmet detected on person."

    monkeypatch.setattr(api, "run_ppe_inference", fake_inference)
    monkeypatch.setattr(api, "generate_visual_policy_answer", fake_llm)
    monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: 0)

    with TestClient(api.app) as client:
        response = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("site_photo.jpg", _make_dummy_image(), "image/jpeg")},
            data={"zone": "Zone B", "question": "Check PPE compliance for Zone B"},
        )

        assert response.status_code == 200, response.text
        data = response.json()

        assert inference_called["media_type"] == "image"
        assert Path(inference_called["path"]).exists()
        assert data["original_filename"] == "site_photo.jpg"
        assert data["zone"] == "Zone B"
        assert data["detections"] == mock_detections
        assert data["safety_assessment"] is not None
        assert data["annotated_image_url"] == f"/api/results/{data['analysis_id']}/annotated"
        assert "Visual Evidence" in data["generated_answer"]
        assert data["model_name"] == "openai/gpt-oss-20b"
        assert data["retrieved_chunks"] == 0

        # Verify LLM received correct user-specified zone
        assert llm_called["visual_evidence"]["user_supplied_zone"] == "Zone B"


@pytest.mark.parametrize("endpoint", ["/api/analyze", "/api/analyze-with-policy"])
def test_both_workflows_return_all_shared_detector_classes(test_setup, monkeypatch, endpoint):
    api = test_setup
    headers = _authenticate(monkeypatch, uid=f"all-classes-{endpoint.rsplit('/', 1)[-1]}")
    all_class_names = [
        "helmet", "gloves", "vest", "boots", "goggles", "none", "Person",
        "no_helmet", "no_goggle", "no_gloves", "no_boots",
    ]
    detections = [
        {
            "class_id": class_id,
            "class_name": name,
            "confidence": 0.35 if class_id in {1, 3, 4, 8, 9, 10} else 0.9,
            "bbox_xyxy": [10, 10, 80, 120],
        }
        for class_id, name in enumerate(all_class_names)
    ]

    assert api.run_ppe_inference is detector.run_ppe_inference
    monkeypatch.setattr(
        api,
        "run_ppe_inference",
        lambda path, media_type: {"detections": detections, "annotated_filename": None},
    )
    monkeypatch.setattr(api, "generate_visual_policy_answer", lambda *args: "Grounded analysis.")
    monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: 0)

    with TestClient(api.app) as client:
        response = client.post(
            endpoint,
            headers=headers,
            files={"file": ("ppe-classes.jpg", _make_dummy_image(), "image/jpeg")},
            data={"zone": "Zone A"},
        )

    assert response.status_code == 200, response.text
    assert response.json()["detections"] == detections


# 3. Relevant policy chunks are retrieved with owner scoping.
def test_policy_chunks_retrieved_with_owner_scoping(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="owner-77")

    mock_detections = [
        {"class_id": 1, "class_name": "no_helmet", "confidence": 0.88, "bbox_xyxy": [10, 10, 50, 50]},
        {"class_id": 6, "class_name": "person", "confidence": 0.90, "bbox_xyxy": [5, 5, 90, 150]},
    ]

    monkeypatch.setattr(
        api,
        "run_ppe_inference",
        lambda path, media_type: {"detections": mock_detections, "annotated_filename": None},
    )

    vector_search_captured = {}
    mock_hits = [
        {
            "chunk_id": "chunk-101",
            "stored_name": "safety_policy.pdf",
            "original_filename": "Company_Safety_Manual.pdf",
            "page": 12,
            "section_heading": "Head Protection Standards",
            "similarity": 0.89,
            "distance": 0.11,
            "text": "All personnel entering active construction zones must wear an approved hard hat.",
        },
        {
            "chunk_id": "chunk-102",
            "stored_name": "other_policy.pdf",
            "original_filename": "Other_Policy.pdf",
            "page": 4,
            "section_heading": "Zone B Requirements",
            "similarity": 0.82,
            "distance": 0.18,
            "text": "Zone B - Fabrication requires safety goggles and protective gloves.",
        },
    ]

    def fake_vector_search(query_vec, **kwargs):
        vector_search_captured.update(kwargs)
        return mock_hits

    llm_context_captured = {}
    llm_visual_evidence = {}

    def fake_llm(question, visual_evidence, context):
        llm_context_captured["context"] = context
        llm_visual_evidence.update(visual_evidence)
        return (
            "### 1. Visual Evidence\nThe model returned an explicit no_helmet detection.\n"
            "### 3. Relevant Policy\nPersonnel entering active construction zones must wear an approved hard hat."
        )

    monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: 1)
    monkeypatch.setattr(api, "embed_query", lambda query: [0.1, 0.2, 0.3])
    monkeypatch.setattr(api, "vector_search", fake_vector_search)
    monkeypatch.setattr(api, "generate_visual_policy_answer", fake_llm)

    with TestClient(api.app) as client:
        response = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("worker.jpg", _make_dummy_image(), "image/jpeg")},
            data={
                "zone": "Sector 4",
                "repository_id": "repo-site-a",
                "category": "Safety Manuals",
                "top_k": 3,
            },
        )

        assert response.status_code == 200, response.text
        data = response.json()

        # Check owner scoping applied to vector search
        assert vector_search_captured["owner_uid"] == "owner-77"
        assert vector_search_captured["repository_id"] == "repo-site-a"
        assert vector_search_captured["category"] == "Safety Manuals"
        assert vector_search_captured["top_k"] == 3

        # Check retrieved sources in response
        assert data["retrieved_chunks"] == 2
        assert len(data["retrieved_sources"]) == 2
        assert data["answer"] == data["generated_answer"]
        assert data["generation_status"] == "completed"
        assert "The model returned an explicit no_helmet detection." in data["generated_answer"]
        assert "Personnel entering active construction zones must wear an approved hard hat [S1]." in data["generated_answer"]
        source = data["retrieved_sources"][0]
        assert source["filename"] == "Company_Safety_Manual.pdf"
        assert source["page"] == 12
        assert source["section_heading"] == "Head Protection Standards"
        assert source["similarity"] == 0.89
        assert source["citation"] == "S1"
        assert source["text"] == mock_hits[0]["text"]

        # Check formatted context passed to LLM includes filename, page, section
        llm_context = llm_context_captured["context"]
        assert "Company_Safety_Manual.pdf" in llm_context
        assert "Page: 12" in llm_context
        assert "Section: Head Protection Standards" in llm_context
        assert "All personnel entering active construction zones" in llm_context
        assert "[S1] Source: Company_Safety_Manual.pdf" in llm_context
        assert source["zone_relevance"] == "zone_not_specified"
        assert data["retrieved_sources"][1]["zone_relevance"] == "zone_mismatch"
        evaluated = llm_visual_evidence["zone_evaluation"]["sources_evaluated"]
        assert [item["classification"] for item in evaluated] == [
            "zone_not_specified",
            "zone_mismatch",
        ]
        assert "Retrieved Source Zone Classifications" not in data["generated_answer"]
        assert "Zone B applies to Sector 4" not in data["generated_answer"]


@pytest.mark.parametrize("generation_mode", ["empty", "exception"])
def test_failed_policy_generation_preserves_source_classifications(
    test_setup, monkeypatch, generation_mode
):
    api = test_setup
    headers = _authenticate(monkeypatch, uid=f"generation-{generation_mode}")
    monkeypatch.setattr(
        api,
        "run_ppe_inference",
        lambda path, media_type: {"detections": [], "annotated_filename": None},
    )
    monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: 2)
    monkeypatch.setattr(api, "embed_query", lambda query: [0.1, 0.2])
    monkeypatch.setattr(
        api,
        "vector_search",
        lambda *args, **kwargs: [
            {
                "chunk_id": "mismatch-source",
                "stored_name": "zone_b.pdf",
                "original_filename": "Zone_B_Policy.pdf",
                "page": 2,
                "text": "Zone B - Fabrication requires face shields.",
            },
            {
                "chunk_id": "unverified-source",
                "stored_name": "general.pdf",
                "original_filename": "General_Policy.pdf",
                "page": 1,
                "text": "Employees must wear eye protection in work areas.",
            },
        ],
    )

    if generation_mode == "empty":
        monkeypatch.setattr(api, "generate_visual_policy_answer", lambda *args: "  ")
    else:
        def raise_generation_error(*args):
            raise RuntimeError("Groq API unavailable")

        monkeypatch.setattr(api, "generate_visual_policy_answer", raise_generation_error)

    with TestClient(api.app) as client:
        response = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("scene.jpg", _make_dummy_image(), "image/jpeg")},
            data={"zone": "Zone A"},
        )

    assert response.status_code == 502
    data = response.json()
    assert data["generation_status"] == "failed"
    assert "AI answer generation failed" in data["detail"]
    assert data["answer"] == data["generated_answer"]
    assert "substantive analysis is unavailable" in data["generated_answer"]
    assert "Retrieved Source Zone Classifications" not in data["generated_answer"]
    assert data["retrieved_sources"][0]["zone_relevance"] == "zone_mismatch"
    assert data["retrieved_sources"][1]["zone_relevance"] == "zone_not_specified"


# 4. No retrieved policy produces an explicit insufficient-evidence response.
def test_no_retrieved_policy_produces_explicit_insufficient_evidence(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="user-no-docs")

    monkeypatch.setattr(
        api,
        "run_ppe_inference",
        lambda path, media_type: {"detections": [], "annotated_filename": None},
    )
    monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: 0)

    llm_context_captured = {}

    def fake_llm(question, visual_evidence, context):
        llm_context_captured["context"] = context
        return "### 3. Relevant Policy\nPolicy evidence is unavailable in the knowledge base."

    monkeypatch.setattr(api, "generate_visual_policy_answer", fake_llm)

    with TestClient(api.app) as client:
        response = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("empty_scene.jpg", _make_dummy_image(), "image/jpeg")},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["retrieved_chunks"] == 0
        assert data["retrieved_sources"] == []
        assert "POLICY EVIDENCE UNAVAILABLE" in llm_context_captured["context"]
        assert "Policy evidence is unavailable" in data["generated_answer"]


# 5. Video upload is rejected.
def test_video_upload_is_rejected(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="user-video")

    async def fake_save_video(file):
        return {
            "original_filename": file.filename,
            "filename": "test.mp4",
            "media_type": "video",
            "size_bytes": 1024,
            "path": Path("/tmp/fake.mp4"),
        }

    monkeypatch.setattr(api, "save_validated_upload", fake_save_video)

    detector_called = []
    monkeypatch.setattr(api, "run_ppe_inference", lambda *a, **k: detector_called.append(True))

    with TestClient(api.app) as client:
        response = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("workplace_feed.mp4", b"video-bytes", "video/mp4")},
        )

        assert response.status_code == 400
        assert "Video analysis is not supported" in response.json()["detail"]
        assert len(detector_called) == 0


# 6. Existing /api/analyze and /api/knowledge/ask behavior remains unchanged.
def test_existing_endpoints_unbroken(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="user-existing")

    # Test /api/analyze
    mock_detections = [
        {"class_id": 0, "class_name": "helmet", "confidence": 0.9, "bbox_xyxy": [1, 2, 3, 4]}
    ]
    monkeypatch.setattr(
        api,
        "run_ppe_inference",
        lambda path, media_type: {"detections": mock_detections, "annotated_filename": "annotated.jpg"},
    )

    with TestClient(api.app) as client:
        res_analyze = client.post(
            "/api/analyze",
            headers=headers,
            files={"file": ("frame.jpg", _make_dummy_image(), "image/jpeg")},
            data={"zone": "Assembly Zone"},
        )
        assert res_analyze.status_code == 200
        analyze_data = res_analyze.json()
        assert analyze_data["status"] == "completed"
        assert analyze_data["detections"] == mock_detections
        saved_analysis = database.get_analysis(analyze_data["analysis_id"], owner_uid="user-existing")
        assert saved_analysis["zone"] == "Assembly Zone"
        assert "generated_answer" not in analyze_data  # Ensure /api/analyze format is unchanged

        # Test /api/knowledge/ask
        monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: 1)
        monkeypatch.setattr(api, "embed_query", lambda query: [0.1, 0.2])
        monkeypatch.setattr(
            api,
            "vector_search",
            lambda *a, **kw: [{
                "filename": "Standard.pdf",
                "page": 1,
                "section_heading": "PPE",
                "text": "Gloves required.",
                "similarity": 0.85,
            }],
        )
        monkeypatch.setattr(api, "generate_answer", lambda q, c: "Gloves are required [S1].")

        res_ask = client.post(
            "/api/knowledge/ask",
            headers=headers,
            json={"query": "Are gloves required?", "top_k": 2},
        )
        assert res_ask.status_code == 200
        ask_data = res_ask.json()
        assert "Gloves are required [S1]." == ask_data["answer"]
        assert ask_data["sources"][0]["citation"] == "S1"
        assert ask_data["model"] == "openai/gpt-oss-20b"
        assert len(ask_data["sources"]) == 1


# 7. Unit test for generator.py: prompt rules, model, and response headings
def test_generate_visual_policy_answer_prompt_rules_and_contract(monkeypatch):
    from backend.rag import generator

    captured_call = {}

    class FakeChatResponse:
        choices = [
            SimpleNamespace(
                message=SimpleNamespace(
                    content=(
                        "### 1. Visual Evidence\nOne person with helmet detected.\n"
                        "### 2. Potential Safety Violations\nNone.\n"
                        "### 3. Relevant Policy\nManual section 2.\n"
                        "### 4. Explanation\nCompliant with requirements.\n"
                        "### 5. Recommended Corrective Actions\nMaintain PPE standards."
                    )
                )
            )
        ]

    def fake_create(**kwargs):
        captured_call.update(kwargs)
        return FakeChatResponse()

    monkeypatch.setattr(generator.client.chat.completions, "create", fake_create)

    visual_evidence = {
        "user_supplied_zone": "Zone A",
        "detections_count": 1,
        "detections": [{"class_name": "helmet", "confidence": 0.95}],
    }
    answer = generator.generate_visual_policy_answer(
        question="Is this worker compliant?",
        visual_evidence=visual_evidence,
        context="Source: Policy.pdf\nContent: Hard hats required in Zone A.",
    )

    assert "Visual Evidence" in answer
    assert captured_call["model"] == "openai/gpt-oss-20b"
    assert captured_call["temperature"] == 0.2
    assert captured_call["max_completion_tokens"] == 1100
    assert captured_call["reasoning_effort"] == "low"
    assert captured_call["include_reasoning"] is False

    messages = captured_call["messages"]
    system_msg = next(m["content"] for m in messages if m["role"] == "system")
    user_msg = next(m["content"] for m in messages if m["role"] == "user")

    # Verify system prompt rules
    assert "Use ONLY the supplied YOLO visual evidence" in system_msg
    assert "Never invent PPE detections, people, worker identities, workplace zones, or policies" in system_msg
    assert "Never interpret absence of a positive PPE detection as proof that PPE is missing" in system_msg
    assert "Distinguish confirmed model detections from potential safety violations" in system_msg
    assert "Never claim legal or regulatory compliance without supporting evidence" in system_msg
    assert "State clearly when the visual evidence or retrieved policy documents are insufficient" in system_msg
    assert "Never present conditional PPE as mandatory for every worker" in system_msg
    assert "Preserve source conditions, exceptions, qualifiers, and modality" in system_msg
    assert "Never invent citations or source details" in system_msg
    assert "### 1. Direct Answer" in system_msg
    assert "### 2. Visual Evidence" in system_msg
    assert "### 3. Potential Safety Violations" in system_msg
    assert "### 4. Relevant Workplace Policy" in system_msg
    assert "### 5. Policy Applicability to Supplied Zone" in system_msg
    assert "### 6. Explanation" in system_msg
    assert "### 7. Recommended Corrective Actions" in system_msg

    # Verify user message structure
    assert "Is this worker compliant?" in user_msg
    assert "Zone A" in user_msg
    assert "Policy.pdf" in user_msg


def test_generator_logs_empty_groq_completion_details(monkeypatch, caplog):
    from backend.rag import generator

    class EmptyCompletion:
        choices = [
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content=None, tool_calls=None, refusal=None),
            )
        ]
        usage = SimpleNamespace(prompt_tokens=4000, completion_tokens=1200, total_tokens=5200)

    monkeypatch.setattr(
        generator.client.chat.completions,
        "create",
        lambda **kwargs: EmptyCompletion(),
    )

    with pytest.raises(RuntimeError, match="token limit"):
        generator.generate_visual_policy_answer(
            "question", {"secret": "private visual data"}, "private policy text"
        )

    assert "'finish_reason': 'length'" in caplog.text
    assert "'choices_count': 1" in caplog.text
    assert "'content_type': 'NoneType'" in caplog.text
    assert "'content_empty': True" in caplog.text
    assert "'completion_tokens': 1200" in caplog.text
    assert "private visual data" not in caplog.text
    assert "private policy text" not in caplog.text


def test_generator_logs_groq_api_error_without_sensitive_content(monkeypatch, caplog):
    from backend.rag import generator

    monkeypatch.setattr(generator, "API_KEY", "test-secret-key")

    def raise_api_error(**kwargs):
        raise ValueError("API key test-secret-key rejected request: private document text")

    monkeypatch.setattr(generator.client.chat.completions, "create", raise_api_error)

    with pytest.raises(RuntimeError, match="request failed"):
        generator.generate_visual_policy_answer(
            "question", {"secret": "private visual data"}, "private document text"
        )

    assert "exception_type=ValueError" in caplog.text
    assert "status=None" in caplog.text
    assert "test-secret-key" not in caplog.text
    assert "private document text" not in caplog.text
    assert "private visual data" not in caplog.text


def test_generator_existing_answer_function_preserved(monkeypatch):
    from backend.rag import generator

    captured_call = {}

    class FakeChatResponse:
        choices = [
            SimpleNamespace(message=SimpleNamespace(content="Document answer here."))
        ]

    def fake_create(**kwargs):
        captured_call.update(kwargs)
        return FakeChatResponse()

    monkeypatch.setattr(generator.client.chat.completions, "create", fake_create)

    result = generator.generate_answer("What is the rule?", "Context text")
    assert result == "Document answer here."
    assert captured_call["model"] == "openai/gpt-oss-20b"
    assert captured_call["max_completion_tokens"] == 1100
    system_msg = captured_call["messages"][0]["content"]
    assert "Do not turn task-specific, exposure-specific, or location-specific PPE into a universal requirement" in system_msg
    assert "Preserve every condition, exception, qualifier, and modality" in system_msg
    assert "do not provide enough information" in system_msg


# 8. Error handling and input validation tests
def test_top_k_and_category_validation(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="user-val")

    with TestClient(api.app) as client:
        # top_k too large (> 10)
        res_high_k = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("test.jpg", _make_dummy_image(), "image/jpeg")},
            data={"top_k": 15},
        )
        assert res_high_k.status_code == 400
        assert "top_k must be between 1 and 10" in res_high_k.json()["detail"]

        # top_k too small (< 1)
        res_zero_k = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("test.jpg", _make_dummy_image(), "image/jpeg")},
            data={"top_k": 0},
        )
        assert res_zero_k.status_code == 400
        assert "top_k must be between 1 and 10" in res_zero_k.json()["detail"]

        # Invalid category
        res_cat = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("test.jpg", _make_dummy_image(), "image/jpeg")},
            data={"category": "Nonexistent Category"},
        )
        assert res_cat.status_code == 400
        assert "Unsupported document category" in res_cat.json()["detail"]


def test_detector_and_groq_error_clean_handling(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="user-err")

    # Detector error raises 500
    def raise_detector_error(*a, **kw):
        from backend.services.detector import DetectorError
        raise DetectorError("Checkpoint weights corrupted")

    monkeypatch.setattr(api, "run_ppe_inference", raise_detector_error)

    with TestClient(api.app) as client:
        res_det = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("test.jpg", _make_dummy_image(), "image/jpeg")},
        )
        assert res_det.status_code == 500
        assert "PPE detector inference failed" in res_det.json()["detail"]

    # Groq error raises 502
    monkeypatch.setattr(
        api,
        "run_ppe_inference",
        lambda *a, **kw: {"detections": [], "annotated_filename": None},
    )

    def raise_groq_error(*a, **kw):
        raise RuntimeError("Groq connection timeout")

    monkeypatch.setattr(api, "generate_visual_policy_answer", raise_groq_error)

    with TestClient(api.app) as client:
        res_groq = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("test.jpg", _make_dummy_image(), "image/jpeg")},
        )
        assert res_groq.status_code == 502
        assert "AI answer generation failed" in res_groq.json()["detail"]


# 9. Frontend Integration tests
def test_visual_policy_routes_redirect_to_unified_safety_assistant(test_setup):
    api = test_setup
    with TestClient(api.app, follow_redirects=False) as client:
        response = client.get("/visual-policy")
        alias = client.get("/visual-policy.html")
        assistant = client.get("/safety-assistant")
        assert response.status_code == alias.status_code == 307
        assert response.headers["location"] == "/safety-assistant"
        assert alias.headers["location"] == "/safety-assistant"
        assert assistant.status_code == 200
        assert 'id="assistantForm"' in assistant.text
        assert 'id="assistantImage"' in assistant.text


def test_frontend_navigation_and_hero_link_includes_visual_policy():
    app_js = Path("frontend/app.js").read_text(encoding="utf-8")
    assert 'key: "visual-policy"' not in app_js
    assert 'label: "Visual Policy Analysis"' not in app_js
    assert 'href: "/visual-policy"' not in app_js
    assert 'href: "/safety-assistant"' in app_js
    assert 'initSafetyAssistantPage' in app_js
    assert 'renderAssistantMarkdown(answerBox, synthesis)' in app_js
    assert 'source-${src.citation}' in app_js
    assert 'src.text' in app_js
    assert 'policy-summary-grid' in app_js
    css = Path("frontend/enterprise.css").read_text(encoding="utf-8")
    assert ".policy-answer-box table" in css
    assert ".source-card .source-passage-text" in css
    assert "#405168" in app_js

    index_html = Path("frontend/index.html").read_text(encoding="utf-8")
    assert 'href="/visual-policy"' not in index_html
    assert 'href="/safety-assistant"' in index_html


# 10. Compliance Scoring Interpretation Regression Tests
def test_safety_rules_scoring_interpretation_and_metadata():
    from backend.services import safety_rules

    # Test full compliance case
    detections = [
        {"class_name": "person", "confidence": 0.95, "bbox_xyxy": [10, 10, 100, 200]},
        {"class_name": "helmet", "confidence": 0.90, "bbox_xyxy": [20, 15, 60, 50]},
        {"class_name": "vest", "confidence": 0.88, "bbox_xyxy": [20, 60, 80, 130]},
    ]
    result = safety_rules.evaluate_safety(detections, media_type="image")

    assert result["score_label"] == "Configured PPE Assessment Score"
    assert "configured_required_items" in result
    assert result["configured_required_items"] == ["helmet", "vest", "gloves", "goggles", "boots"]
    assert "100%" in result["score_interpretation"]
    assert "not mean that every workplace or regulatory policy requirement was satisfied" in result["score_interpretation"]

    person = result["person_assessments"][0]
    assert person["score_label"] == "Configured PPE Assessment Score"
    assert person["safety_score"] is None
    assert person["configured_items"] == ["helmet", "vest", "gloves", "goggles", "boots"]
    assert len(person["assessed_items"]) == 5
    assert "100%" in person["score_interpretation"]


def test_insufficient_evidence_preserved_never_converted_to_violation():
    from backend.services import safety_rules

    # Person has a helmet, but no detection (neither vest nor no_vest) for vest
    detections = [
        {"class_name": "person", "confidence": 0.95, "bbox_xyxy": [10, 10, 100, 200]},
        {"class_name": "helmet", "confidence": 0.90, "bbox_xyxy": [20, 15, 60, 50]},
    ]
    result = safety_rules.evaluate_safety(detections, media_type="image")

    person = result["person_assessments"][0]
    assert person["status"] == "insufficient_data"
    assert person["safety_score"] is None
    assert person["risk_level"] == "insufficient_data"

    # Find vest item
    vest_item = next(item for item in person["assessed_items"] if item["item"] == "vest")
    assert vest_item["status"] == "insufficient_evidence"
    assert "absence is not treated as a violation" in vest_item["reason"]

    # CRITICAL: No violation detail should be created for unobserved/missing positive PPE
    assert len(result["violation_details"]) == 0


def test_low_confidence_positive_detection_is_inconclusive_not_safe_or_missing():
    from backend.services import safety_rules

    result = safety_rules.evaluate_safety([
        {"class_name": "person", "confidence": .95, "bbox_xyxy": [0, 0, 100, 200]},
        {"class_name": "helmet", "confidence": .25, "bbox_xyxy": [20, 10, 50, 40]},
    ])
    helmet = next(item for item in result["person_assessments"][0]["all_supported_items"] if item["item"] == "helmet")
    assert helmet["status"] == "insufficient_evidence"
    assert helmet["positive_evidence"] == []
    assert helmet["below_threshold_evidence"][0]["confidence"] == .25
    assert result["violation_details"] == []


def test_all_configured_missing_categories_are_confirmed_per_person_without_absence_inference(monkeypatch):
    from backend.services import safety_rules

    required = "helmet,vest,gloves,goggles,boots"
    monkeypatch.setenv("VIGILANTAI_REQUIRED_PPE", required)
    detections = [
        {"class_name": "person", "confidence": .95, "bbox_xyxy": [0, 0, 100, 200]},
        {"class_name": "person", "confidence": .95, "bbox_xyxy": [100, 0, 200, 200]},
        {"class_name": "no_helmet", "confidence": .95, "bbox_xyxy": [20, 10, 50, 40]},
        {"class_name": "no_vest", "confidence": .95, "bbox_xyxy": [20, 60, 80, 130]},
        {"class_name": "no_gloves", "confidence": .95, "bbox_xyxy": [120, 70, 145, 90]},
        {"class_name": "no_goggle", "confidence": .95, "bbox_xyxy": [120, 20, 145, 40]},
        {"class_name": "no_boots", "confidence": .95, "bbox_xyxy": [120, 160, 150, 190]},
    ]

    result = safety_rules.evaluate_safety(detections, media_type="image")
    assert {(item["person_id"], item["item"]) for item in result["violation_details"]} == {
        ("person-1", "helmet"), ("person-1", "vest"),
        ("person-2", "gloves"), ("person-2", "goggles"), ("person-2", "boots"),
    }

    # A positive PPE class not observed is not, by itself, evidence of absence.
    no_visual_evidence = safety_rules.evaluate_safety(
        [detections[0]], media_type="image"
    )
    assert no_visual_evidence["violation_details"] == []
    assert all(
        item["status"] == "insufficient_evidence"
        for item in no_visual_evidence["person_assessments"][0]["assessed_items"]
    )


def test_api_analyze_with_policy_scoring_response(test_setup, monkeypatch):
    api = test_setup
    headers = _authenticate(monkeypatch, uid="auditor-1")
    monkeypatch.setenv("VIGILANTAI_REQUIRED_PPE", "helmet,vest")

    mock_detections = [
        {"class_id": 6, "class_name": "person", "confidence": 0.92, "bbox_xyxy": [10, 10, 100, 200]},
        {"class_id": 0, "class_name": "helmet", "confidence": 0.95, "bbox_xyxy": [20, 15, 60, 50]},
        {"class_id": 2, "class_name": "vest", "confidence": 0.91, "bbox_xyxy": [20, 60, 80, 130]},
    ]

    monkeypatch.setattr(
        api,
        "run_ppe_inference",
        lambda path, media_type: {"detections": mock_detections, "annotated_filename": "annotated.jpg"},
    )
    monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: 0)

    captured_visual_evidence = {}

    def fake_llm(question, visual_evidence, context):
        captured_visual_evidence.update(visual_evidence)
        return "### 1. Visual Evidence\nConfirmed detections."

    monkeypatch.setattr(api, "generate_visual_policy_answer", fake_llm)

    with TestClient(api.app) as client:
        response = client.post(
            "/api/analyze-with-policy",
            headers=headers,
            files={"file": ("site.jpg", _make_dummy_image(), "image/jpeg")},
        )
        assert response.status_code == 200
        data = response.json()

        assert data["score_label"] == "Configured PPE Assessment Score"
        assert data["configured_required_items"] == ["helmet", "vest"]
        assert "100%" in data["score_explanation"]
        assert "not that every workplace or regulatory policy requirement was satisfied" in data["score_explanation"]

        # Check visual evidence passed to LLM
        rules = captured_visual_evidence.get("evidence_interpretation_rules", [])
        assert any("Configured PPE Assessment Score" in r for r in rules)
        assert any("100%" in r and "not mean" in r.lower() for r in rules)
        assert any("insufficient evidence" in r.lower() for r in rules)


def test_generator_system_prompt_scoring_rules(monkeypatch):
    from backend.rag import generator

    captured_prompt = {}

    class DummyChoice:
        message = SimpleNamespace(content="### 1. Visual Evidence\nOk")

    class DummyResponse:
        choices = [DummyChoice()]

    def fake_create(model, messages, **kwargs):
        captured_prompt["system"] = messages[0]["content"]
        return DummyResponse()

    monkeypatch.setattr(generator.client.chat.completions, "create", fake_create)

    generator.generate_visual_policy_answer(
        question="Check compliance",
        visual_evidence={"status": "completed"},
        context="Policy context",
    )

    sys_text = captured_prompt["system"]
    assert "Configured PPE Assessment Score" in sys_text
    assert "100%" in sys_text
    assert "not mean that every workplace" in sys_text.lower()
    assert "insufficient_evidence" in sys_text
    assert "never convert it into a violation" in sys_text


def test_frontend_renders_configured_score_and_scope_notice():
    app_js = Path("frontend/app.js").read_text(encoding="utf-8")
    assert "Configured PPE Assessment Score" in app_js
    assert "policy-scoring-notice" in app_js
    assert "Assessed items:" in app_js
    assert "100%" in app_js
    assert "not mean that every workplace or regulatory policy requirement was satisfied" in app_js



