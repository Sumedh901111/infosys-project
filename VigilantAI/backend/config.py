"""Environment-based runtime paths shared by the VigilantAI services."""

from __future__ import annotations

import os
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]


def _path_from_env(name: str, default: Path, *aliases: str) -> Path:
    value = next(
        (
            os.environ.get(key, "").strip()
            for key in (name, *aliases)
            if os.environ.get(key, "").strip()
        ),
        "",
    )
    path = Path(value).expanduser() if value else default
    if not path.is_absolute():
        path = PROJECT_DIR / path
    return path.resolve()


DATA_DIR = _path_from_env("VIGILANTAI_DATA_DIR", PROJECT_DIR)
RESULTS_DIR = _path_from_env("VIGILANTAI_RESULTS_DIR", DATA_DIR / "results")
DATABASE_PATH = _path_from_env("VIGILANTAI_DATABASE_PATH", RESULTS_DIR / "vigilantai.sqlite3")
MEDIA_UPLOAD_DIR = _path_from_env(
    "VIGILANTAI_MEDIA_UPLOAD_DIR",
    DATA_DIR / "uploads",
    "VIGILANTAI_UPLOAD_DIR",
)
DOCUMENT_UPLOAD_DIR = _path_from_env(
    "VIGILANTAI_DOCUMENT_UPLOAD_DIR",
    MEDIA_UPLOAD_DIR / "documents",
)
EXTRACTED_DIR = _path_from_env("VIGILANTAI_EXTRACTED_DIR", DATA_DIR / "extracted")
VECTOR_STORE_DIR = _path_from_env("VIGILANTAI_VECTOR_STORE_DIR", DATA_DIR / "vector_store")
ANNOTATED_DIR = _path_from_env("VIGILANTAI_ANNOTATED_DIR", RESULTS_DIR / "annotated")
