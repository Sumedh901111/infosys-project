# VigilantAI – AI-Powered Workplace Safety & Document Intelligence

An AI-powered workplace safety and document intelligence platform developed as part of the **Infosys Springboard Internship 7.0**.

VigilantAI combines computer vision, document processing, semantic search, and generative AI to help organizations monitor workplace safety, manage documents, and retrieve useful information from their knowledge base.

The repository contains two development milestones:

- **Milestone 1:** Integrated workplace PPE monitoring and Document Intelligence application.
- **Milestone 2:** A separate React-based Document Intelligence application with a FastAPI backend.

---

## Project Overview

Workplace safety monitoring and organizational document management often involve separate tools and manual processes. This project explores how AI can support both workflows through computer vision and intelligent document retrieval.

### Key Objectives

- Detect Personal Protective Equipment (PPE) in workplace images and videos.
- Identify potential safety violations.
- Generate reports and support violation review.
- Manage and process organizational documents.
- Extract useful information from PDF, DOCX, and TXT files.
- Enable semantic and keyword-based document search.
- Provide AI-assisted answers using retrieved information.
- Support authenticated access and user-specific document ownership.

---

## Milestones

<details>
<summary><strong>Milestone 1 – VigilantAI Workplace Safety & Document Intelligence</strong></summary>

### Overview

Milestone 1 is the integrated application combining workplace PPE monitoring with Document Intelligence.

It uses a FastAPI backend and a static HTML, CSS, and JavaScript frontend.

### Main Features

**1. AI-Based PPE Detection**

- Upload workplace images and videos.
- Analyze media using a trained YOLO-based PPE detection model.
- Detect supported PPE categories, including helmets, gloves, safety vests, boots, and goggles.
- Review detection results and potential safety violations.

**2. Safety Monitoring and Reports**

- Review workplace safety analysis.
- Monitor violation records.
- View safety-related statistics and analytics.
- Generate reports for analysis and documentation.

**3. Document Intelligence**

- Upload PDF, DOCX, and UTF-8 TXT documents.
- Extract and process document content.
- Organize documents into repositories.
- Perform semantic and keyword-based searches.
- Index documents using ChromaDB and Sentence Transformers.
- Retrieve relevant document chunks with source information.

**4. AI Safety Assistant**

- Combine saved visual analysis with document retrieval.
- Generate responses using Groq-powered language models.
- Provide grounded answers with supporting document citations.
- Distinguish available evidence from insufficient information.

**5. Authentication and Access Control**

- Firebase Authentication.
- Firebase Admin SDK for backend token verification.
- User-specific document ownership.
- Configurable administrator access.

### Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, FastAPI |
| Frontend | HTML, CSS, JavaScript |
| Object Detection | Ultralytics YOLO |
| Image and Video Processing | OpenCV |
| Authentication | Firebase Authentication |
| Database | SQLite |
| Vector Database | ChromaDB |
| Embeddings | Sentence Transformers |
| AI Integration | Groq |
| Workflow / AI Orchestration | LangGraph |

### Model

The trained PPE checkpoint is located at:

`VigilantAI/runs/detect/runs/ppe/vigilantai_ppe/weights/best.pt`

The application selects the checkpoint using the `PPE_MODEL_PATH` environment variable.

### Run Milestone 1 Locally

**Prerequisites**

- Python 3.12.16
- Git
- Firebase project configuration
- Groq API key

**1. Clone the repository**

```bash
git clone https://github.com/Sumedh901111/infosys-project.git
cd infosys-project
```

**2. Navigate to Milestone 1**

```bash
cd VigilantAI
```

**3. Create and activate a virtual environment**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

**4. Install dependencies**

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

**5. Configure environment variables**

```bash
cp .env.example .env
```

Configure the required Firebase and Groq environment variables in `.env`.

Set `FIREBASE_SA_KEY_PATH` to the location of your Firebase service-account JSON file. Keep this file outside the repository.

**6. Start the application**

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Open the application:

- Main application: http://127.0.0.1:8000
- Document Intelligence: http://127.0.0.1:8000/documents

### Run Tests

From the `VigilantAI` directory:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

### Deployment

Milestone 1 is configured for deployment using the repository-root `render.yaml` Blueprint.

Deployment configuration includes:

- Python 3.12.16.
- `VigilantAI` as the service root.
- One Uvicorn worker.
- Production environment configuration.
- `/api/health/live` as the health-check endpoint.

Required Firebase and Groq environment variables and the Firebase service-account Secret File must be configured in the Render Dashboard.

