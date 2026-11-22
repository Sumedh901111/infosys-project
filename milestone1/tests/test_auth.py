from __future__ import annotations

import importlib
import json
import logging
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth

from backend import auth
from backend.documind import vector_store


def _fake_firebase_sdk(monkeypatch, key_path: Path, *, existing_app=None):
    state = {"app": existing_app}
    counts = {"initialize": 0, "lookup": 0}
    state_lock = Lock()

    class FakeFirebaseAuth:
        @staticmethod
        def get_user_by_email(email, app):
            with state_lock:
                counts["lookup"] += 1
            time.sleep(0.02)
            assert email == "admin@example.test"
            return SimpleNamespace(uid="admin-uid")

    class FakeCredentials:
        @staticmethod
        def Certificate(path):
            credential = json.loads(Path(path).read_text(encoding="utf-8"))
            required = {"type", "project_id", "private_key", "client_email"}
            if not required.issubset(credential) or credential["type"] != "service_account":
                raise ValueError("Invalid service-account credential")
            return SimpleNamespace(project_id=credential["project_id"])

    fake_sdk = ModuleType("firebase_admin")
    fake_sdk.auth = FakeFirebaseAuth
    fake_sdk.credentials = FakeCredentials

    def get_app():
        if state["app"] is None:
            raise ValueError("The default Firebase app does not exist")
        return state["app"]

    def initialize_app(_credential):
        with state_lock:
            counts["initialize"] += 1
            if state["app"] is not None:
                raise ValueError("The default Firebase app already exists")
            state["app"] = SimpleNamespace(project_id="test-project")
            return state["app"]

    fake_sdk.get_app = get_app
    fake_sdk.initialize_app = initialize_app
    monkeypatch.setitem(sys.modules, "firebase_admin", fake_sdk)
    monkeypatch.setenv("FIREBASE_SA_KEY_PATH", str(key_path))
    monkeypatch.setenv("FIREBASE_ADMIN_EMAIL", "admin@example.test")
    monkeypatch.delenv("FIREBASE_ADMIN_UID", raising=False)
    monkeypatch.setattr(auth, "_firebase_app", None)
    monkeypatch.setattr(auth, "_admin_uid", None)
    monkeypatch.setattr(auth, "_initialisation_error", None)
    return counts


def _make_key_file(tmp_path: Path) -> Path:
    key_path = tmp_path / "service-account.json"
    key_path.write_text(json.dumps({
        "type": "service_account",
        "project_id": "test-project",
        "private_key_id": "test-key-id",
        "private_key": "-----BEGIN PRIVATE KEY-----\\nfake-key-material\\n-----END PRIVATE KEY-----",
        "client_email": "firebase-admin@example.test",
    }), encoding="utf-8")
    key_path.chmod(0o600)
    return key_path


def test_firebase_initialization_is_repeated_and_thread_safe(monkeypatch, tmp_path):
    key_path = _make_key_file(tmp_path)
    counts = _fake_firebase_sdk(monkeypatch, key_path)
    workers = 12
    start = Barrier(workers)

    def initialize():
        start.wait(timeout=5)
        return auth.is_auth_enabled()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(lambda _: initialize(), range(workers)))

    auth._init_firebase()
    assert results == [True] * workers
    assert auth.get_admin_uid() == "admin-uid"
    assert counts == {"initialize": 1, "lookup": 1}


def test_firebase_initialization_reuses_matching_default_app(monkeypatch, tmp_path):
    key_path = _make_key_file(tmp_path)
    existing_app = SimpleNamespace(project_id="test-project")
    counts = _fake_firebase_sdk(monkeypatch, key_path, existing_app=existing_app)

    assert auth.is_auth_enabled()
    assert auth._firebase_app is existing_app
    assert counts == {"initialize": 0, "lookup": 1}


def test_local_service_account_file_requires_owner_only_permissions(monkeypatch, tmp_path):
    key_path = _make_key_file(tmp_path)
    key_path.chmod(0o644)
    counts = _fake_firebase_sdk(monkeypatch, key_path)

    assert auth.is_auth_enabled() is False
    assert "permissions must be owner-only" in auth._initialisation_error
    assert counts == {"initialize": 0, "lookup": 0}


