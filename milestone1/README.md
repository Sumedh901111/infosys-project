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

The first semantic indexing/search operation may download the configured SentenceTransformer model if it is not already cached.

## Run

From the `milestone1` directory:

```bash
source .venv/bin/activate
uvicorn backend.main:app --reload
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

Firebase ID tokens are verified by the backend. A user's UID is taken from the verified token, never from request data. The Admin role is derived from the configured Firebase Admin account. Do not call `migrate_legacy_ownership` or `migrate_legacy_chunks` without a verified backup and explicit approval; this project change did not run either migration or modify existing database/index contents.

The Knowledge Base is document retrieval only. It does not generate answers and does not implement Milestone 3 RAG or chat.

## Tests

From the `milestone1` directory with the project environment activated:

```bash
python -m pytest -q
```

The extraction and indexing service tests use temporary documents and mocked persistence so they can be run without changing the project's SQLite database or ChromaDB. The complete application/API test suite also exercises live-path setup and should only be run against disposable, backed-up test data.
