from backend.rag.workflow import (
    _answer,
    _fuse,
    _inspect,
    _retrieve,
    _route_after_understanding,
    _understand,
    _validate,
    build_safety_workflow,
)
import pytest


def test_retrieval_selects_requested_document_source_type():
    captured = {}

    def search(_embedding, **kwargs):
        captured.update(kwargs)
        return []

    _retrieve({"query": "What does the safety policy require?", "owner_uid": "user"}, lambda _: [0.1], search)
    assert captured["source_type"] == "authoritative_safety"

    _retrieve({"query": "Show the inspection report findings", "owner_uid": "user"}, lambda _: [0.1], search)
    assert captured["source_type"] == "inspection_report"

    _retrieve({"query": "Summarize my analysis PDF", "owner_uid": "user"}, lambda _: [0.1], search)
    assert captured["source_type"] == "generated_analysis"


def test_visual_inspection_keeps_absent_items_uncertain():
    result = _inspect(
        {"image_path": "image.jpg", "media_type": "image"},
        lambda *_: {"detections": [{"class_name": "helmet", "confidence": 0.91}]},
        lambda *_: {"status": "completed", "person_assessments": []},
    )
    assert result["visual_evidence"]["detected_class_summary"] == {"helmet": 1}
    assert "insufficient evidence" in result["visual_evidence"]["interpretation"]
    assert "no_gloves" not in result["visual_evidence"]["detected_class_summary"]


def test_query_analysis_classifies_document_visual_and_combined_intents():
    document_state = _understand({"query": "What PPE is mandatory?", "image_path": None})
    visual_state = _understand({"query": "How many people are visible?", "image_path": "/tmp/frame.jpg"})
    multimodal_state = _understand({"query": "What policy applies to this zone?", "image_path": "/tmp/frame.jpg"})
    assert document_state["workflow"] == "documents_only"
    assert document_state["query_intent"] == "document_question"
    assert _route_after_understanding(document_state) == ["document_retrieval"]
    assert visual_state["workflow"] == "visual_only"
    assert _route_after_understanding(visual_state) == ["visual_detection"]
    assert multimodal_state["workflow"] == "image_and_documents"
    assert _route_after_understanding(multimodal_state) == ["visual_detection", "document_retrieval"]


def test_retrieval_forwards_user_repository_category_and_query():
    captured = {}
    result = _retrieve(
        {"query": "What PPE is required?", "owner_uid": "u1", "repository_id": "r1",
         "category": "SOPs", "top_k": 3},
        lambda query: captured.setdefault("query", query) or [0.1],
        lambda vector, **filters: captured.update(filters) or [],
    )
    assert captured["owner_uid"] == "u1"
    assert captured["repository_id"] == "r1"
    assert captured["category"] == "SOPs"
    assert captured["top_k"] == 3
    assert captured["query_text"] == "What PPE is required?"
    assert result["hits"] == []


def test_retrieval_honors_requested_passage_count_and_normalizes_milestone_query():
    captured = {}
    _retrieve(
        {"query": "what was milestone3 about", "top_k": 5, "owner_uid": "owner"},
        lambda _query: [0.1],
        lambda _vector, **filters: captured.update(filters) or [],
    )
    assert captured["top_k"] == 5
    assert "milestone 3" in captured["query_text"].lower()


def test_evidence_fusion_preserves_citations_and_page_numbers():
    result = _fuse({"hits": [{"original_filename": "Safety.pdf", "page": 7,
                               "section_heading": "PPE", "text": "Wear a helmet."}]})
    assert result["sources"][0]["filename"] == "Safety.pdf"
    assert result["sources"][0]["page"] == 7
    assert "[S1] Safety.pdf, page 7" in result["context"]
    assert "Wear a helmet." in result["context"]


def test_missing_policy_evidence_does_not_call_llm_or_invent_answer():
    result = _answer(
        {"query": "What is the procedure?", "sources": [], "context": "No evidence"},
        lambda *_: (_ for _ in ()).throw(AssertionError("LLM should not run without sources")),
        lambda *_: (_ for _ in ()).throw(AssertionError("LLM should not run without sources")),
    )
    assert "do not provide enough evidence" in result["answer"]
    assert "do not provide enough information" in _validate({"answer": " "})["answer"]


def test_validation_recovers_a_directly_supported_uncited_claim_and_keeps_passage():
    retrieved = [{"citation": "S1", "filename": "Safety.pdf", "text": "Workers must wear a helmet."}]
    result = _validate({"answer": "Workers must wear a helmet.", "sources": retrieved,
                        "retrieved_sources": retrieved})
    assert result["answer"] == "Workers must wear a helmet [S1]."
    assert result["sources"] == retrieved
    assert result["retrieved_sources"] == retrieved
    assert result["validation"]["retrieved_source_count"] == 1
    assert result["validation"]["grounding_status"] == "grounded"
    assert result["validation"]["question_addressed"] is True


