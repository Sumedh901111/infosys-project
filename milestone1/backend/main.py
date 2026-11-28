
from pathlib import Path
from datetime import date, datetime, timezone
import os
import mimetypes
import json
import logging
import re
from contextlib import asynccontextmanager
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.database import (
    analytics_summary,
    count_analyses,
    create_analysis,
    create_repository,
    delete_document_record,
    delete_repository,
    get_analysis,
    get_document_record,
    get_repository,
    get_violation_detail,
    get_violation_history,
    initialize_database,
    list_analyses,
    record_assessment_review,
    list_document_records,
    list_repositories,
    list_violations,
    ownership_schema_ready,
    query_violations,
    register_media_upload,
    update_document_extraction_state,
    update_document_indexed,
    update_document_index_state,
    update_violation_status,
    violation_monitoring_metrics,
)
from backend.services.violation_report_service import (
    generate_violations_csv_report,
    generate_violations_pdf_report,
    generate_violations_xlsx_report,
)
from backend.config import DOCUMENT_UPLOAD_DIR, MEDIA_UPLOAD_DIR, PROJECT_DIR
from backend.auth import get_current_user, is_auth_enabled
from backend.documind.config import EXTRACTED_DIR, VECTOR_STORE_DIR, ensure_document_directories
from backend.documind.document_upload import save_uploaded_document, validate_stored_document
from backend.documind.vector_store import (
    get_document_chunks,
    indexed_doc_ids,
    init_vector_store,
    is_document_indexed,
    is_ready,
    remove_document,
    search as vector_search,
    total_chunks,
    activate_collection,
    active_collection_name,
    create_shadow_collection,
    use_collection,
)
from backend.repositories import CATEGORY_DESCRIPTIONS, DOCUMENT_CATEGORIES, normalize_category
from backend.services.detector import (
    ANNOTATED_DIR,
    DetectorBusyError,
    DetectorError,
    detector_status,
    run_ppe_inference,
)
from backend.services.file_validation import save_validated_upload
from backend.services.workplace_zone import normalize_workplace_zone
from backend.services.safety_rules import (
    SafetyRuleConfigurationError,
    evaluate_safety,
    load_rule_config,
)
from backend.services.visual_summary import build_visual_summary

# Keep the web/API process small for constrained Render instances. These adapters
# preserve the route-level functions (and test seams) while loading optional AI,
# document, and PDF stacks only when the corresponding feature is requested.
MODEL_NAME = "openai/gpt-oss-20b"


def generate_answer(*args, **kwargs):
    from backend.rag.generator import generate_answer as implementation

    return implementation(*args, **kwargs)


def generate_visual_policy_answer(*args, **kwargs):
    from backend.rag.generator import generate_visual_policy_answer as implementation

    return implementation(*args, **kwargs)


def _clean_workplace_zone(value: str | None) -> str | None:
    try:
        return normalize_workplace_zone(value)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def _validate_violation_filters(
    *, status: str | None = None, item: str | None = None, severity: str | None = None,
    start_date: str | None = None, end_date: str | None = None,
    sort_by: str | None = None, sort_order: str | None = None,
) -> None:
    if any(value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (start_date, end_date)):
        raise HTTPException(status_code=400, detail="Dates must be valid YYYY-MM-DD values.")
    try:
        parsed_start = date.fromisoformat(start_date) if start_date else None
        parsed_end = date.fromisoformat(end_date) if end_date else None
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Dates must be valid YYYY-MM-DD values.") from error
    if parsed_start and parsed_end and parsed_start > parsed_end:
        raise HTTPException(status_code=400, detail="From date must be on or before To date.")
    allowed_statuses = {"pending", "reviewed", "resolved"}
    if status and status.casefold() not in {"all", ""}:
        requested = {part.strip().casefold() for part in status.split(",") if part.strip()}
        if not requested or not requested.issubset(allowed_statuses):
            raise HTTPException(status_code=400, detail="Unsupported violation resolution status.")
    if item and item.casefold() not in {"all", "helmet", "vest", "gloves", "goggles", "boots"}:
        raise HTTPException(status_code=400, detail="Unsupported PPE violation category.")
    if severity and severity.casefold() not in {"all", "critical", "high", "medium", "low"}:
        raise HTTPException(status_code=400, detail="Unsupported violation severity.")
    if sort_by and sort_by.casefold() not in {"created_at", "date", "item", "zone", "status", "severity"}:
        raise HTTPException(status_code=400, detail="Unsupported violation sort field.")
    if sort_order and sort_order.casefold() not in {"asc", "desc"}:
        raise HTTPException(status_code=400, detail="Sort order must be asc or desc.")


def build_safety_workflow(*args, **kwargs):
    from backend.rag.workflow import build_safety_workflow as implementation

    return implementation(*args, **kwargs)


def embed_query(*args, **kwargs):
    from backend.documind.embeddings import embed_query as implementation

    return implementation(*args, **kwargs)


def get_model_name(*args, **kwargs):
    from backend.documind.embeddings import get_model_name as implementation

    return implementation(*args, **kwargs)


def extract_document_text(*args, **kwargs):
    from backend.documind.extraction import extract_document_text as implementation

    return implementation(*args, **kwargs)


def persist_extracted_document(*args, **kwargs):
    from backend.documind.extraction import persist_extracted_document as implementation

    return implementation(*args, **kwargs)


def extracted_json_path(*args, **kwargs):
    from backend.documind.indexing import extracted_json_path as implementation

    return implementation(*args, **kwargs)


def index_extracted_document(*args, **kwargs):
    from backend.documind.indexing import index_extracted_document as implementation

    return implementation(*args, **kwargs)


def keyword_search_documents(*args, **kwargs):
    from backend.documind.semantic_search import keyword_search_documents as implementation

    return implementation(*args, **kwargs)


def generate_analysis_pdf(*args, **kwargs):
    from backend.services.report_generator import generate_analysis_pdf as implementation

    return implementation(*args, **kwargs)


def generate_workplace_summary_pdf(*args, **kwargs):
    from backend.services.summary_report_generator import generate_workplace_summary_pdf as implementation

    return implementation(*args, **kwargs)

_production_mode = os.environ.get("VIGILANTAI_ENV", "development").strip().casefold() == "production"


@asynccontextmanager
async def lifespan(_app):
    try:
        initialize_database()
        ensure_document_directories()
        logger.info("Document intelligence storage is ready; vector index will open on first document request.")
    except Exception:
        logger.exception("Document intelligence storage initialization failed.")
    yield


app = FastAPI(
    title="VigilantAI Workplace Safety",
    docs_url=None if _production_mode else "/docs",
    redoc_url=None if _production_mode else "/redoc",
    openapi_url=None if _production_mode else "/openapi.json",
    lifespan=lifespan,
)

_OPENAPI_PUBLIC_PATHS = {"/api/health", "/api/health/live", "/api/health/ready", "/health", "/api/auth/status"}
_OPENAPI_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
    )
    schema.setdefault("components", {}).setdefault("securitySchemes", {})[
        "FirebaseBearer"
    ] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "Paste a Firebase ID token; Swagger UI adds the Bearer prefix.",
    }

    for path, path_item in schema.get("paths", {}).items():
        protected = (
            path.startswith("/api/") and path not in _OPENAPI_PUBLIC_PATHS
        ) or path == "/upload"
        if not protected:
            continue
        for method, operation in path_item.items():
            if method.lower() in _OPENAPI_HTTP_METHODS:
                operation["security"] = [{"FirebaseBearer": []}]

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi

BASE_DIR = PROJECT_DIR
FRONTEND_DIR = BASE_DIR / "frontend"
UPLOAD_DIR = MEDIA_UPLOAD_DIR
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ensure_document_directories()
initialize_database()
logger = logging.getLogger(__name__)


def ensure_vector_store_ready() -> None:
    if not is_ready():
        try:
            init_vector_store(VECTOR_STORE_DIR)
        except Exception as error:
            logger.exception("The persistent knowledge index could not be opened.")
            raise HTTPException(
                status_code=503,
                detail="Document knowledge services are temporarily unavailable.",
            ) from error


def document_upload_directory() -> Path:
    """Honor a legacy patched media root while supporting a separate document path."""
    return DOCUMENT_UPLOAD_DIR if UPLOAD_DIR == MEDIA_UPLOAD_DIR else UPLOAD_DIR / "documents"


class SemanticSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=50)
    mode: Literal["semantic", "keyword"] = "semantic"
    repository_id: str | None = None
    category: str | None = None
    source_type: Literal["authoritative_safety", "inspection_report", "generated_analysis", "general_document"] | None = None

class RAGAskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=10)
    repository_id: str | None = None
    category: str | None = None


class RepositoryCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class RebuildIndexRequest(BaseModel):
    confirmed: bool


class RollbackIndexRequest(BaseModel):
    confirmed: bool
    collection_name: str = Field(..., min_length=1, max_length=64)


class ViolationResolutionUpdate(BaseModel):
    status: Literal["pending", "reviewed", "resolved"]
    remarks: str | None = Field(default=None, max_length=1000)
    corrective_action: str | None = Field(default=None, max_length=1000)


