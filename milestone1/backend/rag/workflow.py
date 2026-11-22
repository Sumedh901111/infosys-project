"""LangGraph orchestration for the unified, authenticated multimodal assistant."""
from __future__ import annotations

import logging
import operator
import re
from pathlib import Path
from typing import Annotated, Callable, TypedDict

from backend.rag.citations import validate_grounded_answer

logger = logging.getLogger(__name__)


class SafetyWorkflowState(TypedDict, total=False):
    query: str
    query_intent: str
    image_path: str | None
    original_filename: str | None
    stored_filename: str | None
    size_bytes: int | None
    media_type: str | None
    owner_uid: str | None
    repository_id: str | None
    category: str | None
    zone: str | None
    top_k: int
    workflow: str
    needs_visual: bool
    needs_documents: bool
    detections: list[dict]
    safety_assessment: dict
    visual_evidence: dict
    annotated_filename: str | None
    analysis_id: str | None
    hits: list[dict]
    sources: list[dict]
    retrieved_sources: list[dict]
    context: str
    answer: str
    generation_status: str
    generation_error: str
    prompt_source_ids: list[str]
    validation: dict
    executed_nodes: Annotated[set[str], operator.or_]
    execution: list[str]
    error: str


_POLICY_INTENT = re.compile(
    r"\b(policy|policies|mandatory|required|requirement|requirements|according to|"
    r"standard|regulation|procedure|manual|document|compliance|compliant|"
    r"rule|rules|zone|location|should|must|what should|what must)\b",
    re.I,
)


def build_safety_workflow(*, services: dict[str, Callable] | None = None):
    """Build and compile the actual conditional LangGraph used by the API."""
    from langgraph.graph import END, START, StateGraph

    from backend.documind.embeddings import embed_query
    from backend.documind.vector_store import search as vector_search
    from backend.rag.generator import generate_answer, generate_visual_policy_answer
    from backend.services.detector import run_ppe_inference
    from backend.services.safety_rules import evaluate_safety

    adapters = {
        "inspect": lambda state: _inspect(state, run_ppe_inference, evaluate_safety),
        "retrieve": lambda state: _retrieve(state, embed_query, vector_search),
        "fuse": _fuse,
        "answer": lambda state: _answer(state, generate_answer, generate_visual_policy_answer),
        "validate": _validate,
    }
    if services:
        adapters.update(services)

    graph = StateGraph(SafetyWorkflowState)
    graph.add_node("query_analysis", _understand)
    graph.add_node("visual_detection", adapters["inspect"])
    graph.add_node("document_retrieval", adapters["retrieve"])
    graph.add_node("visual_only_path", _mark_path("visual_only_path"))
    graph.add_node("document_only_path", _mark_path("document_only_path"))
    graph.add_node("visual_branch_complete", _mark_path("visual_branch_complete"))
    graph.add_node("document_branch_complete", _mark_path("document_branch_complete"))
    graph.add_node("evidence_fusion", adapters["fuse"])
    graph.add_node("answer_generation", adapters["answer"])
    graph.add_node("answer_validation", adapters["validate"])
    graph.add_node("final_response", _final_response)

    graph.add_edge(START, "query_analysis")
    graph.add_conditional_edges("query_analysis", _route_after_understanding)
    graph.add_conditional_edges("visual_detection", _route_after_visual)
    graph.add_conditional_edges("document_retrieval", _route_after_retrieval)
    graph.add_edge("visual_only_path", "answer_generation")
    graph.add_edge("document_only_path", "evidence_fusion")
    graph.add_edge(["visual_branch_complete", "document_branch_complete"], "evidence_fusion")
    graph.add_edge("evidence_fusion", "answer_generation")
    graph.add_edge("answer_generation", "answer_validation")
    graph.add_edge("answer_validation", "final_response")
    graph.add_edge("final_response", END)
    return graph.compile()


def _mark_path(name: str):
    def mark(_state: SafetyWorkflowState) -> dict:
        nodes = {name}
        if name == "visual_only_path":
            nodes.add("evidence_fusion")
        return {"executed_nodes": nodes}
    return mark