def test_render_secret_file_uses_platform_managed_permissions(monkeypatch, tmp_path):
    secrets_dir = tmp_path / "etc" / "secrets"
    secrets_dir.mkdir(parents=True)
    key_path = secrets_dir / "firebase-service-account.json"
    key_path.write_text(json.dumps({
        "type": "service_account",
        "project_id": "test-project",
        "private_key_id": "render-key-id",
        "private_key": "-----BEGIN PRIVATE KEY-----\\nrender-key-material\\n-----END PRIVATE KEY-----",
        "client_email": "firebase-admin@example.test",
    }), encoding="utf-8")
    key_path.chmod(0o644)
    monkeypatch.setattr(auth, "RENDER_SECRETS_DIR", secrets_dir)
    counts = _fake_firebase_sdk(monkeypatch, key_path)

    assert auth.is_auth_enabled() is True
    assert counts == {"initialize": 1, "lookup": 1}


def test_invalid_service_account_credentials_are_not_logged(monkeypatch, tmp_path, caplog):
    key_path = _make_key_file(tmp_path)
    counts = _fake_firebase_sdk(monkeypatch, key_path)
    secret_marker = "do-not-log-private-key"

    class InvalidCredentials:
        @staticmethod
        def Certificate(_path):
            raise ValueError(secret_marker)

    monkeypatch.setitem(sys.modules["firebase_admin"].__dict__, "credentials", InvalidCredentials)
    caplog.set_level(logging.ERROR, logger=auth.__name__)

    assert auth.is_auth_enabled() is False
    assert "ValueError" in auth._initialisation_error
    assert secret_marker not in caplog.text
    assert counts == {"initialize": 0, "lookup": 0}


def test_admin_email_is_required_and_no_maintainer_fallback_is_used(monkeypatch, tmp_path):
    key_path = _make_key_file(tmp_path)
    monkeypatch.setenv("FIREBASE_SA_KEY_PATH", str(key_path))
    monkeypatch.delenv("FIREBASE_ADMIN_EMAIL", raising=False)
    monkeypatch.setattr(auth, "_firebase_app", None)
    monkeypatch.setattr(auth, "_admin_uid", None)
    monkeypatch.setattr(auth, "_initialisation_error", None)

    assert auth.is_auth_enabled() is False
    assert "FIREBASE_ADMIN_EMAIL" in auth._initialisation_error


def test_firebase_web_config_is_served_from_environment(monkeypatch):
    from backend.main import app

    monkeypatch.setenv("FIREBASE_WEB_API_KEY", "public-web-key")
    monkeypatch.setenv("FIREBASE_AUTH_DOMAIN", "example.firebaseapp.com")
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "example-project")
    response = TestClient(app).get("/firebase-config.json")
    assert response.status_code == 200
    assert response.json() == {
        "apiKey": "public-web-key",
        "authDomain": "example.firebaseapp.com",
        "projectId": "example-project",
    }
    assert response.headers["cache-control"] == "no-store"


def test_firebase_web_config_uses_public_static_file_as_local_fallback(monkeypatch):
    from backend import main

    for name in ("FIREBASE_WEB_API_KEY", "FIREBASE_AUTH_DOMAIN", "FIREBASE_PROJECT_ID"):
        monkeypatch.delenv(name, raising=False)
    response = TestClient(main.app).get("/firebase-config.json")
    assert response.status_code == 200
    config = response.json()
    assert set(config) == {"apiKey", "authDomain", "projectId"}
    assert all(config.values())
    assert "private_key" not in config
    assert response.headers["cache-control"] == "no-store"