class AssessmentReviewUpdate(BaseModel):
    decision: Literal["needs_review", "confirmed_violation", "no_violation"]
    notes: str = Field(..., min_length=1, max_length=2000)
    person_id: str | None = Field(default=None, max_length=100)
    item: Literal["helmet", "vest", "gloves", "boots", "goggles"] | None = None
    findings: list[dict[str, str]] | None = Field(default=None, max_length=25)
    verified_present: list[dict[str, str]] | None = Field(default=None, max_length=250)


@app.middleware("http")
async def prevent_frontend_cache(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path in {
        "/",
        "/login",
        "/login.html",
        "/upload",
        "/workflow",
        "/results",
        "/analytics",
        "/analysis-detail",
        "/documents",
        "/knowledge",
        "/visual-policy",
        "/visual-policy.html",
        "/safety-assistant",
        "/safety-assistant.html",
        "/style.css",
        "/app.js",
    } or path.startswith("/analysis/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.middleware("http")
async def require_api_authentication(request: Request, call_next):
    path = request.url.path
    public_api_paths = {"/api/health", "/api/health/live", "/api/health/ready", "/api/auth/status", "/api/auth/verify"}
    protected_api = path.startswith("/api/") and path not in public_api_paths
    protected_upload_alias = path == "/upload" and request.method != "GET"
    if protected_api or protected_upload_alias:
        try:
            request.state.user = get_current_user(request)
        except HTTPException as error:
            return JSONResponse(
                status_code=error.status_code,
                content={"detail": error.detail},
            )
        if not ownership_schema_ready():
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "Ownership migration is pending. Back up the project data before enabling private API access."
                },
            )
    return await call_next(request)


def user_owner_scope(user: dict) -> str | None:
    return None if user.get("role") == "admin" else user["uid"]


