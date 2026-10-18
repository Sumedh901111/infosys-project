
from pathlib import Path
from datetime import date
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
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

app = FastAPI(title="VigilantAI Workplace Safety")

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
initialize_database()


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
        }
    )
    return {
        "analysis_id": record["analysis_id"],
        "status": record["status"],
        "message": "PPE inference completed successfully.",
        "media_type": record["media_type"],
        "size_bytes": record["size_bytes"],
        "detections": record["detections"],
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
def annotated_result(analysis_id: str):
    record = get_analysis(analysis_id)
    if record is None or not record["annotated_filename"]:
        raise HTTPException(status_code=404, detail="Annotated output not found.")

    filename = Path(record["annotated_filename"]).name
    if filename != record["annotated_filename"]:
        raise HTTPException(status_code=404, detail="Annotated output not found.")
    annotated_path = ANNOTATED_DIR / filename
    if not annotated_path.is_file():
        raise HTTPException(status_code=404, detail="Annotated output not found.")
    return FileResponse(annotated_path, media_type="image/jpeg")


@app.get("/api/analytics")
def analytics():
    return analytics_summary()


@app.get("/api/workflow/{analysis_id}")
def workflow(analysis_id: str):
    record = get_analysis(analysis_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    inference_status = record["status"]
    succeeded = inference_status == "completed"
    return {
        "analysis_id": record["analysis_id"],
        "status": inference_status,
        "error": record["error"],
        "created_at": record["created_at"],
        "steps": [
            {"name": "Media upload", "status": "completed"},
            {"name": "File validation", "status": "completed"},
            {"name": "Media decoding", "status": "completed"},
            {"name": "YOLOv8 PPE inference", "status": inference_status},
            {
                "name": "Safety-rule evaluation",
                "status": "not_configured",
            },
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


app.mount("/", StaticFiles(directory=FRONTEND_DIR), name="frontend")
