import os
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from backend.config import MEDIA_UPLOAD_DIR as UPLOAD_DIR
MAX_FILE_SIZE = int(os.getenv("VIGILANTAI_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
MAX_IMAGE_PIXELS = int(os.getenv("VIGILANTAI_MAX_IMAGE_PIXELS", "20000000"))
MAX_IMAGE_DIMENSION = int(os.getenv("VIGILANTAI_MAX_IMAGE_DIMENSION", "8192"))
MAX_VIDEO_SECONDS = float(os.getenv("VIGILANTAI_MAX_VIDEO_SECONDS", "60"))
MAX_VIDEO_SAMPLES = max(1, int(os.getenv("VIGILANTAI_MAX_VIDEO_SAMPLES", "180")))
VIDEO_FRAME_INTERVAL = max(1, int(os.getenv("VIDEO_FRAME_INTERVAL", "5")))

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
                        detail=f"File is too large. Maximum size is {MAX_FILE_SIZE // (1024 * 1024)} MB.",
                    )
                output.write(chunk)

        if size == 0:
            raise HTTPException(status_code=400, detail="The uploaded file is empty.")

        if extension in IMAGE_FORMATS:
            try:
                from PIL import Image

                with Image.open(temp_path) as image:
                    actual_format = image.format
                    width, height = image.size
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
            if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION or width * height > MAX_IMAGE_PIXELS:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"Image dimensions are too large. Maximum is {MAX_IMAGE_DIMENSION}px "
                        f"per side and {MAX_IMAGE_PIXELS:,} total pixels."
                    ),
                )
            media_type = "image"
        else:
            import cv2

            capture = cv2.VideoCapture(str(temp_path))
            try:
                opened = capture.isOpened()
                fps = capture.get(cv2.CAP_PROP_FPS) if opened else 0
                frame_count = capture.get(cv2.CAP_PROP_FRAME_COUNT) if opened else 0
                duration = frame_count / fps if fps and fps > 0 and frame_count > 0 else None
                width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)) if opened else 0
                height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)) if opened else 0
                readable, frame = capture.read()
            finally:
                capture.release()

            if not opened or not readable or frame is None:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid, corrupted or unreadable video.",
                )
            if duration is not None and duration > MAX_VIDEO_SECONDS:
                raise HTTPException(
                    status_code=413,
                    detail=f"Video is too long. Maximum duration is {MAX_VIDEO_SECONDS:g} seconds.",
                )
            sampled_frames = (int(frame_count) + VIDEO_FRAME_INTERVAL - 1) // VIDEO_FRAME_INTERVAL
            if sampled_frames > MAX_VIDEO_SAMPLES:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"Video requires {sampled_frames} sampled frames; maximum is "
                        f"{MAX_VIDEO_SAMPLES}. Upload a shorter clip or increase VIDEO_FRAME_INTERVAL."
                    ),
                )
            if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION or width * height > MAX_IMAGE_PIXELS:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"Video frame dimensions are too large. Maximum is {MAX_IMAGE_DIMENSION}px "
                        f"per side and {MAX_IMAGE_PIXELS:,} total pixels."
                    ),
                )
            del frame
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