def test_login_page_can_fetch_configuration_from_existing_endpoint(monkeypatch):
    from backend import main

    for name in ("FIREBASE_WEB_API_KEY", "FIREBASE_AUTH_DOMAIN", "FIREBASE_PROJECT_ID"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(main.app) as client:
        login = client.get("/login")
        config = client.get("/firebase-config.json")
    assert login.status_code == config.status_code == 200
    assert 'firebase.initializeApp({' in login.text
    assert 'fetch("/firebase-config.json")' in login.text
    assert config.json()["projectId"]


def test_firebase_web_config_fails_closed_when_unconfigured(monkeypatch, tmp_path):
    from backend import main
    from fastapi.testclient import TestClient
    from pathlib import Path

    for name in ("FIREBASE_WEB_API_KEY", "FIREBASE_AUTH_DOMAIN", "FIREBASE_PROJECT_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(main, "FRONTEND_DIR", Path(tmp_path))
    response = TestClient(main.app).get("/firebase-config.json")
    assert response.status_code == 503


def test_verify_id_token_accepts_valid_token(monkeypatch):
    claims = {"uid": "user-uid", "email": "user@example.test"}
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(firebase_auth, "verify_id_token", lambda token, app: claims)

    assert auth.verify_id_token("valid-token") == claims


@pytest.mark.parametrize(
    ("firebase_error", "detail"),
    [
        (firebase_auth.InvalidIdTokenError("invalid"), "Invalid authentication token."),
        (firebase_auth.ExpiredIdTokenError("expired", None), "Token has expired. Please sign in again."),
    ],
)
def test_verify_id_token_rejects_invalid_and_expired_tokens(
    monkeypatch, firebase_error, detail
):
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)

    def reject_token(_token, app):
        raise firebase_error

    monkeypatch.setattr(firebase_auth, "verify_id_token", reject_token)
    with pytest.raises(HTTPException) as error:
        auth.verify_id_token("bad-token")
    assert error.value.status_code == 401
    assert error.value.detail == detail


def _load_api_module_without_opening_chroma():
    original_is_ready = vector_store.is_ready
    vector_store.is_ready = lambda: True
    try:
        module = importlib.import_module("backend.main")
    finally:
        vector_store.is_ready = original_is_ready
    module.is_ready = original_is_ready
    return module


@pytest.fixture
def api_client(monkeypatch):
    api = _load_api_module_without_opening_chroma()
    monkeypatch.setattr(api, "ensure_vector_store_ready", lambda: None)
    monkeypatch.setattr(api, "ownership_schema_ready", lambda: True)
    with TestClient(api.app) as client:
        yield api, client


def test_login_route_and_query_destination(api_client):
    _api, client = api_client
    response = client.get("/login?redirect=%2Fanalysis%2Fabc%3Ftab%3Devents")
    assert response.status_code == 200
    assert "Sign in with Google" in response.text
    assert 'get("redirect")' in response.text
    assert "window.location.href = getSafeRedirect()" in response.text


def test_analysis_detail_html_shell_is_navigable_but_analysis_data_stays_protected(api_client):
    _api, client = api_client
    page = client.get("/analysis-detail?id=private-analysis")
    assert page.status_code == 200
    assert 'data-page="analysis-detail"' in page.text

    protected_data = client.get("/api/results/private-analysis")
    assert protected_data.status_code == 401


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("?redirect=%2Fanalysis%2Fabc%3Ftab%3Devents", "/analysis/abc?tab=events"),
        ("?redirect=https%3A%2F%2Fevil.example%2F", "/"),
    ],
)
def test_login_redirect_destination_is_safe(search, expected):
    login_html = Path("frontend/login.html").read_text(encoding="utf-8")
    function_start = login_html.index("        function getSafeRedirect() {")
    function_end = login_html.index("\n        }", function_start) + len("\n        }")
    function_source = login_html[function_start:function_end]
    script = (
        f'const window = {{ location: {{ search: {search!r}, '
        'origin: "https://vigilantai.test" } };\n'
        f"{function_source}\n"
        "process.stdout.write(getSafeRedirect());"
    )
    result = subprocess.run(
        ["node", "-e", script], check=True, capture_output=True, text=True
    )
    assert result.stdout == expected