def _understand(state: SafetyWorkflowState) -> dict:
    question = (state.get("query") or "").strip()
    has_image = bool(state.get("image_path"))
    policy_intent = bool(_POLICY_INTENT.search(question)) or bool(state.get("zone"))
    if has_image and policy_intent:
        intent, workflow = "image_and_policy", "image_and_documents"
        needs_visual, needs_documents = True, True
    elif has_image:
        intent, workflow = "image_analysis", "visual_only"
        needs_visual, needs_documents = True, False
    else:
        intent, workflow = "document_question", "documents_only"
        needs_visual, needs_documents = False, True
    return {
        "query": question,
        "query_intent": intent,
        "workflow": workflow,
        "needs_visual": needs_visual,
        "needs_documents": needs_documents,
        "executed_nodes": {"query_analysis"},
    }


def _route_after_understanding(state: SafetyWorkflowState) -> list[str]:
    if state.get("query_intent") == "image_and_policy":
        # LangGraph fans out both independent evidence branches concurrently.
        return ["visual_detection", "document_retrieval"]
    if state.get("query_intent") == "image_analysis":
        return ["visual_detection"]
    return ["document_retrieval"]


def _route_after_visual(state: SafetyWorkflowState) -> str:
    return "visual_branch_complete" if state.get("query_intent") == "image_and_policy" else "visual_only_path"


def _route_after_retrieval(state: SafetyWorkflowState) -> str:
    return "document_branch_complete" if state.get("query_intent") == "image_and_policy" else "document_only_path"


# Backwards-compatible helper name used by earlier workflow tests.
route_after_understanding = _route_after_understanding


def _inspect(state, infer, assess) -> dict:
    from backend.services.visual_summary import build_visual_summary

    result = infer(state["image_path"], state.get("media_type") or "image")
    detections = result.get("detections", [])
    try:
        assessment = assess(detections, state.get("media_type") or "image")
    except Exception:
        logger.exception("Person-wise PPE assessment failed")
        assessment = {"status": "not_available", "message": "Safety assessment is unavailable."}
    counts: dict[str, int] = {}
    for item in detections:
        label = str(item.get("class_name", "unknown"))
        counts[label] = counts.get(label, 0) + 1
    evidence = {
        "detections": detections,
        "detected_class_summary": counts,
        "safety_assessment": assessment,
        "visual_summary": build_visual_summary(state.get("query", ""), detections, assessment),
        "user_supplied_zone": state.get("zone") or "Not specified",
        "zone_note": "Workplace zone is user supplied and is not inferred from the image.",
        "interpretation": "An undetected positive PPE class is insufficient evidence of absence. Only explicit negative detections can support missing-PPE findings.",
    }
    return {
        "detections": detections,
        "safety_assessment": assessment,
        "visual_evidence": evidence,
        "annotated_filename": result.get("annotated_filename"),
        "executed_nodes": {"visual_detection"},
    }


def _retrieve(state, embed, search) -> dict:
    query = re.sub(r"\bmilestone\s*(\d+)\b", r"milestone \1", state["query"], flags=re.I)
    visual = state.get("visual_evidence") or {}
    summary = visual.get("detected_class_summary", {})
    retrieval_query = query
    if summary:
        retrieval_query += " Visual PPE evidence: " + ", ".join(f"{key} {value}" for key, value in summary.items())
    source_type = _requested_source_type(query)
    hits = search(
        embed(retrieval_query), top_k=min(max(state.get("top_k", 5), 1), 10), owner_uid=state.get("owner_uid"),
        repository_id=state.get("repository_id"), category=state.get("category"),
        source_type=source_type, query_text=retrieval_query,
    )
    logger.info("Safety Assistant retrieval complete: intent=%s returned_chunks=%d", state.get("query_intent"), len(hits))
    for hit in hits:
        logger.debug(
            "Safety Assistant retrieved context: included_in_context=true source=%s page=%s section=%s "
            "similarity=%s relevance=%s text=%s",
            hit.get("source") or hit.get("original_filename"), hit.get("page"),
            hit.get("section_heading") or hit.get("section"), hit.get("similarity"),
            hit.get("relevance_score"), hit.get("text", ""),
        )
    if not hits:
        logger.warning("Safety Assistant retrieval returned zero chunks for intent=%s", state.get("query_intent"))
    return {"hits": hits, "executed_nodes": {"document_retrieval"}}


