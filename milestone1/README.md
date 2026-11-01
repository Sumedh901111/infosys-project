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

Available APIs include:

- `POST /api/documents/upload`
- `POST /api/documents/{stored_name}/extract`
- `GET /api/documents/{stored_name}/text`
- `POST /api/documents/{stored_name}/index`
- `POST /api/documents/index-all`
- `GET /api/documents/{stored_name}/chunks`
- `GET /api/knowledge/stats`
- `POST /api/knowledge/search` for semantic search
- `GET /api/search?q=...` for keyword search

This integration does not include Milestone 3 RAG or generated answers.

## Tests

From the `milestone1` directory with the environment activated:

```bash
python -m pytest -q
```