def test_auth_status_verify_and_private_api_authentication(monkeypatch, api_client):
    api, client = api_client
    monkeypatch.setattr(api, "is_auth_enabled", lambda: True)
    status = client.get("/api/auth/status")
    assert status.status_code == 200
    assert status.json() == {"auth_required": True, "auth_enabled": True, "ownership_ready": True}

    claims = {"uid": "admin-uid", "email": "admin@example.test"}
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(firebase_auth, "verify_id_token", lambda token, app: claims)
    verified = client.post("/api/auth/verify", headers={"Authorization": "Bearer valid-token"})
    assert verified.status_code == 200
    assert verified.json()["uid"] == "admin-uid"
    assert verified.json()["role"] == "admin"

    private_response = client.get("/api/results")
    assert private_response.status_code == 401

    monkeypatch.setattr(api, "total_chunks", lambda owner_uid: 0)
    ask_response = client.post(
        "/api/knowledge/ask",
        headers={"Authorization": "Bearer test-id-token"},
        json={"query": "What does the safety policy require?"},
    )
    assert ask_response.status_code == 200
    assert ask_response.json()["answer"] == "No indexed documents are available."


def test_openapi_exposes_firebase_bearer_for_protected_operations(api_client):
    _api, client = api_client

    assert client.get("/api/health").status_code == 200
    unauthenticated_ask = client.post(
        "/api/knowledge/ask",
        json={"query": "What does the safety policy require?"},
    )
    assert unauthenticated_ask.status_code == 401
    unauthenticated_assistant = client.post(
        "/api/safety-assistant",
        data={"query": "What PPE is required?"},
    )
    assert unauthenticated_assistant.status_code == 401

    docs_response = client.get("/docs")
    assert docs_response.status_code == 200
    assert "swagger-ui" in docs_response.text

    schema_response = client.get("/openapi.json")
    assert schema_response.status_code == 200
    schema = schema_response.json()
    assert schema["components"]["securitySchemes"]["FirebaseBearer"] == {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "Paste a Firebase ID token; Swagger UI adds the Bearer prefix.",
    }

    operations = schema["paths"]
    assert "security" not in operations["/api/health"]["get"]
    assert "security" not in operations["/api/auth/status"]["get"]
    assert operations["/api/auth/verify"]["post"]["security"] == [
        {"FirebaseBearer": []}
    ]
    assert operations["/api/knowledge/ask"]["post"]["security"] == [
        {"FirebaseBearer": []}
    ]
    assert operations["/api/analyze-with-policy"]["post"]["security"] == [
        {"FirebaseBearer": []}
    ]
    assert operations["/api/safety-assistant"]["post"]["security"] == [
        {"FirebaseBearer": []}
    ]


def test_document_upload_response_does_not_expose_filesystem_path(monkeypatch, api_client):
    api, client = api_client
    claims = {"uid": "admin-uid", "email": "admin@example.test"}
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(firebase_auth, "verify_id_token", lambda token, app: claims)

    async def fake_upload(_file, owner_uid, **_kwargs):
        assert owner_uid == "admin-uid"
        return {
            "stored_name": "opaque-document-id.txt",
            "filename": "policy.txt",
            "path": "/private/server/path/policy.txt",
        }

    monkeypatch.setattr(api, "save_uploaded_document", fake_upload)
    response = client.post(
        "/api/documents/upload",
        headers={"Authorization": "Bearer valid-token"},
        files={"file": ("policy.txt", b"test", "text/plain")},
    )

    assert response.status_code == 200
    assert response.json()["stored_name"] == "opaque-document-id.txt"
    assert "path" not in response.json()
    assert "/private/server/path" not in response.text


