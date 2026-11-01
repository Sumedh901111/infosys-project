
from pathlib import Path
from datetime import date
import logging
import re
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from backend.database import (
    analytics_summary,
    create_analysis,
    get_analysis,
    initialize_database,
    list_analyses,
)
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
initialize_database()
logger = logging.getLogger(__name__)


@app.middleware("http")
async def prevent_frontend_cache(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path in {
        "/",
        "/upload",
        "/workflow",
        "/results",
        "/analytics",
        "/analysis-detail",
        "/style.css",
        "/app.js",
    } or path.startswith("/analysis/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.get("/api/health")
@app.get("/health")
def health():
    return {
        "status": "ok",
        "message": "VigilantAI API is running",
        "detection": detector_status(),
    }


@app.post("/upload")
@app.post("/api/upload")
async def upload_file(file: UploadFile = File(...)):
    saved = await save_validated_upload(file)
    return {
        "message": "File uploaded and validated. No AI analysis was performed.",
        "filename": saved["filename"],
        "media_type": saved["media_type"],
        "size_bytes": saved["size_bytes"],
    }


@app.post("/api/analyze")
async def analyze_media(file: UploadFile = File(...)):
    saved = await save_validated_upload(file)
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
    )
    return {"items": items, "count": len(items)}


@app.get("/api/results/{analysis_id}")
def result_detail(analysis_id: str):
    record = get_analysis(analysis_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")
    return record


@app.get("/api/results/{analysis_id}/annotated")
def annotated_result(analysis_id: str, download: bool = False):
    record = get_analysis(analysis_id)
    if record is None or not record["annotated_filename"]:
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
async def analysis_report_pdf(analysis_id: str):
    record = get_analysis(analysis_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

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
    )


@app.get("/api/workflow/{analysis_id}")
def workflow(analysis_id: str):
    record = get_analysis(analysis_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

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


@app.get("/analysis/{analysis_id}", include_in_schema=False)
def analysis_detail_page(analysis_id: str):
    if get_analysis(analysis_id) is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")
    return FileResponse(FRONTEND_DIR / "analysis-detail.html")


@app.get("/analysis-detail", include_in_schema=False)
def analysis_detail_query_page(id: str | None = None):
    if not id or get_analysis(id) is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")
    return FileResponse(FRONTEND_DIR / "analysis-detail.html")


app.mount("/", StaticFiles(directory=FRONTEND_DIR), name="frontend")
