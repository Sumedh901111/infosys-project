from backend.config import DOCUMENT_UPLOAD_DIR as UPLOAD_DIR
from backend.config import EXTRACTED_DIR, VECTOR_STORE_DIR

MAX_FILE_SIZE = 20 * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}


def ensure_document_directories() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    VECTOR_STORE_DIR.mkdir(parents=True, exist_ok=True)
