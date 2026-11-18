# VigilantAI

VigilantAI combines the original workplace PPE media-analysis workflow with a modular Document Intelligence workspace. Milestone 1 remains the main application; document processing is provided by `backend/documind`.

## Requirements

- Python 3.13 (the merged environment was validated with Python 3.13.3)
- The Milestone 1 virtual environment at `milestone1/.venv`
- `milestone1/yolov8n.pt` for local PPE detection

## Setup

From the `milestone1` directory, create or activate the project environment and install the merged PPE and Document Intelligence dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` and set the Firebase service-account path and Groq API key. Keep the Firebase key file outside the repository and restrict it to owner-only permissions. The PPE checkpoint can be selected with `PPE_MODEL_PATH`; the default is the trained checkpoint under `runs/`.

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

## Render deployment

The repository-root `render.yaml` selects `milestone1` as the service root, pins Python 3.13.3, starts one Uvicorn worker, configures `/api/health/live`, and places writable application data and the Hugging Face model cache under a persistent disk mounted at `/var/data/vigilantai`. Render only preserves files written under the mounted path, so keep every database, Chroma, upload, extraction, annotated-result, and model-cache path there. Set the Firebase/Groq values marked `sync: false` in the Render Dashboard; do not commit credentials. Upload the Firebase service-account JSON as a Render secret file and set `FIREBASE_SA_KEY_PATH=/etc/secrets/firebase-service-account.json` (or the matching uploaded filename). The deployment uses the tracked YOLO checkpoint via `PPE_MODEL_PATH`.

The lightweight `/api/health/live` endpoint does not load YOLO or contact external services. `/api/health` retains the existing diagnostic response, including detector status.

## Tests

From the `milestone1` directory with the project environment activated:

```bash
python -m pytest -q
```

The extraction and indexing service tests use temporary documents and mocked persistence. The complete application/API suite can initialize SQLite/ChromaDB and exercise local files; run it against disposable or backed-up data. The project acceptance run uses an isolated copy of `milestone1` and its data.
