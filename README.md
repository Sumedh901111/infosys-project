# VigilantAI

VigilantAI is a workplace safety and document intelligence project developed across two milestones. The first milestone provides the integrated PPE monitoring application. The second milestone contains a separate React/Vite frontend and FastAPI document intelligence service.

- [Milestone 1 — VigilantAI](VigilantAI/)
- [Milestone 2 — Document Intelligence](milestone2/)

## Milestone 1: Workplace Safety and Document Intelligence

Milestone 1 combines a static HTML/CSS/JavaScript application with a FastAPI backend. It supports authenticated workplace media analysis using the trained PPE checkpoint, report and violation review workflows, and a document workspace with extraction, search, repositories, and a grounded Safety Assistant.

**Technology:** Python 3.12.16, FastAPI, Firebase Authentication/Admin SDK, Ultralytics YOLO, OpenCV, SQLite, ChromaDB, Sentence Transformers, LangGraph, and Groq.

The deployed checkpoint is tracked at `VigilantAI/runs/detect/runs/ppe/vigilantai_ppe/weights/best.pt`. The application selects it through `PPE_MODEL_PATH`.

### Run locally

```bash
cd VigilantAI
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

Set the Firebase web configuration, Firebase Admin account settings, and `GROQ_API_KEY` in `.env`. Set `FIREBASE_SA_KEY_PATH` to a Firebase service-account file stored outside the repository. The service-account JSON and private key must never be committed. Restrict local key-file permissions, for example with `chmod 600 /path/to/firebase-service-account.json`.

Start the application from `VigilantAI/`:

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. The document workspace is available at <http://127.0.0.1:8000/documents>. The Firebase browser configuration is served through `/firebase-config.json`; Firebase Admin credentials remain server-side.

Run the Milestone 1 tests from `VigilantAI/` after installing its development requirements:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

### Render deployment

The root [`render.yaml`](render.yaml) configures Render to deploy from `VigilantAI/`, with Python 3.12.16, one Uvicorn worker, and `/api/health/live` as the health check. Configure the Firebase Secret File and Firebase/Groq environment variables in Render; do not put secrets in the Blueprint or repository.

The current service uses Render Free and stores its SQLite database, uploads, annotations, extracted documents, vector index, and model cache on ephemeral storage under `/tmp/vigilantai`. These files can be lost when the service restarts or sleeps. This configuration is suitable for a demo, not durable production data. Back up data that must be retained. Health checks do not load the PPE model.

## Milestone 2: Document Intelligence

Milestone 2 is a separate implementation with a React 19 and Vite frontend under `milestone2/frontend/` and a FastAPI service under `milestone2/backend/`. The service supports PDF, DOCX, and UTF-8 TXT uploads, text extraction, chunking, semantic search, and ChromaDB-backed retrieval using Sentence Transformers.

### Run the API

```bash
cd milestone2
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

### Run the frontend

In a second terminal:

```bash
cd milestone2/frontend
npm ci
npm run dev
```

Vite serves the frontend at <http://localhost:5173>. The current API allows that local development origin. The Milestone 2 API stores uploads, extracted documents, and its vector index in its backend directory; protect and back up those files if you use the service with documents you need to retain.

## Repository layout

```text
.
├── VigilantAI/       # Milestone 1 integrated workplace safety application
├── milestone2/       # Separate React/Vite and FastAPI document intelligence milestone
├── render.yaml       # Render Blueprint for Milestone 1
├── LICENSE           # MIT License
└── README.md
```

## Security and data handling

- Keep `.env`, Firebase service-account files, API secrets, and private keys out of Git.
- Do not commit local virtual environments, uploaded documents, datasets, databases, model caches, or generated reports.
- Firebase ID tokens are verified by the Milestone 1 backend; user ownership comes from the verified identity.
- Treat uploaded workplace images, videos, and documents as sensitive data.

## License

This project is distributed under the [MIT License](LICENSE).
