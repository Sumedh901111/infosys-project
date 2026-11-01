from pathlib import Path
from uuid import uuid4

import cv2
from fastapi import HTTPException, UploadFile
from PIL import Image

BASE_DIR = Path(__file__).resolve().parents[2]
UPLOAD_DIR = BASE_DIR / "uploads"
MAX_FILE_SIZE = 50 * 1024 * 1024

IMAGE_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov"}


def _safe_original_name(filename: str | None) -> str:
    normalized = (filename or "upload").replace("\\", "/")
    return Path(normalized).name or "upload"


async def save_validated_upload(file: UploadFile) -> dict:
    original_filename = _safe_original_name(file.filename)
    extension = Path(original_filename).suffix.lower()

    if extension not in IMAGE_FORMATS and extension not in VIDEO_EXTENSIONS:
        await file.close()
        raise HTTPException(
            status_code=400,
            detail="Unsupported file. Upload JPG, JPEG, PNG, WEBP, MP4, AVI or MOV.",
        )

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    file_id = uuid4().hex
    temp_path = UPLOAD_DIR / f".{file_id}.tmp{extension}"
    final_path = UPLOAD_DIR / f"{file_id}{extension}"
    size = 0

    try:
        with temp_path.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail="File is too large. Maximum size is 50 MB.",
                    )
                output.write(chunk)

        if size == 0:
            raise HTTPException(status_code=400, detail="The uploaded file is empty.")

        if extension in IMAGE_FORMATS:
            try:
                with Image.open(temp_path) as image:
                    actual_format = image.format
                    image.verify()
            except Exception as error:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid or corrupted image.",
                ) from error

            if actual_format != IMAGE_FORMATS[extension]:
                raise HTTPException(
                    status_code=400,
                    detail="Image content does not match its file extension.",
                )
            media_type = "image"
        else:
            capture = cv2.VideoCapture(str(temp_path))
            try:
                opened = capture.isOpened()
                readable, frame = capture.read()
            finally:
                capture.release()

            if not opened or not readable or frame is None:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid, corrupted or unreadable video.",
                )
            media_type = "video"

        temp_path.replace(final_path)
        return {
            "original_filename": original_filename,
            "filename": final_path.name,
            "media_type": media_type,
            "size_bytes": size,
            "path": final_path,
        }
    except HTTPException:
        temp_path.unlink(missing_ok=True)
        raise
    except Exception as error:
        temp_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while processing the upload.",
        ) from error
    finally:
        await file.close()