**Render Free limitations:** The service uses ephemeral storage under `/tmp/vigilantai`. Uploaded files, SQLite data, extracted documents, ChromaDB indexes, and cached models may be lost when the service restarts or sleeps. This deployment is intended for demonstration and testing, not durable production storage.

</details>

---

<details>
<summary><strong>Milestone 2 – Document Intelligence Platform</strong></summary>

### Overview

Milestone 2 is a separate implementation focused on document management, extraction, processing, and intelligent information retrieval.

Unlike Milestone 1, this milestone uses a React 19 and Vite frontend with a FastAPI backend.

### Main Features

**1. Document Upload**

- Upload PDF, DOCX, and UTF-8 TXT files.
- Manage uploaded documents.
- Organize document data for retrieval.

**2. Document Processing**

- Extract text from supported file formats.
- Process extracted content into smaller chunks.
- Prepare document content for indexing and search.

**3. Semantic Search**

- Generate text embeddings using Sentence Transformers.
- Store and retrieve vector representations using ChromaDB.
- Search for relevant document content using semantic similarity.

**4. Backend API**

- FastAPI-based REST API.
- Document upload and processing endpoints.
- Document retrieval and search functionality.
- Integration between the frontend and backend.

### Technology Stack

| Component | Technology |
|---|---|
| Frontend | React 19 |
| Build Tool | Vite |
| Backend | Python, FastAPI |
| Document Processing | PyMuPDF, python-docx |
| Embeddings | Sentence Transformers |
| Vector Database | ChromaDB |
| API Communication | REST APIs |

### Project Structure

```text
milestone2/
├── backend/
│   ├── main.py
│   └── ...
├── frontend/
│   ├── src/
│   ├── package.json
│   └── ...
├── requirements.txt
└── ...
```

### Run Milestone 2 Locally

**Prerequisites**

- Python 3
- Node.js and npm

**1. Clone the repository**

```bash
git clone https://github.com/Sumedh901111/infosys-project.git
cd infosys-project
```

**2. Start the backend**

```bash
cd milestone2
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

The backend runs at:

http://127.0.0.1:8000

**3. Start the frontend**

Open another terminal from the repository root:

```bash
cd infosys-project/milestone2/frontend
npm ci
npm run dev
```

The Vite frontend runs at:

http://localhost:5173

The frontend communicates with the local FastAPI backend.

**Note:** Milestone 2 stores uploaded documents, extracted content, and vector index data locally. Protect and back up important files.

</details>

---

## Repository Structure

```text
infosys-project/
│
├── VigilantAI/
│   ├── backend/
│   │   ├── main.py
│   │   └── services/
│   ├── frontend/
│   ├── runs/
│   │   └── detect/
│   │       └── runs/
│   │           └── ppe/
│   │               └── vigilantai_ppe/
│   │                   └── weights/
│   │                       └── best.pt
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── .env.example
│   └── README.md
│
├── milestone2/
│   ├── backend/
│   ├── frontend/
│   └── requirements.txt
│
├── render.yaml
├── LICENSE
└── README.md
```

*Generated files, local virtual environments, uploads, and other runtime data are not necessarily tracked in Git.*

---

## Security and Data Handling

Security is important because workplace images, videos, and organizational documents may contain sensitive information.

- Never commit `.env` files, API keys, private keys, or Firebase service-account credentials.
- Keep service-account JSON files outside the repository.
- Do not commit local virtual environments or generated runtime data.
- Firebase ID tokens are verified by the Milestone 1 backend.
- User ownership is derived from verified authentication identity.
- Uploaded documents and workplace media should be handled as sensitive data.
- Back up important databases, uploaded documents, and vector indexes.

---

## Important Third-Party Licensing Notice

This repository includes integrations and dependencies developed by third parties.

The repository's MIT License applies to the project code covered by that license. It does not automatically change the licenses of third-party libraries, pretrained models, trained weights, or datasets.

Check the applicable licenses and attribution requirements before redistributing those components.

---

## Future Scope

Potential improvements include:

- Improved PPE detection accuracy and evaluation.
- More advanced workplace safety analytics.
- Real-time video monitoring.
- Improved document retrieval and ranking.
- More comprehensive AI-assisted safety reporting.
- Persistent cloud storage and scalable deployment.
- Better monitoring, logging, and access control.

---

## License

This project is distributed under the [MIT License](LICENSE).

Third-party dependencies, models, and datasets remain subject to their respective licenses.

---

## Acknowledgements

Developed as part of the **Infosys Springboard Internship 7.0** project.

**Repository:** [Sumedh901111/infosys-project](https://github.com/Sumedh901111/infosys-project)