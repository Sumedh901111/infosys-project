from __future__ import annotations

from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile

from backend.database import save_document_record
from backend.repositories import normalize_category

from .config import ALLOWED_EXTENSIONS, MAX_FILE_SIZE, UPLOAD_DIR


def validate_document_file(filename: str | None, content: bytes) -> str:
    original_name = Path(filename or "").name or "document"
    extension = Path(original_name).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported file type. Upload PDF, DOCX, or TXT.")

    if not content:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="File exceeds the 20 MB limit.")

    if extension == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF file.")

    if extension == ".docx":
        try:
            with ZipFile(BytesIO(content)) as archive:
                if "[Content_Types].xml" not in archive.namelist() or "word/document.xml" not in archive.namelist():
                    raise HTTPException(status_code=400, detail="Invalid DOCX document.")
        except BadZipFile as exc:
            raise HTTPException(status_code=400, detail="Invalid DOCX file.") from exc

    if extension == ".txt":
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="TXT file must use UTF-8 encoding.") from exc

    return extension


async def save_uploaded_document(
    file: UploadFile,
    owner_uid: str,
    *,
    repository_id: str | None = None,
    category: str | None = None,
    title: str | None = None,
) -> dict:
    original_name = Path(file.filename or "").name
    if not original_name or original_name in {".", ".."}:
        raise HTTPException(status_code=400, detail="A valid filename is required.")

    content = await file.read(MAX_FILE_SIZE + 1)
    extension = validate_document_file(original_name, content)
    stored_name = f"{uuid4().hex}{extension}"
    destination = UPLOAD_DIR / stored_name
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    try:
        with destination.open("xb") as output:
            output.write(content)
    finally:
        await file.close()

    try:
        resolved_category = normalize_category(category)
    except ValueError as error:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(error)) from error

    try:
        record = save_document_record({
            "stored_name": stored_name,
            "original_filename": original_name,
            "file_type": extension[1:].upper(),
            "size_bytes": len(content),
            "indexed": False,
            "owner_uid": owner_uid,
            "repository_id": repository_id,
            "category": resolved_category,
            "title": (title or "").strip() or Path(original_name).stem,
            "processing_status": "uploaded",
            "indexing_status": "not_indexed",
        })
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    return {
        "message": "Document uploaded and validated successfully.",
        "document_id": stored_name.split(".")[0],
        "filename": original_name,
        "original_filename": original_name,
        "stored_name": stored_name,
        "file_type": extension[1:].upper(),
        "size_bytes": len(content),
        "repository_id": record.get("repository_id"),
        "category": record.get("category"),
        "title": record.get("title"),
        "status": "uploaded",
        "processing_status": "uploaded",
        "path": str(destination),
    }


def validate_stored_document(stored_name: str) -> Path:
    if Path(stored_name).name != stored_name:
        raise HTTPException(status_code=400, detail="Invalid document filename.")

    file_path = UPLOAD_DIR / stored_name
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Uploaded document not found.")
    return file_path
