
from pathlib import Path
from datetime import date
import json
import logging
import re
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.database import (
    analytics_summary,
    create_analysis,
    create_repository,
    delete_document_record,
    delete_repository,
    get_analysis,
    get_document_record,
    get_repository,
    initialize_database,
    list_analyses,
    list_document_records,
    list_repositories,
    ownership_schema_ready,
    register_media_upload,
    update_document_extraction_state,
    update_document_indexed,
)
from backend.auth import get_current_user, is_auth_enabled
from backend.documind.config import EXTRACTED_DIR, VECTOR_STORE_DIR, ensure_document_directories
from backend.documind.document_upload import save_uploaded_document, validate_stored_document
from backend.documind.embeddings import embed_query, get_model_name
from backend.documind.extraction import extract_document_text, persist_extracted_document
from backend.documind.indexing import extracted_json_path, index_extracted_document
from backend.documind.semantic_search import keyword_search_documents
from backend.documind.vector_store import (
    get_document_chunks,
    indexed_doc_ids,
    init_vector_store,
    is_document_indexed,
    is_ready,
    remove_document,
    search as vector_search,
    total_chunks,
)
from backend.repositories import CATEGORY_DESCRIPTIONS, DOCUMENT_CATEGORIES, normalize_category
from backend.services.detector import (
    ANNOTATED_DIR,
    DetectorError,
    detector_status,
    run_ppe_inference,
)
from backend.services.file_validation import save_validated_upload
from backend.services.report_generator import generate_analysis_pdf
from backend.services.safety_rules import (
    SafetyRuleConfigurationError,
    evaluate_safety,
    load_rule_config,
)

app = FastAPI(title="VigilantAI Workplace Safety")

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ensure_document_directories()
initialize_database()
logger = logging.getLogger(__name__)


def ensure_vector_store_ready() -> None:
    if not is_ready():
        init_vector_store(VECTOR_STORE_DIR)


class SemanticSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=50)
    mode: Literal["semantic", "keyword"] = "semantic"
    repository_id: str | None = None
    category: str | None = None


class RepositoryCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class RebuildIndexRequest(BaseModel):
    confirmed: bool


@app.on_event("startup")
def initialize_document_intelligence():
    try:
        initialize_database()
        ensure_document_directories()
        ensure_vector_store_ready()
        logger.info("Document intelligence vector store initialised.")
    except Exception:
        logger.exception("Document intelligence vector store initialisation failed.")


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
        "/style.css",
        "/app.js",
    } or path.startswith("/analysis/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.middleware("http")
async def require_api_authentication(request: Request, call_next):
    path = request.url.path
    public_api_paths = {"/api/health", "/api/auth/status", "/api/auth/verify"}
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
async def upload_file(request: Request, file: UploadFile = File(...)):
    saved = await save_validated_upload(file)
    register_media_upload(saved["filename"], request.state.user["uid"])
    return {
        "message": "File uploaded and validated. No AI analysis was performed.",
        "filename": saved["filename"],
        "media_type": saved["media_type"],
        "size_bytes": saved["size_bytes"],
    }


@app.post("/api/analyze")
async def analyze_media(request: Request, file: UploadFile = File(...)):
    saved = await save_validated_upload(file)
    user = request.state.user
    register_media_upload(saved["filename"], user["uid"])
    analysis_id = uuid4().hex
    try:
        inference = await run_in_threadpool(
            run_ppe_inference,
            saved["path"],
            saved["media_type"],
        )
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


@app.get("/api/results")
def results(
    request: Request,
    status: str | None = None,
    media_type: str | None = Query(None, pattern="^(image|video)$"),
    violations: bool | None = None,
    date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(50, ge=1, le=200),
):
    if status not in (None, "completed", "failed", "processing", "pending"):
        raise HTTPException(status_code=400, detail="Unsupported analysis status.")
    try:
        if date_from:
            date.fromisoformat(date_from)
        if date_to:
            date.fromisoformat(date_to)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD format.") from error

    items = list_analyses(
        limit=limit,
        status=status,
        media_type=media_type,
        violation=violations,
        date_from=date_from,
        date_to=date_to,
        owner_uid=user_owner_scope(request.state.user),
    )
    return {"items": items, "count": len(items)}


@app.get("/api/results/{analysis_id}")
def result_detail(analysis_id: str, request: Request):
    record = require_owned_analysis(analysis_id, request.state.user)
    return record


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


@app.api_route("/api/analyses/{analysis_id}/report.pdf", methods=["GET", "HEAD"])
@app.api_route("/api/results/{analysis_id}/report.pdf", methods=["GET", "HEAD"])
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


@app.get("/results", include_in_schema=False)
def results_page():
    return FileResponse(FRONTEND_DIR / "results.html")


@app.get("/analytics", include_in_schema=False)
def analytics_page():
    return FileResponse(FRONTEND_DIR / "analytics.html")


@app.get("/documents", include_in_schema=False)
def documents_page():
    return FileResponse(FRONTEND_DIR / "documents.html")


@app.get("/knowledge", include_in_schema=False)
def knowledge_page():
    return FileResponse(FRONTEND_DIR / "knowledge.html")


@app.get("/analysis/{analysis_id}", include_in_schema=False)
def analysis_detail_page(analysis_id: str, request: Request):
    user = get_current_user(request)
    require_owned_analysis(analysis_id, user)
    return FileResponse(FRONTEND_DIR / "analysis-detail.html")


@app.get("/analysis-detail", include_in_schema=False)
def analysis_detail_query_page(request: Request, id: str | None = None):
    user = get_current_user(request)
    if not id:
        raise HTTPException(status_code=404, detail="Analysis record not found.")
    require_owned_analysis(id, user)
    return FileResponse(FRONTEND_DIR / "analysis-detail.html")


@app.get("/api/search")
def keyword_search(
    q: str,
    request: Request,
    repository_id: str | None = None,
    category: str | None = None,
):
    query = q.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")
    results = keyword_search_documents(
        query,
        owner_uid=user_owner_scope(request.state.user),
        repository_id=repository_id,
        category=category,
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
    docs_dir = UPLOAD_DIR / "documents"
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
    if not orig_name and file_path.stem == "4110db65564245dfbcaca88f4f80c6f1":
        orig_name = "VigilantAI_Milestone1_Report.pdf"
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
        owner_uid=request.state.user["uid"],
        reindex=reindex,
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
    for record in list_document_records(owner_uid=owner_uid):
        stored_name = record["stored_name"]
        try:
            response = index_document(stored_name, request, reindex=True)
            results["indexed"].append({
                "stored_name": stored_name,
                "chunk_count": response["chunk_count"],
            })
        except HTTPException as error:
            results["failed"].append({"stored_name": stored_name, "error": error.detail})
        except Exception as error:
            results["failed"].append({"stored_name": stored_name, "error": str(error)})
    return {
        "indexed_count": len(results["indexed"]),
        "failed_count": len(results["failed"]),
        **results,
    }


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
        matches = keyword_search_documents(
            query_text,
            owner_uid=owner_uid,
            repository_id=body.repository_id,
            category=body.category,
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
        hits = vector_search(
            query_vector,
            top_k=body.top_k,
            owner_uid=owner_uid,
            repository_id=body.repository_id,
            category=body.category,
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
            elif stored_name.startswith("4110db65564245dfbcaca88f4f80c6f1"):
                filename = "VigilantAI_Milestone1_Report.pdf"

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


app.mount("/", StaticFiles(directory=FRONTEND_DIR), name="frontend")