def _requested_source_type(query: str) -> str | None:
    lowered = query.casefold()
    if re.search(r"\b(inspection report|audit report|inspection finding|audit finding|historical finding)\b", lowered):
        return "inspection_report"
    if re.search(r"\b(generated ai analysis|vigilantai report|my analysis report|analysis pdf)\b", lowered):
        return "generated_analysis"
    if _POLICY_INTENT.search(query):
        return "authoritative_safety"
    return None


def _fuse(state) -> dict:
    hits = state.get("hits", [])
    from backend.documind.semantic_search import classify_zone_relevance

    zone_relevance = classify_zone_relevance(state.get("zone"), hits)
    evaluated = {item.get("chunk_id"): item for item in zone_relevance.get("sources_evaluated", [])}
    sources, sections = [], []
    for index, hit in enumerate(hits, 1):
        source_id = f"S{index}"
        filename = hit.get("source") or hit.get("original_filename") or hit.get("filename")
        if not filename or str(filename).strip() in ("", "None", "undefined", "****"):
            filename = "Policy Document"

        raw_title = hit.get("title") or hit.get("document_title") or Path(filename).stem
        if not raw_title or str(raw_title).strip() in ("", "None", "undefined", "****"):
            title = Path(filename).stem if filename != "Policy Document" else f"Safety Policy {index}"
        else:
            title = str(raw_title).strip()

        page = hit.get("page")
        if page in ("", "None"):
            page = None
        location = filename
        if page is not None:
            location += f", page {page}"
        elif (hit.get("file_type") or "").upper() == "DOCX":
            location += ", page unavailable for DOCX"
        section_heading = hit.get("section_heading") or ""
        if section_heading and str(section_heading).strip() not in ("", "None", "undefined", "****"):
            location += f", section {section_heading}"
        else:
            section_heading = ""
        chunk_index = hit.get("chunk_index")
        if chunk_index is not None:
            location += f", chunk {chunk_index}"
        evaluation = evaluated.get(hit.get("chunk_id"), {})
        zone_class = evaluation.get("zone_relevance", "zone_not_specified")
        if zone_class == "exact_zone_match":
            zone_class = "zone_match"
        sections.append(f"[{source_id}] {location}\nZone relevance: {zone_class}\nPassage:\n{hit.get('text', '')}")
        sources.append({
            "citation": source_id, "source_id": source_id, "title": title, "filename": filename, "source": filename,
            "file_type": hit.get("file_type") or "", "page": page,
            "section": hit.get("section") or "", "subsection": hit.get("subsection") or "",
            "section_heading": section_heading, "chunk_index": chunk_index, "chunk_id": hit.get("chunk_id"),
            "repository_id": hit.get("repository_id") or "", "category": hit.get("category") or "",
            "similarity": hit.get("similarity"), "text": hit.get("text", ""),
            "zone_relevance": zone_class, "detected_zones": evaluation.get("detected_zones", []),
        })
    context = "\n\n".join(sections) if sections else (
        "No relevant policy evidence was retrieved. State clearly that the uploaded documents do not provide enough information."
    )
    visual_evidence = None
    if state.get("visual_evidence"):
        visual_evidence = dict(state["visual_evidence"])
        visual_evidence["zone_evaluation"] = zone_relevance
        visual_evidence["zone_policy_relevance"] = zone_relevance["classification"]
        visual_evidence["zone_relevance_summary"] = zone_relevance["summary"]
    return {
        "context": context, "sources": sources, "retrieved_sources": sources,
        "visual_evidence": visual_evidence, "zone_relevance": zone_relevance,
        "executed_nodes": {"evidence_fusion"},
    }


def _answer(state, doc_generator, multimodal_generator) -> dict:
    try:
        if state.get("image_path"):
            answer = multimodal_generator(
                state["query"], state.get("visual_evidence") or {},
                state.get("context") or "No policy documents were requested or retrieved. Answer only from the visual evidence and state policy limits.",
            )
        elif state.get("sources"):
            answer = doc_generator(state["query"], state["context"])
        else:
            answer = "The indexed documents do not provide enough evidence to answer this question."
    except Exception as error:
        from backend.rag.generator import GroqGenerationError

        if not isinstance(error, GroqGenerationError):
            raise
        logger.warning("Safety Assistant generation unavailable status=%s", error.status_code)
        return {
            "answer": "", "generation_status": "failed", "generation_error": str(error),
            "executed_nodes": {"answer_generation"},
        }
    if not isinstance(answer, str) or not answer.strip():
        raise RuntimeError("The answer model returned empty content.")
    return {
        "answer": answer.strip(), "generation_status": "completed",
        "prompt_source_ids": list(getattr(answer, "source_ids", [])),
        "executed_nodes": {"answer_generation"},
    }


