from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]


def test_persistent_storage_paths_resolve_from_environment(tmp_path):
    data_dir = tmp_path / "persistent-data"
    env = os.environ.copy()
    env.update({
        "VIGILANTAI_DATA_DIR": str(data_dir),
        "VIGILANTAI_DATABASE_PATH": str(data_dir / "db" / "vigilantai.sqlite3"),
        "VIGILANTAI_RESULTS_DIR": str(data_dir / "results"),
        "VIGILANTAI_MEDIA_UPLOAD_DIR": str(data_dir / "media"),
        "VIGILANTAI_DOCUMENT_UPLOAD_DIR": str(data_dir / "documents"),
        "VIGILANTAI_EXTRACTED_DIR": str(data_dir / "extracted"),
        "VIGILANTAI_VECTOR_STORE_DIR": str(data_dir / "chroma"),
        "VIGILANTAI_ANNOTATED_DIR": str(data_dir / "annotated"),
    })
    script = (
        "import json; from backend import config; "
        "print(json.dumps({key: str(getattr(config, key)) for key in ("
        "'DATA_DIR','DATABASE_PATH','RESULTS_DIR','MEDIA_UPLOAD_DIR',"
        "'DOCUMENT_UPLOAD_DIR','EXTRACTED_DIR','VECTOR_STORE_DIR','ANNOTATED_DIR')}))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    paths = json.loads(result.stdout)
    assert paths == {
        "DATA_DIR": str(data_dir),
        "DATABASE_PATH": str(data_dir / "db" / "vigilantai.sqlite3"),
        "RESULTS_DIR": str(data_dir / "results"),
        "MEDIA_UPLOAD_DIR": str(data_dir / "media"),
        "DOCUMENT_UPLOAD_DIR": str(data_dir / "documents"),
        "EXTRACTED_DIR": str(data_dir / "extracted"),
        "VECTOR_STORE_DIR": str(data_dir / "chroma"),
        "ANNOTATED_DIR": str(data_dir / "annotated"),
    }


def test_live_health_check_does_not_initialize_detection_model(monkeypatch):
    from backend import main

    monkeypatch.setattr(main, "detector_status", lambda: (_ for _ in ()).throw(AssertionError("model was loaded")))
    assert main.health_live() == {
        "status": "ok",
        "message": "VigilantAI API process is responding",
    }


def test_live_health_endpoint_is_public():
    from fastapi.testclient import TestClient
    from backend.main import app

    response = TestClient(app).get("/api/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_database_initializer_creates_custom_database_parent(monkeypatch, tmp_path):
    from backend import database

    custom_db = tmp_path / "mounted" / "sqlite" / "vigilantai.sqlite3"
    monkeypatch.setattr(database, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(database, "DATABASE_PATH", custom_db)
    monkeypatch.setattr(database, "MEDIA_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(database, "DOCUMENT_UPLOAD_DIR", tmp_path / "uploads" / "documents")
    database.initialize_database()
    assert custom_db.is_file()