def test_validation_does_not_hide_passage_when_answer_claim_is_unsupported():
    retrieved = [{"citation": "S1", "filename": "Safety.pdf", "text": "Workers must wear a helmet."}]
    result = _validate({"answer": "Steel boots are required for all visitors [S1].", "sources": retrieved,
                        "retrieved_sources": retrieved})
    assert result["sources"] == []
    assert result["retrieved_sources"] == retrieved
    assert result["validation"]["grounding_status"] == "retrieved_but_no_cited_claims"
    assert result["validation"]["question_addressed"] is True
    assert "could not be verified against them" in result["answer"]


@pytest.mark.parametrize(
    ("question", "passage"),
    [
        ("What PPE is required while welding?", "Wear a face shield when welding; helmets are required in the fabrication area."),
        ("How do I isolate the machine before maintenance?", "Stop the machine, isolate all energy sources, apply a personal lock and tag, then verify zero energy."),
    ],
)
def test_ppe_and_machine_isolation_questions_reach_answerer_with_cited_evidence(question, passage):
    captured = {}

    def answerer(query, context):
        captured["query"] = query
        captured["context"] = context
        return "The documents do not provide enough information to answer that precisely."

    result = _answer(
        {"query": question, "sources": [{"citation": "S1", "filename": "Safety Manual.pdf", "page": 4}],
         "context": f"[S1] Safety Manual.pdf, page 4\n{passage}"},
        answerer,
        lambda *_: "Not used for document-only questions.",
    )
    assert captured["query"] == question
    assert passage in captured["context"]
    assert "do not provide enough information" in result["answer"]


@pytest.mark.skipif(__import__("importlib").util.find_spec("langgraph") is None, reason="langgraph dependency is not installed")
def test_langgraph_routes_document_only_without_visual_inspection():
    called = []

    def inspect(_):
        called.append("visual")
        return {}

    def retrieve(state):
        called.append("retrieve")
        return {"hits": []}

    def fuse(_):
        called.append("fuse")
        return {"sources": [], "context": "No evidence"}

    def answer(_):
        called.append("answer")
        return {"answer": "Unavailable"}

    def validate(state):
        called.append("validate")
        return {"validation": {"status": "completed"}, "execution": ["workflow_output"]}

    graph = build_safety_workflow(services={"inspect": inspect, "retrieve": retrieve,
                                             "fuse": fuse, "answer": answer, "validate": validate})
    result = graph.invoke({"query": "What is the procedure?", "image_path": None})
    assert called == ["retrieve", "fuse", "answer", "validate"]
    assert result["workflow"] == "documents_only"


@pytest.mark.skipif(__import__("importlib").util.find_spec("langgraph") is None, reason="langgraph dependency is not installed")
def test_langgraph_routes_image_question_skips_document_retrieval():
    called = []

    def inspect(_):
        called.append("visual")
        return {"visual_evidence": {"detections": []}}

    def retrieve(_):
        called.append("retrieve")
        return {"hits": []}

    def fuse(_):
        called.append("fuse")
        return {"sources": [], "context": "No evidence"}

    def answer(_):
        called.append("answer")
        return {"answer": "Unavailable"}

    def validate(_):
        called.append("validate")
        return {"validation": {"status": "completed"}, "execution": []}

    graph = build_safety_workflow(services={"inspect": inspect, "retrieve": retrieve,
                                             "fuse": fuse, "answer": answer, "validate": validate})
    result = graph.invoke({"query": "Is PPE visible?", "image_path": "/tmp/image.jpg"})
    assert called == ["visual", "answer", "validate"]
    assert result["workflow"] == "visual_only"


@pytest.mark.skipif(__import__("importlib").util.find_spec("langgraph") is None, reason="langgraph dependency is not installed")
def test_langgraph_fans_out_visual_and_document_evidence_before_fusion():
    called = []

    def inspect(_):
        called.append("visual")
        return {"visual_evidence": {"detections": []}, "executed_nodes": {"visual_detection"}}

    def retrieve(_):
        called.append("retrieve")
        return {"hits": [{"chunk_id": "p1", "text": "PPE policy passage."}], "executed_nodes": {"document_retrieval"}}

    def fuse(state):
        assert state.get("visual_evidence")
        assert state.get("hits")
        called.append("fuse")
        return {"sources": [], "retrieved_sources": [], "context": "evidence", "executed_nodes": {"evidence_fusion"}}

    def answer(_):
        called.append("answer")
        return {"answer": "Analysis", "generation_status": "completed", "executed_nodes": {"answer_generation"}}

    def validate(state):
        called.append("validate")
        return {"validation": {"status": "completed"}, "executed_nodes": {"answer_validation"}}

    graph = build_safety_workflow(services={"inspect": inspect, "retrieve": retrieve,
                                             "fuse": fuse, "answer": answer, "validate": validate})
    result = graph.invoke({"query": "What policy applies to this zone?", "image_path": "/tmp/image.jpg"})
    assert called.count("visual") == called.count("retrieve") == 1
    assert called.index("fuse") > called.index("visual")
    assert called.index("fuse") > called.index("retrieve")
    assert called[-2:] == ["answer", "validate"]
    assert result["query_intent"] == "image_and_policy"
    assert "evidence_fusion" in result["execution"]