def require_owned_analysis(analysis_id: str, user: dict) -> dict:
    record = get_analysis(analysis_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")
    if user.get("role") != "admin" and record.get("owner_uid") != user["uid"]:
        raise HTTPException(status_code=403, detail="You do not have access to this analysis.")
    return record


def require_owned_document(stored_name: str, user: dict):
    record = get_document_record(stored_name)
    if not record:
        raise HTTPException(status_code=404, detail="Uploaded document not found.")
    if user.get("role") != "admin" and record.get("owner_uid") != user["uid"]:
        raise HTTPException(status_code=403, detail="You do not have access to this document.")
    return validate_stored_document(stored_name), record


@app.get("/api/health")
@app.get("/health")
def health():
    return {
        "status": "ok",
        "message": "VigilantAI API is running",
        "detection": detector_status(),
    }


@app.get("/api/health/live")
def health_live():
    """Fast process liveness check that does not initialize YOLO or external services."""
    return {"status": "ok", "message": "VigilantAI API process is responding"}


@app.get("/api/health/ready")
def health_ready():
    """Report whether configured production dependencies can serve requests."""
    checks = {
        "database": ownership_schema_ready(),
        "authentication": is_auth_enabled(),
        "firebase_web_config": all(os.environ.get(name, "").strip() for name in (
            "FIREBASE_WEB_API_KEY", "FIREBASE_AUTH_DOMAIN", "FIREBASE_PROJECT_ID",
        )),
        "ppe_model": bool(detector_status().get("available")),
        "vector_store": bool(is_ready()),
        "rag_provider": bool(os.environ.get("GROQ_API_KEY", "").strip()),
    }
    ready = all(checks.values())
    return JSONResponse(
        {"status": "ready" if ready else "not_ready", "checks": checks},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/auth/status")
def auth_status():
    return {
        "auth_required": True,
        "auth_enabled": is_auth_enabled(),
        "ownership_ready": ownership_schema_ready(),
    }


@app.post("/api/auth/verify")
def auth_verify(request: Request):
    user = get_current_user(request)
    return user


@app.post("/upload")
@app.post("/api/upload")
async def upload_file(request: Request, file: UploadFile = File(...), zone: str | None = Form(None)):
    clean_zone = _clean_workplace_zone(zone)
    saved = await save_validated_upload(file)
    register_media_upload(saved["filename"], request.state.user["uid"], clean_zone)
    return {
        "message": "File uploaded and validated. No AI analysis was performed.",
        "filename": saved["filename"],
        "media_type": saved["media_type"],
        "size_bytes": saved["size_bytes"],
    }


@app.post("/api/analyze")
async def analyze_media(request: Request, file: UploadFile = File(...), zone: str | None = Form(None)):
    clean_zone = _clean_workplace_zone(zone)
    saved = await save_validated_upload(file)
    user = request.state.user
    register_media_upload(saved["filename"], user["uid"], clean_zone)
    analysis_id = uuid4().hex
    try:
        inference = await run_in_threadpool(
            run_ppe_inference,
            saved["path"],
            saved["media_type"],
        )
    except DetectorBusyError as error:
        raise HTTPException(status_code=503, detail=str(error), headers={"Retry-After": "5"}) from error
    except DetectorError as error:
        record = create_analysis(
            {
                "analysis_id": analysis_id,
                "original_filename": saved["original_filename"],
                "stored_filename": saved["filename"],
                "media_type": saved["media_type"],
                "size_bytes": saved["size_bytes"],
                "status": "failed",
                "error": str(error),
                "owner_uid": user["uid"],
                "zone": clean_zone,
            }
        )
        return {
            "analysis_id": record["analysis_id"],
            "status": record["status"],
            "message": record["error"],
            "media_type": record["media_type"],
            "size_bytes": record["size_bytes"],
        }

    detections = inference["detections"]
    annotated_filename = inference["annotated_filename"]
    try:
        safety_assessment = evaluate_safety(detections, saved["media_type"])
    except SafetyRuleConfigurationError as error:
        safety_assessment = {
            "status": "failed",
            "rules_configured": False,
            "person_assessments": [],
            "violation_details": [],
            "message": str(error),
        }
    except Exception:
        logger.exception("Safety-rule evaluation failed for a completed inference")
        safety_assessment = {
            "status": "failed",
            "rules_configured": False,
            "person_assessments": [],
            "violation_details": [],
            "message": "Safety-rule evaluation failed. The saved model inference remains available.",
        }
    if inference.get("video_summary"):
        safety_assessment["video_summary"] = inference["video_summary"]
    record = create_analysis(
        {
            "analysis_id": analysis_id,
            "original_filename": saved["original_filename"],
            "stored_filename": saved["filename"],
            "media_type": saved["media_type"],
            "size_bytes": saved["size_bytes"],
            "status": "completed",
            "detections": detections,
            "annotated_filename": annotated_filename,
            "safety_assessment": safety_assessment,
            "owner_uid": user["uid"],
            "zone": clean_zone,
        }
    )
    return {
        "analysis_id": record["analysis_id"],
        "status": record["status"],
        "message": "PPE inference completed successfully.",
        "media_type": record["media_type"],
        "size_bytes": record["size_bytes"],
        "detections": record["detections"],
        "safety_assessment": record["safety_assessment"],
        "annotated_url": (
            f"/api/results/{record['analysis_id']}/annotated"
            if record["annotated_filename"]
            else None
        ),
    }


DEFAULT_POLICY_QUESTION = "Analyze this workplace image for PPE compliance and safety policy adherence."


@app.post("/api/analyze-with-policy")
async def analyze_with_policy(
    request: Request,
    file: UploadFile = File(...),
    zone: str | None = Form(None),
    question: str | None = Form(None),
    top_k: int = Form(5),
    repository_id: str | None = Form(None),
    category: str | None = Form(None),
):
    if top_k < 1 or top_k > 10:
        raise HTTPException(status_code=400, detail="top_k must be between 1 and 10.")

    clean_zone = _clean_workplace_zone(zone)
    clean_repo_id = repository_id.strip() if repository_id and repository_id.strip() else None
    clean_category = None
    if category and category.strip():
        try:
            clean_category = normalize_category(category)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    question_text = question.strip() if question and question.strip() else DEFAULT_POLICY_QUESTION

    saved = await save_validated_upload(file)

    if saved.get("media_type") != "image":
        path = saved.get("path")
        if isinstance(path, Path):
            path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=400,
            detail="Video analysis is not supported for visual policy analysis. Please upload an image.",
        )

    user = request.state.user
    register_media_upload(saved["filename"], user["uid"], clean_zone)
    analysis_id = uuid4().hex

    try:
        inference = await run_in_threadpool(
            run_ppe_inference,
            saved["path"],
            saved["media_type"],
        )
    except DetectorBusyError as error:
        raise HTTPException(status_code=503, detail=str(error), headers={"Retry-After": "5"}) from error
    except DetectorError as error:
        create_analysis(
            {
                "analysis_id": analysis_id,
                "original_filename": saved["original_filename"],
                "stored_filename": saved["filename"],
                "media_type": saved["media_type"],
                "size_bytes": saved["size_bytes"],
                "status": "failed",
                "error": str(error),
                "owner_uid": user["uid"],
                "zone": clean_zone,
            }
        )
        raise HTTPException(
            status_code=500,
            detail=f"PPE detector inference failed: {error}",
        ) from error

    detections = inference.get("detections", [])
    annotated_filename = inference.get("annotated_filename")

    try:
        safety_assessment = evaluate_safety(detections, saved["media_type"])
    except SafetyRuleConfigurationError as error:
        safety_assessment = {
            "status": "failed",
            "rules_configured": False,
            "person_assessments": [],
            "violation_details": [],
            "message": str(error),
        }
    except Exception:
        logger.exception("Safety-rule evaluation failed for analyze-with-policy")
        safety_assessment = {
            "status": "failed",
            "rules_configured": False,
            "person_assessments": [],
            "violation_details": [],
            "message": "Safety-rule evaluation failed. The saved model inference remains available.",
        }
    if inference.get("video_summary"):
        safety_assessment["video_summary"] = inference["video_summary"]

    record = create_analysis(
        {
            "analysis_id": analysis_id,
            "original_filename": saved["original_filename"],
            "stored_filename": saved["filename"],
            "media_type": saved["media_type"],
            "size_bytes": saved["size_bytes"],
            "status": "completed",
            "detections": detections,
            "annotated_filename": annotated_filename,
            "safety_assessment": safety_assessment,
            "owner_uid": user["uid"],
            "zone": clean_zone,
        }
    )

    detected_class_counts: dict[str, int] = {}
    for det in detections:
        cname = det.get("class_name", "unknown")
        detected_class_counts[cname] = detected_class_counts.get(cname, 0) + 1

    visual_evidence = {
        "user_supplied_zone": clean_zone or "Not specified",
        "zone_note": "Workplace zone was manually supplied by the user, not detected by the model.",
        "detections_count": len(detections),
        "detected_class_summary": detected_class_counts,
        "detections": detections,
        "safety_assessment": {
            "status": safety_assessment.get("status"),
            "rules_configured": safety_assessment.get("rules_configured"),
            "score_label": safety_assessment.get("score_label", "Configured PPE Assessment Score"),
            "configured_required_items": safety_assessment.get("configured_required_items", safety_assessment.get("required_items", [])),
            "score_interpretation": safety_assessment.get(
                "score_interpretation",
                "A score of 100% indicates that all currently configured required PPE items had sufficient positive visual detections. It does not mean that every workplace or regulatory policy requirement was satisfied.",
            ),
            "message": safety_assessment.get("message"),
            "person_assessments": safety_assessment.get("person_assessments", []),
            "violation_details": safety_assessment.get("violation_details", []),
            "video_summary": safety_assessment.get("video_summary"),
        },
        "visual_summary": build_visual_summary(question_text, detections, safety_assessment),
        "evidence_interpretation_rules": [
            "Only explicit negative detections (e.g., no_helmet, no_goggles) support potential violations.",
            "Absence of positive PPE detection alone does not prove non-compliance; absence must be treated as insufficient evidence, never as a violation.",
            "Any numerical safety score represents the 'Configured PPE Assessment Score' evaluated exclusively against configured required PPE items, not overall workplace compliance.",
            "A score of 100% means all currently configured required items had sufficient positive visual evidence; it does NOT mean that every workplace or regulatory policy requirement was satisfied.",
            "Workplace zone was not inferred from image.",
        ],
    }

    violations = safety_assessment.get("violation_details", [])
    violation_items = sorted({v["item"] for v in violations if "item" in v})

    detected_ppe_items = sorted({
        d["class_name"]
        for d in detections
        if d.get("class_name") in {"helmet", "vest", "goggles", "gloves", "boots", "hardhat"}
    })

    if violation_items:
        retrieval_query = f"PPE safety policy requirements and violations for {', '.join(violation_items)}"
    elif detected_ppe_items:
        retrieval_query = f"PPE safety standards and compliance requirements for {', '.join(detected_ppe_items)}"
    else:
        retrieval_query = "Workplace PPE safety requirements and personal protective equipment policy"

    if clean_zone:
        retrieval_query += f" in {clean_zone}"

    if question and question.strip() and question.strip() != DEFAULT_POLICY_QUESTION:
        retrieval_query = f"{question.strip()} {retrieval_query}"

    ensure_vector_store_ready()
    owner_uid = user_owner_scope(request.state.user)

    hits = []
    if total_chunks(owner_uid=owner_uid) > 0:
        try:
            query_vector = await run_in_threadpool(embed_query, retrieval_query)
        except Exception as error:
            logger.exception("Query embedding failed for analyze-with-policy")
            raise HTTPException(
                status_code=500,
                detail=f"Failed to generate query embedding: {error}",
            ) from error

        try:
            hits = await run_in_threadpool(
                vector_search,
                query_vector,
                top_k=top_k,
                owner_uid=owner_uid,
                repository_id=clean_repo_id,
                category=clean_category,
            )
        except Exception as error:
            logger.exception("Vector search failed for analyze-with-policy")
            raise HTTPException(
                status_code=500,
                detail=f"Document retrieval failed: {error}",
            ) from error

    from backend.documind.semantic_search import classify_zone_relevance
    zone_relevance = classify_zone_relevance(clean_zone, hits)

    visual_evidence["zone_policy_relevance"] = zone_relevance["classification"]
    visual_evidence["zone_relevance_summary"] = zone_relevance["summary"]
    visual_evidence["zone_evaluation"] = {
        "classification": zone_relevance["classification"],
        "user_supplied_zone": clean_zone or "Not specified",
        "has_exact_match": zone_relevance["has_exact_match"],
        "has_mismatch": zone_relevance["has_mismatch"],
        "confirmed_sources": zone_relevance["confirmed_sources"],
        "unverified_sources": zone_relevance["unverified_sources"],
        "mismatched_sources": zone_relevance["mismatched_sources"],
        "summary": zone_relevance["summary"],
        "sources_evaluated": [
            {
                "chunk_id": item.get("chunk_id"),
                "classification": (
                    "zone_match"
                    if item.get("zone_relevance") == "exact_zone_match"
                    else item.get("zone_relevance", "zone_not_specified")
                ),
                "detected_zones": item.get("detected_zones", []),
            }
            for item in zone_relevance.get("sources_evaluated", [])
        ],
    }
    visual_evidence["evidence_interpretation_rules"].extend([
        f"Zone policy relevance classification is '{zone_relevance['classification']}'.",
        "Never claim a policy is applicable to the user-supplied zone when the retrieved evidence does not establish that connection.",
        "If classification is 'exact_zone_match', identify confirmed applicable policies and distinguish unverified policies.",
        "If classification is 'zone_not_specified', explicitly state that no zone-specific evidence exists and policy applicability to the supplied zone could not be verified.",
        "If classification is 'zone_mismatch', explicitly state that retrieved policies specify different zones and are not confirmed for the supplied zone.",
        "Do not invent zone names or infer zone equivalence.",
    ])

    sources = []
    if hits:
        context_parts = []
        eval_map = {
            e.get("chunk_id"): e
            for e in zone_relevance.get("sources_evaluated", [])
            if e.get("chunk_id")
        }
        for idx, hit in enumerate(hits):
            stored_name = hit.get("stored_name", "")
            filename = hit.get("original_filename") or hit.get("filename") or stored_name
            if (filename == stored_name or not filename) and stored_name:
                rec = get_document_record(stored_name, owner_uid=owner_uid)
                if rec and rec.get("original_filename"):
                    filename = rec["original_filename"]
            if not filename:
                filename = "Unknown document"

            page = hit.get("page")
            section_heading = hit.get("section_heading") or ""

            eval_item = eval_map.get(hit.get("chunk_id"))
            if not eval_item and idx < len(zone_relevance.get("sources_evaluated", [])):
                eval_item = zone_relevance["sources_evaluated"][idx]
            source_relevance = eval_item.get("zone_relevance", "zone_not_specified") if eval_item else "zone_not_specified"
            if source_relevance == "exact_zone_match":
                source_relevance = "zone_match"
            detected_zones = eval_item.get("detected_zones", []) if eval_item else []

            citation = f"S{idx + 1}"
            header = f"[{citation}] Source: {filename}"
            if page is not None and str(page).strip():
                header += f", Page: {page}"
            if section_heading:
                header += f", Section: {section_heading}"
            if hit.get("chunk_id"):
                header += f", Chunk ID: {hit['chunk_id']}"
            header += f", Zone Relevance: {source_relevance}"
            if detected_zones:
                header += f" (Zones mentioned: {', '.join(detected_zones)})"

            context_parts.append(f"{header}\nContent: {hit.get('text', '')}")
            sources.append({
                "chunk_id": hit.get("chunk_id"),
                "citation": citation,
                "filename": filename,
                "page": page,
                "section_heading": section_heading,
                "similarity": hit.get("similarity", 0),
                "text": hit.get("text", ""),
                "repository": hit.get("repository") or hit.get("repository_name"),
                "category": hit.get("category"),
                "chunk_index": hit.get("chunk_index"),
                "zone_relevance": source_relevance,
                "detected_zones": detected_zones,
            })
        zone_header = (
            f"ZONE RELEVANCE EVALUATION:\n"
            f"- User-Supplied Zone: {clean_zone or 'Not specified'}\n"
            f"- Relevance Classification: {zone_relevance['classification']}\n"
            f"- Evaluation Summary: {zone_relevance['summary']}\n\n"
        )
        context = zone_header + "\n\n".join(context_parts)
        visual_evidence["zone_evaluation"]["sources_evaluated"] = [
            {
                "chunk_id": source.get("chunk_id"),
                "filename": source["filename"],
                "page": source.get("page"),
                "section_heading": source.get("section_heading"),
                "classification": source["zone_relevance"],
                "detected_zones": source.get("detected_zones", []),
            }
            for source in sources
        ]
    else:
        context = (
            "POLICY EVIDENCE UNAVAILABLE:\n"
            "No relevant company safety policy documents or chunks were found in the knowledge base "
            "for this query or user repository scope. "
            "You MUST state clearly that policy evidence is unavailable and that safety requirements "
            "cannot be verified against company policies."
        )

    generation_error = None
    try:
        generated_answer = await run_in_threadpool(
            generate_visual_policy_answer,
            question_text,
            visual_evidence,
            context,
        )
        if not isinstance(generated_answer, str) or not generated_answer.strip():
            raise RuntimeError("Groq returned an empty answer.")
        generated_answer = generated_answer.strip()
        from backend.rag.citations import validate_grounded_answer

        checked_answer = validate_grounded_answer(
            generated_answer,
            sources,
            visual_evidence=visual_evidence,
        )
        generated_answer = checked_answer["answer"]
        logger.info(
            "Visual policy answer validation completed removed_claims=%s invalid_citations=%s cited_sources=%s",
            checked_answer["unsupported_claims_removed"],
            len(checked_answer["invalid_citations_removed"]),
            len(checked_answer["cited_source_ids"]),
        )
    except Exception as error:
        logger.exception("Groq visual policy answer generation failed")
        generation_error = "AI answer generation failed. Please try again."
        generated_answer = (
            "AI answer generation failed; substantive analysis is unavailable. "
            "No policy applicability or safety conclusions can be drawn from a missing response."
        )

    annotated_url = (
        f"/api/results/{record['analysis_id']}/annotated"
        if record.get("annotated_filename")
        else None
    )

    response_payload = {
        "analysis_id": record["analysis_id"],
        "original_filename": saved["original_filename"],
        "zone": clean_zone,
        "zone_policy_relevance": zone_relevance["classification"],
        "zone_relevance": zone_relevance,
        "detections": detections,
        "safety_assessment": safety_assessment,
        "visual_summary": visual_evidence["visual_summary"],
        "score_label": "Configured PPE Assessment Score",
        "configured_required_items": safety_assessment.get("configured_required_items", safety_assessment.get("required_items", [])),
        "score_explanation": (
            "A score of 100% indicates that all currently configured required PPE items had "
            "sufficient positive visual evidence, not that every workplace or regulatory policy requirement was satisfied."
        ),
        "annotated_url": annotated_url,
        "annotated_image_url": annotated_url,
        "generated_answer": generated_answer,
        "answer": generated_answer,
        "generation_status": "failed" if generation_error else "completed",
        "retrieved_sources": sources,
        "sources": sources,
        "retrieved_chunks": len(sources),
        "number_of_retrieved_chunks": len(sources),
        "model_name": MODEL_NAME,
        "model": MODEL_NAME,
    }
    if generation_error:
        response_payload["detail"] = generation_error
        return JSONResponse(status_code=502, content=response_payload)
    return response_payload


@app.get("/api/results")

def results(
    request: Request,
    status: str | None = None,
    media_type: str | None = Query(None, pattern="^(image|video)$"),
    violations: bool | None = None,
    date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    resolution_status: str | None = None,
    violation_category: str | None = None,
    outcome: str | None = None,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    if status not in (None, "completed", "failed", "processing", "pending", "queued"):
        raise HTTPException(status_code=400, detail="Unsupported analysis status.")
    if resolution_status not in (None, "pending", "reviewed", "resolved"):
        raise HTTPException(status_code=400, detail="Unsupported violation resolution status.")
    if outcome not in (None, "confirmed_violation", "no_violation", "needs_review"):
        raise HTTPException(status_code=400, detail="Unsupported assessment outcome.")
    if violation_category not in (None, "helmet", "vest", "gloves", "goggles", "boots"):
        raise HTTPException(status_code=400, detail="Unsupported PPE violation category.")
    try:
        if date_from:
            date.fromisoformat(date_from)
        if date_to:
            date.fromisoformat(date_to)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD format.") from error

    items = list_analyses(
        limit=limit + 1,
        status=status,
        media_type=media_type,
        violation=violations,
        date_from=date_from,
        date_to=date_to,
        owner_uid=user_owner_scope(request.state.user),
        resolution_status=resolution_status,
        violation_category=violation_category,
        outcome=outcome,
        offset=offset,
    )
    total_count = count_analyses(
        status=status,
        media_type=media_type,
        violation=violations,
        date_from=date_from,
        date_to=date_to,
        owner_uid=user_owner_scope(request.state.user),
        resolution_status=resolution_status,
        violation_category=violation_category,
        outcome=outcome,
    )
    for item in items:
        item["can_review"] = request.state.user.get("role") == "admin"
    has_more = len(items) > limit
    return {
        "items": items[:limit],
        "count": min(len(items), limit),
        "total_count": total_count,
        "has_more": has_more,
    }


@app.get("/api/violations")
def violations(
    request: Request,
    status: str | None = None,
    item: str | None = None,
    zone: str | None = None,
    severity: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    page: int = 1,
    limit: int = 50,
):
    zone = _clean_workplace_zone(zone)
    _validate_violation_filters(
        status=status, item=item, severity=severity, start_date=start_date, end_date=end_date,
        sort_by=sort_by, sort_order=sort_order,
    )

    owner = user_owner_scope(request.state.user)
    return query_violations(
        owner_uid=owner,
        status=status,
        item=item,
        zone=zone,
        severity=severity,
        start_date=start_date,
        end_date=end_date,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        limit=limit,
    )


@app.get("/api/violations/metrics")
def violations_metrics(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    zone: str | None = None,
    item: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    search: str | None = None,
):
    zone = _clean_workplace_zone(zone)
    _validate_violation_filters(status=status, item=item, severity=severity, start_date=start_date, end_date=end_date)
    owner = user_owner_scope(request.state.user)
    return violation_monitoring_metrics(
        owner_uid=owner,
        start_date=start_date,
        end_date=end_date,
        zone=zone,
        item=item,
        status=status,
        severity=severity,
        search=search,
    )


@app.get("/api/violations/export/pdf")
async def export_violations_pdf(
    request: Request,
    status: str | None = None,
    item: str | None = None,
    zone: str | None = None,
    severity: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
):
    zone = _clean_workplace_zone(zone)
    _validate_violation_filters(status=status, item=item, severity=severity, start_date=start_date, end_date=end_date, sort_by=sort_by, sort_order=sort_order)
    owner = user_owner_scope(request.state.user)
    res = query_violations(
        owner_uid=owner,
        status=status,
        item=item,
        zone=zone,
        severity=severity,
        start_date=start_date,
        end_date=end_date,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        page=1,
        limit=2000,
    )
    metrics = violation_monitoring_metrics(
        owner_uid=owner,
        start_date=start_date,
        end_date=end_date,
        zone=zone,
        item=item,
        status=status,
        severity=severity,
        search=search,
    )
    filters = {
        "status": status,
        "item": item,
        "zone": zone,
        "severity": severity,
        "start_date": start_date,
        "end_date": end_date,
        "search": search,
    }
    pdf_bytes = await run_in_threadpool(generate_violations_pdf_report, res["items"], metrics, filters)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="VigilantAI_Violations_{ts}.pdf"',
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@app.get("/api/violations/export/excel")
async def export_violations_excel(
    request: Request,
    status: str | None = None,
    item: str | None = None,
    zone: str | None = None,
    severity: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
):
    zone = _clean_workplace_zone(zone)
    _validate_violation_filters(status=status, item=item, severity=severity, start_date=start_date, end_date=end_date, sort_by=sort_by, sort_order=sort_order)
    owner = user_owner_scope(request.state.user)
    res = query_violations(
        owner_uid=owner,
        status=status,
        item=item,
        zone=zone,
        severity=severity,
        start_date=start_date,
        end_date=end_date,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        page=1,
        limit=2000,
    )
    metrics = violation_monitoring_metrics(
        owner_uid=owner,
        start_date=start_date,
        end_date=end_date,
        zone=zone,
        item=item,
        status=status,
        severity=severity,
        search=search,
    )
    filters = {
        "status": status,
        "item": item,
        "zone": zone,
        "severity": severity,
        "start_date": start_date,
        "end_date": end_date,
        "search": search,
    }
    xlsx_bytes = await run_in_threadpool(generate_violations_xlsx_report, res["items"], metrics, filters)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="VigilantAI_Violations_{ts}.xlsx"',
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@app.get("/api/violations/export/csv")
async def export_violations_csv(
    request: Request,
    status: str | None = None,
    item: str | None = None,
    zone: str | None = None,
    severity: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
):
    zone = _clean_workplace_zone(zone)
    _validate_violation_filters(status=status, item=item, severity=severity, start_date=start_date, end_date=end_date, sort_by=sort_by, sort_order=sort_order)
    owner = user_owner_scope(request.state.user)
    res = query_violations(
        owner_uid=owner,
        status=status,
        item=item,
        zone=zone,
        severity=severity,
        start_date=start_date,
        end_date=end_date,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        page=1,
        limit=5000,
    )
    csv_str = generate_violations_csv_report(res["items"])
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return Response(
        content=csv_str.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="VigilantAI_Violations_{ts}.csv"',
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@app.get("/api/violations/{violation_id}")
def single_violation_detail(violation_id: str, request: Request):
    record = get_violation_detail(violation_id, owner_uid=user_owner_scope(request.state.user))
    if record is None:
        raise HTTPException(status_code=404, detail="Violation record not found.")
    record["history"] = get_violation_history(violation_id, owner_uid=user_owner_scope(request.state.user)) or []
    return record


@app.get("/api/violations/{violation_id}/history")
def violation_resolution_history(violation_id: str, request: Request):
    history = get_violation_history(violation_id, owner_uid=user_owner_scope(request.state.user))
    if history is None:
        raise HTTPException(status_code=404, detail="Violation record not found.")
    return {"items": history}


@app.patch("/api/violations/{violation_id}/status")
def set_violation_resolution_status(
    violation_id: str,
    update: ViolationResolutionUpdate,
    request: Request,
):
    result = update_violation_status(
        violation_id=violation_id,
        status=update.status,
        changed_by=request.state.user["uid"],
        remarks=update.remarks.strip() if update.remarks else None,
        corrective_action=update.corrective_action.strip() if update.corrective_action else None,
        owner_uid=user_owner_scope(request.state.user),
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Violation record not found.")
    if result.get("conflict"):
        raise HTTPException(status_code=409, detail=f"Violation is already {result['status']}.")
    return result


@app.get("/api/results/{analysis_id}")
def result_detail(analysis_id: str, request: Request):
    record = require_owned_analysis(analysis_id, request.state.user)
    return record


@app.post("/api/results/{analysis_id}/review")
def review_assessment(analysis_id: str, payload: AssessmentReviewUpdate, request: Request):
    if request.state.user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Administrator review access is required.")
    record = require_owned_analysis(analysis_id, request.state.user)
    try:
        review = record_assessment_review(
            analysis_id,
            payload.decision,
            payload.notes,
            request.state.user["uid"],
            person_id=payload.person_id,
            item=payload.item,
            findings=payload.findings,
            verified_present=payload.verified_present,
            owner_uid=user_owner_scope(request.state.user),
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if review is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")
    updated = get_analysis(analysis_id, owner_uid=user_owner_scope(request.state.user)) or record
    return {"review": review, "outcome": updated.get("outcome"), "analysis": updated}


@app.get("/api/results/{analysis_id}/review-history")
def assessment_review_history(analysis_id: str, request: Request):
    if request.state.user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Administrator review access is required.")
    record = require_owned_analysis(analysis_id, request.state.user)
    return {"analysis_id": analysis_id, "outcome": record.get("outcome"), "reviews": record.get("review_history", [])}


@app.get("/api/results/{analysis_id}/annotated")
def annotated_result(analysis_id: str, request: Request, download: bool = False):
    record = require_owned_analysis(analysis_id, request.state.user)
    if not record["annotated_filename"]:
        raise HTTPException(status_code=404, detail="Annotated output not found.")

    filename = Path(record["annotated_filename"]).name
    if filename != record["annotated_filename"]:
        raise HTTPException(status_code=404, detail="Annotated output not found.")
    annotated_path = ANNOTATED_DIR / filename
    if not annotated_path.is_file():
        raise HTTPException(status_code=404, detail="Annotated output not found.")
    # Determine correct media type based on file extension
    file_ext = Path(annotated_path).suffix.lower()
    if file_ext == ".mp4":
        mime_type = "video/mp4"
    else:
        mime_type = "image/jpeg"
    return FileResponse(
        annotated_path,
        media_type=mime_type,
        filename=filename if download else None,
    )


@app.get("/api/results/{analysis_id}/original")
def original_analysis_media(analysis_id: str, request: Request):
    record = require_owned_analysis(analysis_id, request.state.user)
    stored_name = str(record.get("stored_filename") or "")
    if not stored_name or Path(stored_name).name != stored_name:
        raise HTTPException(status_code=404, detail="Original media is unavailable.")
    media_path = MEDIA_UPLOAD_DIR / stored_name
    if not media_path.is_file():
        raise HTTPException(status_code=404, detail="Original media is unavailable.")
    media_type, _encoding = mimetypes.guess_type(stored_name)
    return FileResponse(
        media_path,
        media_type=media_type or "application/octet-stream",
        filename=record.get("original_filename") or stored_name,
    )


@app.head("/api/analyses/{analysis_id}/report.pdf", include_in_schema=False)
@app.head("/api/results/{analysis_id}/report.pdf", include_in_schema=False)
@app.get(
    "/api/analyses/{analysis_id}/report.pdf",
    operation_id="analysis_report_pdf_analyses_alias",
)
@app.get(
    "/api/results/{analysis_id}/report.pdf",
    operation_id="analysis_report_pdf_results_alias",
)
async def analysis_report_pdf(analysis_id: str, request: Request):
    record = require_owned_analysis(analysis_id, request.state.user)

    try:
        det_info = detector_status()
    except Exception:
        det_info = None

    try:
        pdf_bytes = await run_in_threadpool(generate_analysis_pdf, record, det_info)
    except Exception:
        logger.exception("Failed to generate PDF report for analysis %s", analysis_id)
        raise HTTPException(status_code=500, detail="Failed to generate PDF report.")

    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", analysis_id)
    download_filename = f"VigilantAI_Report_{safe_id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{download_filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@app.get("/api/analytics")
def analytics(
    request: Request,
    start_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    media_type: str | None = Query(None, pattern="^(image|video)$"),
    status: str | None = None,
    detection_class: str | None = None,
):
    allowed_statuses = {None, "completed", "failed", "processing", "pending", "queued"}
    if status not in allowed_statuses:
        raise HTTPException(status_code=400, detail="Unsupported analysis status filter.")

    try:
        parsed_start = date.fromisoformat(start_date) if start_date else None
        parsed_end = date.fromisoformat(end_date) if end_date else None
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Dates must be valid YYYY-MM-DD values.") from error

    if parsed_start and parsed_end and parsed_start > parsed_end:
        raise HTTPException(status_code=400, detail="Start date must be on or before end date.")

    normalized_class = detection_class.strip() if detection_class else None
    try:
        safety_rule_config = load_rule_config()
        safety_rules_configured = True
    except SafetyRuleConfigurationError:
        safety_rule_config = None
        safety_rules_configured = False

    return analytics_summary(
        start_date=start_date,
        end_date=end_date,
        media_type=media_type,
        status=status,
        detection_class=normalized_class or None,
        safety_rules_configured=safety_rules_configured,
        safety_rule_config=safety_rule_config,
        owner_uid=user_owner_scope(request.state.user),
    )


@app.get("/api/reports/workplace-summary.pdf")
async def workplace_summary_report_pdf(request: Request):
    try:
        safety_rule_config = load_rule_config()
        safety_rules_configured = True
    except SafetyRuleConfigurationError:
        safety_rule_config = None
        safety_rules_configured = False

    summary = analytics_summary(
        safety_rules_configured=safety_rules_configured,
        safety_rule_config=safety_rule_config,
        owner_uid=user_owner_scope(request.state.user),
    )
    try:
        pdf_bytes = await run_in_threadpool(generate_workplace_summary_pdf, summary)
    except Exception:
        logger.exception("Failed to generate workplace safety summary report")
        raise HTTPException(status_code=500, detail="Failed to generate workplace summary report.")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="VigilantAI_Workplace_Safety_Summary.pdf"',
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@app.get("/api/workflow/{analysis_id}")
def workflow(analysis_id: str, request: Request):
    record = require_owned_analysis(analysis_id, request.state.user)

    inference_status = record["status"]
    assessment = record.get("safety_assessment")
    assessment_status = assessment.get("status") if assessment else "not_run"
    return {
        "analysis_id": record["analysis_id"],
        "status": inference_status,
        "error": record["error"],
        "safety_assessment_status": assessment_status,
        "safety_assessment_message": assessment.get("message") if assessment else None,
        "created_at": record["created_at"],
        "steps": [
            {"name": "Media upload", "status": "completed"},
            {"name": "File validation", "status": "completed"},
            {"name": "Media decoding", "status": "completed"},
            {"name": "YOLOv8 PPE inference", "status": inference_status},
            {"name": "Safety-rule evaluation", "status": assessment_status},
            {"name": "Persist analysis record", "status": "completed"},
        ],
    }


@app.get("/", include_in_schema=False)
def home_page():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/login", include_in_schema=False)
def login_page():
    return FileResponse(FRONTEND_DIR / "login.html")


@app.get("/upload", include_in_schema=False)
def upload_page():
    return FileResponse(FRONTEND_DIR / "upload.html")


@app.get("/workflow", include_in_schema=False)
def workflow_page():
    return FileResponse(FRONTEND_DIR / "workflow.html")


@app.get("/violations", include_in_schema=False)
@app.get("/violations.html", include_in_schema=False)
def violations_page():
    return FileResponse(FRONTEND_DIR / "violations.html")


@app.get("/results", include_in_schema=False)
def results_page():
    return FileResponse(FRONTEND_DIR / "results.html")


@app.get("/analytics", include_in_schema=False)
def analytics_page():
    return FileResponse(FRONTEND_DIR / "analytics.html")


@app.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return FileResponse(FRONTEND_DIR / "analytics.html")


@app.get("/documents", include_in_schema=False)
def documents_page():
    return FileResponse(FRONTEND_DIR / "documents.html")


@app.get("/knowledge", include_in_schema=False)
def knowledge_page():
    return FileResponse(FRONTEND_DIR / "knowledge.html")


@app.get("/visual-policy", include_in_schema=False)
@app.get("/visual-policy.html", include_in_schema=False)
def visual_policy_page():
    return RedirectResponse(url="/safety-assistant", status_code=307)


@app.get("/safety-assistant", include_in_schema=False)
@app.get("/safety-assistant.html", include_in_schema=False)
def safety_assistant_page():
    return FileResponse(FRONTEND_DIR / "safety-assistant.html")


@app.get("/analysis/{analysis_id}", include_in_schema=False)
def analysis_detail_page(analysis_id: str):
    # This route serves only a static UI shell. Analysis content is fetched by
    # the page through authenticated, owner-scoped /api/results endpoints.
    return FileResponse(FRONTEND_DIR / "analysis-detail.html")


@app.get("/analysis-detail", include_in_schema=False)
def analysis_detail_query_page(id: str | None = None):
    # Browser navigation cannot attach Firebase Bearer tokens; the protected
    # data request in initAnalysisDetailPage remains the authorization boundary.
    return FileResponse(FRONTEND_DIR / "analysis-detail.html")


@app.get("/firebase-config.json", include_in_schema=False)
def firebase_web_config():
    """Serve only public Firebase Web SDK fields, preferring runtime environment values."""
    env_config = {
        "apiKey": os.environ.get("FIREBASE_WEB_API_KEY", "").strip(),
        "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN", "").strip(),
        "projectId": os.environ.get("FIREBASE_PROJECT_ID", "").strip(),
    }
    config = env_config
    if not all(config.values()):
        # Local developer setups may already have the public SDK config file.
        # It is gitignored by default, so deployed environments should use the
        # FIREBASE_WEB_* variables above. Only the three public SDK fields are
        # returned; Admin credentials are never read or served here.
        config_path = FRONTEND_DIR / "firebase-config.json"
        try:
            static_config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            static_config = {}
        if isinstance(static_config, dict):
            config = {
                "apiKey": str(static_config.get("apiKey") or "").strip(),
                "authDomain": str(static_config.get("authDomain") or "").strip(),
                "projectId": str(static_config.get("projectId") or "").strip(),
            }
    if not all(config.values()):
        raise HTTPException(
            status_code=503,
            detail=(
                "Firebase web authentication is not configured. Set "
                "FIREBASE_WEB_API_KEY, FIREBASE_AUTH_DOMAIN, and FIREBASE_PROJECT_ID."
            ),
        )
    return JSONResponse(config, headers={"Cache-Control": "no-store"})


@app.get("/api/search")
def keyword_search(
    q: str,
    request: Request,
    repository_id: str | None = None,
    category: str | None = None,
    source_type: str | None = None,
):
    query = q.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")
    search_filters = {
        "owner_uid": user_owner_scope(request.state.user),
        "repository_id": repository_id,
        "category": category,
    }
    if source_type:
        search_filters["source_type"] = source_type
    results = keyword_search_documents(
        query,
        **search_filters,
    )
    return {"query": query, "total_results": len(results), "results": results}


@app.get("/api/repositories")
def repositories(request: Request):
    return {"repositories": list_repositories(owner_uid=user_owner_scope(request.state.user))}


@app.post("/api/repositories")
def create_document_repository(body: RepositoryCreateRequest, request: Request):
    owner_uid = request.state.user["uid"]
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Repository name cannot be blank.")
    existing = list_repositories(owner_uid=user_owner_scope(request.state.user))
    if any(item["name"].casefold() == name.casefold() for item in existing):
        raise HTTPException(status_code=409, detail="A repository with this name already exists.")
    return create_repository({
        "repository_id": uuid4().hex,
        "name": name,
        "description": body.description,
        "owner_uid": owner_uid,
    })


@app.delete("/api/repositories/{repository_id}")
def remove_document_repository(repository_id: str, request: Request):
    owner_uid = user_owner_scope(request.state.user)
    if not get_repository(repository_id, owner_uid=owner_uid):
        raise HTTPException(status_code=404, detail="Repository not found.")
    try:
        delete_repository(repository_id, owner_uid=owner_uid)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"message": "Empty repository deleted.", "repository_id": repository_id}


@app.post("/api/documents/upload")
async def upload_document(
    request: Request,
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    repository_id: str | None = Form(default=None),
    category: str | None = Form(default=None),
    title: str | None = Form(default=None),
):
    incoming_files = ([file] if file is not None else []) + (files or [])
    if not incoming_files:
        raise HTTPException(status_code=400, detail="Choose at least one document to upload.")

    user = request.state.user
    if repository_id and not get_repository(
        repository_id, owner_uid=user_owner_scope(user)
    ):
        raise HTTPException(status_code=404, detail="Repository not found.")

    uploaded = []
    failures = []
    for incoming in incoming_files:
        try:
            result = await save_uploaded_document(
                incoming,
                user["uid"],
                repository_id=repository_id,
                category=category,
                title=title if len(incoming_files) == 1 else None,
            )
            result.pop("path", None)
            uploaded.append(result)
        except HTTPException as error:
            failures.append({"filename": incoming.filename, "error": error.detail})

    if len(incoming_files) == 1:
        if failures:
            raise HTTPException(status_code=400, detail=failures[0]["error"])
        return uploaded[0]
    if failures and not uploaded:
        raise HTTPException(status_code=400, detail={"failed": failures})
    return {
        "documents": uploaded,
        "uploaded_count": len(uploaded),
        "failed": failures,
        "failed_count": len(failures),
    }


@app.get("/api/documents")
def list_documents(
    request: Request,
    repository_id: str | None = None,
    category: str | None = None,
    file_type: str | None = None,
    status: str | None = None,
    title: str | None = Query(None, max_length=200),
):
    ensure_vector_store_ready()
    docs_dir = document_upload_directory()
    documents = []
    owner_uid = user_owner_scope(request.state.user)
    records = list_document_records(
        owner_uid=owner_uid,
        repository_id=repository_id,
        category=category,
        file_type=file_type,
        status=status,
        title=title,
    )
    indexed_set = indexed_doc_ids(owner_uid=owner_uid) if is_ready() else set()
    for meta in records:
        stored_name = meta["stored_name"]
        path = docs_dir / stored_name
        if not path.is_file():
            continue
        doc_id = path.stem
        is_indexed = doc_id in indexed_set
        if meta.get("indexed") != is_indexed:
            update_document_indexed(stored_name, is_indexed, owner_uid=owner_uid)
        orig_filename = meta.get("original_filename") or stored_name
        documents.append({
            "stored_name": stored_name,
            "filename": orig_filename,
            "original_filename": orig_filename,
            "title": meta.get("title") or orig_filename,
            "file_type": meta.get("file_type"),
            "repository_id": meta.get("repository_id"),
            "repository": meta.get("repository_name") or "",
            "category": meta.get("category"),
            "created_at": meta.get("created_at"),
            "size_bytes": path.stat().st_size,
            "indexed": is_indexed,
            "processing_status": meta.get("processing_status"),
            "extraction_status": meta.get("extraction_status"),
            "indexing_status": meta.get("indexing_status"),
            "chunk_count": meta.get("chunk_count", 0),
            "embedding_model": meta.get("embedding_model"),
            "indexed_at": meta.get("indexed_at"),
            "status": meta.get("extraction_status") or meta.get("processing_status") or "uploaded",
        })
    return {"documents": documents, "total": len(documents)}


@app.get("/api/documents/{stored_name}/download")
def download_document(stored_name: str, request: Request):
    file_path, record = require_owned_document(stored_name, request.state.user)
    return FileResponse(
        file_path,
        media_type="application/octet-stream",
        filename=record.get("original_filename") or stored_name,
    )


@app.delete("/api/documents/{stored_name}")
def delete_document(stored_name: str, request: Request):
    file_path, _record = require_owned_document(stored_name, request.state.user)
    owner_uid = user_owner_scope(request.state.user)
    try:
        remove_document(file_path.stem, owner_uid=owner_uid)
    except Exception as error:
        logger.exception("Failed to remove document chunks for %s", stored_name)
        raise HTTPException(status_code=500, detail="Document index cleanup failed; document was retained.") from error

    (EXTRACTED_DIR / f"{file_path.stem}.json").unlink(missing_ok=True)
    file_path.unlink(missing_ok=True)
    delete_document_record(stored_name, owner_uid=owner_uid)
    return {"message": "Document and its indexed chunks were deleted.", "stored_name": stored_name}


@app.post("/api/documents/{stored_name}/extract")
def extract_uploaded_document(stored_name: str, request: Request):
    file_path, rec = require_owned_document(stored_name, request.state.user)
    orig_name = rec.get("original_filename") if rec else None
    result = extract_document_text(
        file_path,
        original_filename=orig_name,
        document_type=rec.get("category"),
    )
    output_path = persist_extracted_document(file_path, result)
    extraction_status = result["status"]
    extraction_message = {
        "completed": "Document extraction completed.",
        "ocr_required": "This scanned PDF requires OCR before its text can be indexed.",
        "no_text_found": "No meaningful text was extracted from this document.",
        "failed": "Document extraction failed.",
    }.get(extraction_status, "Document extraction did not complete.")
    update_document_extraction_state(
        stored_name,
        extraction_status=extraction_status,
        extraction_error=result.get("error") or (
            extraction_message if extraction_status != "completed" else None
        ),
        title=result.get("title"),
        processing_status=extraction_status,
    )
    return {
        "message": extraction_message,
        "document": stored_name,
        "filename": result.get("filename", stored_name),
        "processing_status": extraction_status,
        "character_count": result["character_count"],
        "page_count": result["page_count"],
        "extracted_data_file": output_path.name,
        "preview": result["text"][:1000],
        "error": result.get("error"),
    }


@app.get("/api/documents/{stored_name}/text")
def get_extracted_text(stored_name: str, request: Request):
    file_path, _ = require_owned_document(stored_name, request.state.user)
    output_path = EXTRACTED_DIR / f"{file_path.stem}.json"
    if not output_path.is_file():
        raise HTTPException(status_code=404, detail="Document has not been extracted yet.")
    return json.loads(output_path.read_text(encoding="utf-8"))


@app.post("/api/documents/{stored_name}/index")
def index_document(
    stored_name: str, request: Request, reindex: bool = Query(default=False)
):
    ensure_vector_store_ready()
    file_path, rec = require_owned_document(stored_name, request.state.user)
    doc_id = file_path.stem
    extracted_path = EXTRACTED_DIR / f"{doc_id}.json"
    if not extracted_path.is_file():
        extract_uploaded_document(stored_name, request)

    try:
        extracted = json.loads(extracted_path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=500, detail=f"Failed to read extracted data: {error}") from error

    # Keep display metadata authoritative from the owned database record.
    if rec and rec.get("original_filename"):
        extracted["original_filename"] = rec["original_filename"]
        extracted["filename"] = rec["original_filename"]
    return index_extracted_document(
        stored_name,
        extracted,
        owner_uid=rec.get("owner_uid") or request.state.user["uid"],
        reindex=reindex,
        persist_status=not getattr(request.state, "defer_index_status", False),
    )


@app.post("/api/documents/index-all")
def index_all_documents(request: Request):
    ensure_vector_store_ready()
    results = {"indexed": [], "skipped": [], "failed": []}
    user = request.state.user
    owner_uid = user_owner_scope(user)
    for record in list_document_records(owner_uid=owner_uid):
        stored_name = record["stored_name"]
        doc_id = stored_name.rsplit(".", 1)[0]
        if is_ready() and is_document_indexed(doc_id, owner_uid=owner_uid):
            results["skipped"].append(stored_name)
            continue
        try:
            response = index_document(stored_name, request)
            results["indexed"].append({"stored_name": stored_name, "chunk_count": response["chunk_count"]})
        except HTTPException as error:
            results["failed"].append({"stored_name": stored_name, "error": error.detail})
        except Exception as error:
            results["failed"].append({"stored_name": stored_name, "error": str(error)})
    return {
        "message": "Batch indexing complete.",
        "indexed_count": len(results["indexed"]),
        "skipped_count": len(results["skipped"]),
        "failed_count": len(results["failed"]),
        **results,
    }


@app.post("/api/knowledge/rebuild")
def rebuild_knowledge_index(body: RebuildIndexRequest, request: Request):
    if not body.confirmed:
        raise HTTPException(status_code=400, detail="Index rebuild requires explicit confirmation.")
    ensure_vector_store_ready()
    results = {"indexed": [], "failed": []}
    owner_uid = user_owner_scope(request.state.user)
    records = list_document_records(owner_uid=owner_uid)
    previous_collection = active_collection_name()
    shadow_name, shadow = create_shadow_collection()
    try:
        previous_defer = getattr(request.state, "defer_index_status", False)
        request.state.defer_index_status = True
        try:
            with use_collection(shadow):
                for record in records:
                    stored_name = record["stored_name"]
                    try:
                        response = index_document(stored_name, request, reindex=True)
                        results["indexed"].append({
                            "stored_name": stored_name,
                            "chunk_count": response["chunk_count"],
                            "embedding_model": response.get("embedding_model"),
                            "indexed_at": response.get("indexed_at"),
                        })
                    except HTTPException as error:
                        results["failed"].append({"stored_name": stored_name, "error": error.detail})
                    except Exception as error:
                        results["failed"].append({"stored_name": stored_name, "error": str(error)})

                expected_ids = {Path(record["stored_name"]).stem for record in records}
                indexed_ids_in_shadow = indexed_doc_ids(owner_uid=owner_uid)
                missing_ids = sorted(expected_ids - indexed_ids_in_shadow)
                if missing_ids and not results["failed"]:
                    results["failed"].append({
                        "stored_name": None,
                        "error": f"Shadow index validation failed for {len(missing_ids)} document(s).",
                    })
                shadow_chunk_count = total_chunks(owner_uid=owner_uid)
        finally:
            request.state.defer_index_status = previous_defer

        promoted = not results["failed"] and len(indexed_ids_in_shadow) == len(expected_ids)
        if promoted:
            previous_collection = activate_collection(shadow_name)
            # Promotion is the point of no return for this request: once the
            # active pointer has switched, a later SQLite status-write error
            # must not report that the old collection is still active.
            promoted = True
            record_by_name = {record["stored_name"]: record for record in records}
            for item in results["indexed"]:
                record = record_by_name[item["stored_name"]]
                try:
                    update_document_index_state(
                        item["stored_name"],
                        indexed=True,
                        indexing_status="indexed",
                        chunk_count=item["chunk_count"],
                        embedding_model=item.get("embedding_model"),
                        indexed_at=item.get("indexed_at"),
                        owner_uid=record.get("owner_uid"),
                    )
                except Exception as error:
                    results.setdefault("status_update_warnings", []).append({
                        "stored_name": item["stored_name"],
                        "error": str(error),
                    })
    except Exception as error:
        results["failed"].append({"stored_name": None, "error": f"Shadow index build failed: {error}"})
        promoted = False
    return {
        "indexed_count": len(results["indexed"]),
        "failed_count": len(results["failed"]),
        "promoted": promoted,
        "active_collection": shadow_name if promoted else previous_collection,
        "rollback_collection": previous_collection if promoted else None,
        "shadow_chunk_count": shadow_chunk_count if "shadow_chunk_count" in locals() else 0,
        **results,
    }


@app.post("/api/knowledge/rollback")
def rollback_knowledge_index(body: RollbackIndexRequest, request: Request):
    if request.state.user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Administrator permission is required to roll back the index.")
    if not body.confirmed:
        raise HTTPException(status_code=400, detail="Index rollback requires explicit confirmation.")
    if not re.fullmatch(r"documind_chunks(?:_rebuild_[a-f0-9]{12})?", body.collection_name):
        raise HTTPException(status_code=400, detail="Invalid index collection name.")
    try:
        previous = activate_collection(body.collection_name)
    except Exception as error:
        raise HTTPException(status_code=404, detail="The requested rollback collection is unavailable.") from error
    return {"message": "The requested ChromaDB collection is now active.", "active_collection": body.collection_name, "previous_collection": previous}


@app.get("/api/documents/{stored_name}/chunks")
def get_document_chunks_endpoint(stored_name: str, request: Request):
    ensure_vector_store_ready()
    file_path, _ = require_owned_document(stored_name, request.state.user)
    doc_id = file_path.stem
    owner_uid = user_owner_scope(request.state.user)
    if not is_ready():
        raise HTTPException(status_code=503, detail="Vector store not ready.")
    chunks = get_document_chunks(doc_id, owner_uid=owner_uid)
    previews = []
    for chunk in chunks:
        text = chunk.get("text", "")
        previews.append({
            "chunk_id": chunk.get("chunk_id"),
            "chunk_index": chunk.get("chunk_index", 0),
            "page": chunk.get("page") if chunk.get("page") != "" else None,
            "preview": text[:200] + ("…" if len(text) > 200 else ""),
            "length": len(text),
        })
    return {"stored_name": stored_name, "doc_id": doc_id, "total_chunks": len(previews), "chunks": previews}


@app.get("/api/knowledge/stats")
def knowledge_stats(request: Request):
    ensure_vector_store_ready()
    owner_uid = user_owner_scope(request.state.user)
    uploaded_count = len(list_document_records(owner_uid=owner_uid))
    if is_ready():
        indexed_ids = indexed_doc_ids(owner_uid=owner_uid)
        chunk_count = total_chunks(owner_uid=owner_uid)
        vector_db_status = "connected"
    else:
        indexed_ids = set()
        chunk_count = 0
        vector_db_status = "not_initialised"
    return {
        "total_documents": uploaded_count,
        "indexed_documents": len(indexed_ids),
        "total_chunks": chunk_count,
        "embedding_model": get_model_name(),
        "vector_db_status": vector_db_status,
    }


@app.post("/api/knowledge/search")
def semantic_search(body: SemanticSearchRequest, request: Request):
    ensure_vector_store_ready()
    query_text = body.query.strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="Query cannot be empty.")
    owner_uid = user_owner_scope(request.state.user)
    if body.mode == "keyword":
        keyword_filters = {
            "owner_uid": owner_uid,
            "repository_id": body.repository_id,
            "category": body.category,
        }
        if body.source_type:
            keyword_filters["source_type"] = body.source_type
        matches = keyword_search_documents(
            query_text,
            **keyword_filters,
        )
        results = matches[:body.top_k]
        return {
            "query": query_text,
            "mode": "keyword",
            "top_k": body.top_k,
            "total_results": len(results),
            "results": results,
        }
    if not is_ready():
        raise HTTPException(status_code=503, detail="Vector store is not initialised.")
    if total_chunks(owner_uid=owner_uid) == 0:
        return {"query": query_text, "top_k": body.top_k, "total_results": 0, "results": []}
    try:
        query_vector = embed_query(query_text)
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Failed to generate query embedding: {error}") from error
    try:
        semantic_filters = {
            "top_k": body.top_k,
            "owner_uid": owner_uid,
            "repository_id": body.repository_id,
            "category": body.category,
            "query_text": query_text,
        }
        if body.source_type:
            semantic_filters["source_type"] = body.source_type
        hits = vector_search(
            query_vector,
            **semantic_filters,
        )
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Vector search failed: {error}") from error
    results = []
    for hit in hits:
        page_value = hit.get("page")
        if page_value == "" or page_value is None:
            page_value = None
        else:
            try:
                page_value = int(page_value)
            except (TypeError, ValueError):
                page_value = None

        stored_name = hit.get("stored_name", "")
        filename = hit.get("original_filename") or hit.get("filename") or stored_name
        if (filename == stored_name or not filename) and stored_name:
            rec = get_document_record(stored_name, owner_uid=owner_uid)
            if rec and rec.get("original_filename"):
                filename = rec["original_filename"]

        results.append({
            "chunk_id": hit.get("chunk_id"),
            "filename": filename,
            "original_filename": filename,
            "stored_name": stored_name,
            "page": page_value,
            "chunk_index": hit.get("chunk_index", 0),
            "repository_id": hit.get("repository_id") or "",
            "repository": hit.get("repository") or "",
            "category": hit.get("category") or "",
            "document_type": hit.get("document_type") or hit.get("category") or "",
            "source_type": hit.get("source_type") or "general_document",
            "file_type": hit.get("file_type") or "",
            "section_heading": hit.get("section_heading") or "",
            "similarity": hit.get("similarity", 0),
            "distance": hit.get("distance", 1),
            "text": hit.get("text", ""),
        })
    results.sort(
        key=lambda result: (
            float(result["distance"]),
            -float(result["similarity"]),
        )
    )
    return {
        "query": query_text,
        "mode": "semantic",
        "top_k": body.top_k,
        "total_results": len(results),
        "results": results,
    }


@app.post("/api/knowledge/ask")
def ask_documents(body: RAGAskRequest, request: Request):
    ensure_vector_store_ready()

    query_text = body.query.strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    owner_uid = user_owner_scope(request.state.user)

    if total_chunks(owner_uid=owner_uid) == 0:
        return {
            "query": query_text,
            "answer": "No indexed documents are available.",
            "sources": [],
        }

    try:
        query_vector = embed_query(query_text)

        hits = vector_search(
            query_vector,
            top_k=body.top_k,
            owner_uid=owner_uid,
            repository_id=body.repository_id,
            category=body.category,
            query_text=query_text,
        )
    except Exception as error:
        logger.exception("RAG retrieval failed")
        raise HTTPException(
            status_code=500,
            detail="Document retrieval failed."
        ) from error

    if not hits:
        return {
            "query": query_text,
            "answer": "I could not find relevant information in your documents.",
            "sources": [],
        }

    context_parts = []
    sources = []

    for index, hit in enumerate(hits, 1):
        filename = hit.get("source") or hit.get("original_filename") or hit.get("filename")

        page = hit.get("page")

        source_id = f"S{index}"
        section_heading = hit.get("section_heading") or ""
        location = filename or "Filename not available in source metadata"
        if page is not None and str(page).strip():
            location += f", page {page}"
        elif (hit.get("file_type") or "").upper() == "DOCX":
            location += ", page not available for DOCX"
        if section_heading:
            location += f", section {section_heading}"
        if hit.get("chunk_index") is not None:
            location += f", chunk {hit['chunk_index']}"
        context_parts.append(
            f"Source ID: [{source_id}]\nSource: {location}\nPassage:\n{hit.get('text', '')}"
        )

        sources.append({
            "citation": source_id,
            "source_id": source_id,
            "filename": filename,
            "source": filename,
            "file_type": hit.get("file_type") or "",
            "page": page,
            "section": hit.get("section") or "",
            "subsection": hit.get("subsection") or "",
            "section_heading": section_heading,
            "chunk_index": hit.get("chunk_index"),
            "chunk_id": hit.get("chunk_id"),
            "similarity": hit.get("similarity", 0),
            "text": hit.get("text", ""),
        })

    context = "\n\n".join(context_parts)

    try:
        from backend.rag.citations import validate_grounded_answer

        raw_answer = generate_answer(query_text, context)
        prompt_source_ids = getattr(raw_answer, "source_ids", None)
        validation_sources = (
            [source for source in sources if source.get("citation") in set(prompt_source_ids)]
            if prompt_source_ids is not None else sources
        )
        checked = validate_grounded_answer(raw_answer, validation_sources)
        answer = checked["answer"]
        sources = checked["sources"]
    except Exception as error:
        logger.exception("Groq answer generation failed")
        raise HTTPException(
            status_code=502,
            detail="AI answer generation failed. Please try again."
        ) from error

    return {
        "query": query_text,
        "answer": answer,
        "sources": sources,
        "retrieved_chunks": len(hits),
        "model": "openai/gpt-oss-20b",
    }


@app.post("/api/safety-assistant")
async def safety_assistant(
    request: Request,
    query: str | None = Form(None, max_length=2000),
    question: str | None = Form(None, max_length=2000),
    file: UploadFile | None = File(None),
    image: UploadFile | None = File(None),
    repository_id: str | None = Form(None),
    category: str | None = Form(None),
    zone: str | None = Form(None),
    top_k: int = Form(5),
):
    """Unified LangGraph entry point for document, visual, and multimodal questions."""
    query_text = (question or query or "").strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="Question cannot be empty.")
    if top_k < 1 or top_k > 10:
        raise HTTPException(status_code=400, detail="top_k must be between 1 and 10.")
    clean_zone = _clean_workplace_zone(zone)
    clean_category = None
    if category and category.strip():
        try:
            clean_category = normalize_category(category)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    saved = None
    image_path = None
    media_type = None
    upload = image if image is not None and image.filename else file
    if upload is not None and upload.filename:
        saved = await save_validated_upload(upload)
        if saved.get("media_type") != "image":
            path = saved.get("path")
            if isinstance(path, Path):
                path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="The safety assistant accepts workplace images, not video.")
        image_path = str(saved["path"])
        media_type = saved["media_type"]

    graph = build_safety_workflow()
    analysis_id = uuid4().hex if saved else None
    state = {
        "query": query_text,
        "image_path": image_path,
        "analysis_id": analysis_id,
        "original_filename": saved.get("original_filename") if saved else None,
        "stored_filename": saved.get("filename") if saved else None,
        "size_bytes": saved.get("size_bytes") if saved else None,
        "media_type": media_type,
        "owner_uid": user_owner_scope(request.state.user),
        "repository_id": repository_id.strip() if repository_id and repository_id.strip() else None,
        "category": clean_category,
        "zone": clean_zone,
        "top_k": top_k,
    }
    workflow_succeeded = False
    try:
        result = await run_in_threadpool(graph.invoke, state)
        record = None
        if saved:
            register_media_upload(saved["filename"], request.state.user["uid"], clean_zone)
            record = create_analysis({
                "analysis_id": analysis_id,
                "original_filename": saved["original_filename"],
                "stored_filename": saved["filename"],
                "media_type": saved["media_type"],
                "size_bytes": saved["size_bytes"],
                "status": "completed",
                "detections": result.get("detections", []),
                "annotated_filename": result.get("annotated_filename"),
                "safety_assessment": result.get("safety_assessment"),
                "owner_uid": request.state.user["uid"],
                "zone": clean_zone,
            })
        workflow_succeeded = True
    except Exception as error:
        logger.exception("Safety assistant workflow failed")
        raise HTTPException(status_code=502, detail="Safety assistant workflow failed. Please try again.") from error
    finally:
        if saved and not workflow_succeeded:
            Path(image_path).unlink(missing_ok=True)

    retrieved_sources = result.get("retrieved_sources", result.get("sources", []))
    return {
        "query": query_text,
        "query_intent": result.get("query_intent"),
        "workflow": result.get("workflow"),
        "answer": result.get("answer"),
        "generation_status": result.get("generation_status", "completed"),
        "generation_error": result.get("generation_error"),
        "detections": result.get("detections", []),
        "safety_assessment": result.get("safety_assessment"),
        "person_assessments": (result.get("safety_assessment") or {}).get("person_assessments", []),
        "visual_evidence": result.get("visual_evidence"),
        "visual_analysis": result.get("visual_evidence"),
        "annotated_image_url": (
            f"/api/results/{record['analysis_id']}/annotated"
            if record and record.get("annotated_filename") else None
        ),
        "analysis_id": record["analysis_id"] if record else None,
        "sources": result.get("sources", []),
        "retrieved_sources": retrieved_sources,
        "zone_relevance": result.get("zone_relevance"),
        "retrieved_chunks": len(retrieved_sources),
        "cited_sources": len(result.get("sources", [])),
        "execution": result.get("execution", []),
        "workflow_steps": result.get("execution", []),
        "validation": result.get("validation", {}),
        "validation_status": (result.get("validation") or {}).get("status", "unknown"),
        "model": MODEL_NAME,
    }


app.mount("/", StaticFiles(directory=FRONTEND_DIR), name="frontend")
