# VigilantAI

VigilantAI combines the original workplace PPE media-analysis workflow with a modular Document Intelligence workspace. Milestone 1 remains the main application; document processing is provided by `backend/documind`.

## Requirements

- Python 3.12.16 (the production target selected to satisfy ChromaDB 0.5.x's NumPy `<2` dependency)
- The Milestone 1 virtual environment at `milestone1/.venv`
- `milestone1/yolov8n.pt` for local PPE detection

## Setup

From the `milestone1` directory, create or activate the project environment and install the merged PPE and Document Intelligence dependencies:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` and configure the Firebase Admin credentials, Firebase web configuration, and Groq API key. Keep the Firebase service-account key outside the repository and restrict it to owner-only permissions (`chmod 600`). `FIREBASE_WEB_API_KEY` is the Firebase browser key and is intentionally returned by `/firebase-config.json`; it is not a server credential. The PPE checkpoint can be selected with `PPE_MODEL_PATH`; the default is the trained checkpoint under `runs/`.

The first semantic indexing/search operation may download the configured SentenceTransformer model if it is not already cached. Set `HF_HOME` to a persistent path on cloud hosts to retain that model cache across restarts.

## Run

From the `milestone1` directory:

```bash
source .venv/bin/activate
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. The existing PPE pages remain available, and Document Intelligence is at `http://127.0.0.1:8000/documents`.

## Document Intelligence

The document workspace supports PDF, DOCX, and UTF-8 TXT files up to 20 MB. Uploaded files receive a generated `stored_name`; the frontend uses that exact value for extraction and indexing requests. Extracted JSON is stored under `extracted/`, uploaded documents under `uploads/documents/`, and persistent ChromaDB data under `vector_store/`.

The document API supports repository CRUD and document filters:

- `GET /api/repositories`, `POST /api/repositories`, `DELETE /api/repositories/{repository_id}`
- `POST /api/documents/upload`
- `GET /api/documents?repository_id=...&category=...&file_type=...&status=...&title=...`
- `GET /api/documents/{stored_name}/download` and `DELETE /api/documents/{stored_name}`
- `POST /api/documents/{stored_name}/extract`
- `GET /api/documents/{stored_name}/text`
- `POST /api/documents/{stored_name}/index`
- `POST /api/documents/index-all`
- `GET /api/documents/{stored_name}/chunks`
- `GET /api/knowledge/stats`
- `POST /api/knowledge/search` for semantic or keyword search with optional repository/category filters
- `POST /api/knowledge/rebuild` to rebuild the caller's index after explicit confirmation
- `GET /api/search?q=...` for the standalone keyword-search endpoint

PDF extraction uses PyMuPDF and preserves page/section references; DOCX extraction uses python-docx and retains headings and tables where available. Image-only PDFs are marked `ocr_required`; OCR is not performed. Sentence Transformer embeddings use `sentence-transformers/all-MiniLM-L6-v2`, and ChromaDB persists under `vector_store/` by default (or `VIGILANTAI_VECTOR_STORE_DIR`). Re-indexing adds replacement chunks before removing stale chunks, and chunk metadata records source, section, page, repository, category, and owner UID.

Firebase ID tokens are verified by the backend. A user's UID is taken from the verified token, never from request data. The Admin role is derived from the configured Firebase Admin account. Do not call `migrate_legacy_ownership` or `migrate_legacy_chunks` without a verified backup and explicit approval.

The Safety Assistant combines saved visual analysis with owner-scoped document retrieval and Groq responses. Answers include grounded citations and distinguish available evidence from insufficient evidence.

## Runtime storage configuration

By default, SQLite, ChromaDB, uploads, extracted text, and annotated results are stored below `milestone1`. Set `VIGILANTAI_DATA_DIR` to move those defaults under another root, or override individual paths with:

- `VIGILANTAI_DATABASE_PATH`
- `VIGILANTAI_RESULTS_DIR` and `VIGILANTAI_ANNOTATED_DIR`
- `VIGILANTAI_MEDIA_UPLOAD_DIR` and `VIGILANTAI_DOCUMENT_UPLOAD_DIR`
- `VIGILANTAI_EXTRACTED_DIR`
- `VIGILANTAI_VECTOR_STORE_DIR`

Relative storage paths resolve from the `milestone1` directory. `PPE_MODEL_PATH`, `FIREBASE_SA_KEY_PATH`, `FIREBASE_ADMIN_EMAIL`, `FIREBASE_ADMIN_UID`, and `GROQ_API_KEY` remain environment-based.

## Production configuration

The repository-root `render.yaml` is configured for Render Free, selects `milestone1` as the service root, uses Python 3.12.16, sets `VIGILANTAI_ENV=production`, starts one Uvicorn worker, and probes `/api/health/live`. Free instances have an ephemeral filesystem: SQLite, uploads, extracted files, annotations, ChromaDB, and the Hugging Face cache can be lost when the instance restarts or sleeps. Back up any data that must be retained and do not treat this configuration as durable production storage. The `requirements.txt` constraints keep NumPy below 2 and ChromaDB below 0.6 to avoid the known NumPy 2 incompatibility in ChromaDB 0.5.x and an unreviewed vector-store format upgrade. Keep the instance to one worker and one service instance while SQLite and local ChromaDB are used.

Create the Render service from the repository's `render.yaml` Blueprint. Set every `sync: false` value in the Render Dashboard:

- `FIREBASE_SA_KEY_PATH=/etc/secrets/firebase-service-account.json` (upload the JSON as a Render secret file with that exact path)
- `FIREBASE_ADMIN_EMAIL` and optionally `FIREBASE_ADMIN_UID` for the designated administrator
- `FIREBASE_WEB_API_KEY`, `FIREBASE_AUTH_DOMAIN`, and `FIREBASE_PROJECT_ID` from Firebase Project Settings → Web App
- `GROQ_API_KEY`

Firebase Console setup must enable the selected sign-in providers and add the deployed Render hostname to Authorized Domains. No server password database exists: email/password credentials and password hashing are managed by Firebase Authentication. The Firebase Admin email is required; the application no longer grants administrator status to a built-in account if it is missing.

Render Secret Files mounted below `/etc/secrets/` use Render-managed file permissions; the app still checks that the configured file exists, is a readable regular file, and parses as a Firebase service-account credential. For local credential files outside that mount, restrict permissions to the owner (for example, `chmod 600 /path/to/firebase-service-account.json`) and keep the file outside the repository.

On Render Free, runtime storage paths are under `/tmp/vigilantai` and are ephemeral; the free service cannot attach a persistent disk. The tracked PPE checkpoint is selected with `PPE_MODEL_PATH`; verify it is included in the Git deployment artifact and is readable at runtime. Render TLS terminates HTTPS; the frontend and API are same-origin, so the app does not enable permissive cross-origin API access.

After creating the Blueprint and setting its secrets, deploy from the Render Dashboard or push the configured branch:

```bash
git push <remote> <deployment-branch>
```

For a local production-mode smoke run after installing dependencies and setting the same required environment variables:

```bash
cd "milestone1"
VIGILANTAI_ENV=production uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
curl --fail http://127.0.0.1:8000/api/health/live
curl --fail http://127.0.0.1:8000/api/health
curl --fail http://127.0.0.1:8000/api/health/ready
```

`/api/health/live` is the Render liveness probe and does not initialize YOLO or document retrieval. `/api/health/ready` reports configured dependency state without initializing YOLO or ChromaDB, so it can report `not_ready` until those lazy components are first used. `/api/health` retains the existing diagnostic response, including detector status. Interactive docs (`/docs`, `/redoc`, and `/openapi.json`) are disabled in production mode. Before moving existing data to a new host or changing dependency versions, stop writes and take consistent backups of SQLite, `vector_store/`, uploads, extracted files, and results; restore those files to their matching mounted paths before starting the service.

The application serves the frontend and API from one origin. If frontend hosting is later separated, add a reviewed allowlist for that exact origin before enabling CORS; do not use wildcard origins with authenticated requests.

## Tests

From the `milestone1` directory with the project environment activated:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The extraction and indexing service tests use temporary documents and mocked persistence. The complete application/API suite can initialize SQLite/ChromaDB and exercise local files; run it against disposable or backed-up data. The project acceptance run uses an isolated copy of `milestone1` and its data.
