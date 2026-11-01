import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
UPLOAD_DIR = BASE_DIR / "uploads" / "documents"
EXTRACTED_DIR = BASE_DIR / "extracted"
VECTOR_STORE_DIR = Path(
    os.environ.get("VIGILANTAI_VECTOR_STORE_DIR", str(BASE_DIR / "vector_store"))
).expanduser().resolve()

MAX_FILE_SIZE = 20 * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}


def ensure_document_directories() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    VECTOR_STORE_DIR.mkdir(parents=True, exist_ok=True)