def _validate(state) -> dict:
    retrieved_sources = state.get("retrieved_sources", state.get("sources", []))
    if state.get("generation_status") == "failed":
        return {
            "answer": "", "sources": [], "retrieved_sources": retrieved_sources,
            "generation_status": "failed", "generation_error": state.get("generation_error"),
            "validation": {
                "status": "generation_failed", "question_addressed": False,
                "source_count": 0, "retrieved_source_count": len(retrieved_sources),
                "grounding_status": "answer_unavailable",
                "visual_evidence_included": bool(state.get("visual_evidence")),
                "cited_source_ids": [], "invalid_citations_removed": [],
                "unsupported_claims_removed": 0,
            },
            "executed_nodes": {"answer_validation"},
        }
    prompt_source_ids = state.get("prompt_source_ids")
    validation_sources = (
        [source for source in retrieved_sources
         if str(source.get("citation") or source.get("source_id")) in set(prompt_source_ids)]
        if prompt_source_ids is not None else retrieved_sources
    )
    checked = validate_grounded_answer(
        state.get("answer") or "", validation_sources,
        visual_evidence=state.get("visual_evidence"),
    )
    visual_summary = (state.get("visual_evidence") or {}).get("visual_summary") or {}
    deterministic_direct = visual_summary.get("direct_answer")
    if deterministic_direct:
        answer_without_model_direct = re.sub(
            r"(?ims)^\s*#{1,4}\s*(?:\d+[.)]\s*)?direct answer\s*\n.*?(?=^\s*#{1,4}\s+|\Z)",
            "", checked["answer"], count=1,
        ).strip()
        checked["answer"] = (
            f"### 1. Direct Answer\n{deterministic_direct}"
            + (f"\n\n{answer_without_model_direct}" if answer_without_model_direct else "")
        )
    abstained = bool(re.search(
        r"\b(?:not enough evidence|do not provide enough|cannot verify|could not be verified|"
        r"insufficient (?:information|evidence)|unavailable)\b",
        checked["answer"], re.I,
    ))
    question_addressed = bool(
        deterministic_direct or checked["cited_source_ids"]
        or checked.get("visual_supported_claims") or abstained
    )
    if not question_addressed:
        checked["answer"] = "The available evidence could not verify a direct answer to this question. Review the retrieved passages below."
    logger.info(
        "Safety Assistant answer validation: retrieved_sources=%d cited_sources=%d unsupported_claims_removed=%d invalid_citations_removed=%d",
        len(retrieved_sources), len(checked["sources"]), checked["unsupported_claims_removed"],
        len(checked["invalid_citations_removed"]),
    )
    grounding = (
        "grounded" if checked["sources"] else
        "retrieved_but_no_cited_claims" if retrieved_sources else
        "visual_only" if state.get("visual_evidence") else "no_retrieved_evidence"
    )
    return {
        "answer": checked["answer"], "sources": checked["sources"],
        "retrieved_sources": retrieved_sources,
        "validation": {
            "status": "completed" if question_addressed else "insufficient", "question_addressed": question_addressed,
            "source_count": len(checked["sources"]),
            "retrieved_source_count": len(retrieved_sources), "grounding_status": grounding,
            "visual_evidence_included": bool(state.get("visual_evidence")),
            "cited_source_ids": checked["cited_source_ids"],
            "invalid_citations_removed": checked["invalid_citations_removed"],
            "unsupported_claims_removed": checked["unsupported_claims_removed"],
        },
        "executed_nodes": {"answer_validation"},
    }


_STEP_ORDER = (
    "query_analysis", "visual_detection", "document_retrieval", "evidence_fusion",
    "answer_generation", "answer_validation", "final_response",
)


def _final_response(state) -> dict:
    executed = set(state.get("executed_nodes", set())) | {"final_response"}
    steps = [step for step in _STEP_ORDER if step in executed]
    return {"execution": steps, "executed_nodes": {"final_response"}}