def test_second_user_cannot_access_admin_analysis_or_document_routes(monkeypatch, api_client):
    api, client = api_client
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(
        auth,
        "verify_id_token",
        lambda token: {"uid": "second-user-uid", "email": "second@example.test"},
    )
    monkeypatch.setattr(api, "get_analysis", lambda analysis_id: {
        "analysis_id": analysis_id,
        "owner_uid": "admin-uid",
        "annotated_filename": "private-annotation.jpg",
    })
    monkeypatch.setattr(api, "get_document_record", lambda stored_name: {
        "stored_name": stored_name,
        "owner_uid": "admin-uid",
    })

    headers = {"Authorization": "Bearer second-user-token"}
    paths = [
        ("GET", "/api/results/admin-analysis"),
        ("GET", "/api/results/admin-analysis/annotated"),
        ("GET", "/api/results/admin-analysis/original"),
        ("GET", "/api/results/admin-analysis/report.pdf"),
        ("GET", "/api/documents/admin-document.txt/text"),
        ("GET", "/api/documents/admin-document.txt/chunks"),
        ("POST", "/api/documents/admin-document.txt/index"),
    ]
    for method, path in paths:
        response = client.request(method, path, headers=headers)
        assert response.status_code == 403, (path, response.text)


def test_original_media_route_streams_only_the_owned_saved_file(monkeypatch, tmp_path, api_client):
    api, client = api_client
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "stored-image.jpg").write_bytes(b"image-bytes")
    monkeypatch.setattr(api, "MEDIA_UPLOAD_DIR", media_dir)
    monkeypatch.setattr(api, "get_analysis", lambda _analysis_id: {
        "analysis_id": "owned-analysis",
        "owner_uid": "worker-uid",
        "stored_filename": "stored-image.jpg",
        "original_filename": "worksite.jpg",
    })
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(auth, "verify_id_token", lambda _token: {"uid": "worker-uid"})

    response = client.get(
        "/api/results/owned-analysis/original",
        headers={"Authorization": "Bearer worker-token"},
    )
    assert response.status_code == 200
    assert response.content == b"image-bytes"
    assert 'filename="worksite.jpg"' in response.headers["content-disposition"]


def test_semantic_search_preserves_full_chunks_and_ranks_all_formats(monkeypatch, api_client):
    api, client = api_client
    monkeypatch.setattr(auth, "_firebase_app", object())
    monkeypatch.setattr(auth, "_admin_uid", "admin-uid")
    monkeypatch.setattr(auth, "_init_firebase", lambda: None)
    monkeypatch.setattr(
        auth,
        "verify_id_token",
        lambda token: {"uid": "admin-uid", "email": "admin@example.test"},
    )
    hits = [
        {
            "chunk_id": "pdf-chunk",
            "stored_name": "policy.pdf",
            "original_filename": "policy.pdf",
            "page": 2,
            "chunk_index": 1,
            "distance": 0.2,
            "similarity": 0.8,
            "text": "Full PDF passage from the stored chunk.",
        },
        {
            "chunk_id": "docx-chunk",
            "stored_name": "policy.docx",
            "original_filename": "policy.docx",
            "page": None,
            "chunk_index": 3,
            "distance": 0.1,
            "similarity": 0.9,
            "text": "Full DOCX passage from the stored chunk.",
        },
        {
            "chunk_id": "txt-chunk",
            "stored_name": "policy.txt",
            "original_filename": "policy.txt",
            "page": None,
            "chunk_index": 0,
            "distance": 0.05,
            "similarity": 0.95,
            "text": "Full TXT passage from the stored chunk.",
        },
    ]
    monkeypatch.setattr(api, "total_chunks", lambda owner_uid=None: len(hits))
    monkeypatch.setattr(api, "is_ready", lambda: True)
    monkeypatch.setattr(api, "embed_query", lambda _query: [0.0])
    monkeypatch.setattr(api, "vector_search", lambda *args, **kwargs: hits)

    response = client.post(
        "/api/knowledge/search",
        headers={"Authorization": "Bearer admin-token"},
        json={"query": "fall protection", "top_k": 5},
    )

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [item["stored_name"] for item in results] == ["policy.txt", "policy.docx", "policy.pdf"]
    assert [item["text"] for item in results] == [
        "Full TXT passage from the stored chunk.",
        "Full DOCX passage from the stored chunk.",
        "Full PDF passage from the stored chunk.",
    ]
    assert results[0]["chunk_index"] == 0 and results[0]["page"] is None
    assert results[1]["chunk_index"] == 3 and results[1]["page"] is None
    assert results[2]["chunk_index"] == 1 and results[2]["page"] == 2
