# VigilantAI – AI-Powered Workplace Safety & Document Intelligence

**An AI-powered platform for workplace safety monitoring, document intelligence, and intelligent safety analytics.**

Developed as part of the **Infosys Springboard Internship 7.0**.

VigilantAI combines computer vision, document processing, semantic search, generative AI, and workplace analytics to help organizations monitor PPE compliance, analyze safety-related information, and make informed decisions.

The project was developed through four milestones, progressively integrating workplace PPE detection, document intelligence, an AI Safety Assistant, and an analytics dashboard.

---

## Table of Contents

- [VigilantAI – AI-Powered Workplace Safety \& Document Intelligence](#vigilantai--ai-powered-workplace-safety--document-intelligence)
  - [Table of Contents](#table-of-contents)
  - [Project Overview](#project-overview)
  - [Project Objectives](#project-objectives)
  - [Development Milestones](#development-milestones)
    - [Milestone 1 – AI-Based PPE Detection](#milestone-1--ai-based-ppe-detection)
    - [Milestone 2 – Document Intelligence](#milestone-2--document-intelligence)
    - [Milestone 3 – AI-Powered Safety Assistant](#milestone-3--ai-powered-safety-assistant)
    - [Milestone 4 – Workplace Safety Analytics Dashboard](#milestone-4--workplace-safety-analytics-dashboard)
  - [System Architecture](#system-architecture)
    - [Application Architecture](#application-architecture)
  - [Technology Stack](#technology-stack)
  - [Repository Structure](#repository-structure)
  - [Installation and Setup](#installation-and-setup)
    - [Prerequisites](#prerequisites)
    - [1. Clone the Repository](#1-clone-the-repository)
    - [2. Run Milestone 1 – VigilantAI](#2-run-milestone-1--vigilantai)
    - [3. Run Milestone 1 Tests](#3-run-milestone-1-tests)
    - [4. Run Milestone 2 – Separate Document Intelligence Application](#4-run-milestone-2--separate-document-intelligence-application)
  - [Deployment](#deployment)
    - [Milestone 1 – Render](#milestone-1--render)
  - [Security and Data Handling](#security-and-data-handling)
  - [Limitations](#limitations)
  - [Future Scope](#future-scope)
  - [License](#license)
  - [Acknowledgements](#acknowledgements)

---

## Project Overview

Workplace safety management involves monitoring employee compliance with safety regulations, reviewing incidents, and maintaining safety documentation. Traditional approaches can require significant manual effort.

VigilantAI explores how artificial intelligence can support these activities through an integrated platform.

The application combines:

- **Computer Vision:** Detecting PPE equipment in workplace images and videos.
- **Document Intelligence:** Extracting, indexing, and retrieving information from documents.
- **Generative AI:** Generating contextual safety responses using retrieved information.
- **Workplace Analytics:** Monitoring safety performance and reviewing violation trends.
- **Authentication:** Managing authenticated access and user-specific information.

The main application uses FastAPI with a static HTML, CSS, and JavaScript frontend.

---

## Project Objectives

1. Automate workplace PPE detection using deep learning.
2. Identify potential safety violations from visual media.
3. Simplify workplace safety reporting and monitoring.
4. Extract useful information from organizational documents.
5. Enable semantic and keyword-based document retrieval.
6. Build an AI assistant that can use visual analysis and safety documentation.
7. Provide dashboards and analytics for workplace safety monitoring.
8. Implement authenticated access and secure document ownership.

---

## Development Milestones

The integrated VigilantAI application was developed across four milestones.

### Milestone 1 – AI-Based PPE Detection

**Objective:** Develop a computer vision-based workplace safety monitoring application.

**Key Features**

- Upload workplace images and videos.
- Perform PPE detection using a trained YOLOv8 model.
- Detect supported PPE categories:
  - Safety helmets
  - Safety gloves
  - Safety vests
  - Safety boots
  - Safety goggles
- Identify potential PPE violations.
- Display visual detection results.
- Generate safety analysis reports.
- Provide authenticated access using Firebase.

**Technology:** Python, FastAPI, YOLOv8, OpenCV, Firebase, SQLite, HTML, CSS, JavaScript.

**Trained Model**

The trained PPE checkpoint is maintained at:

`VigilantAI/runs/detect/runs/ppe/vigilantai_ppe/weights/best.pt`

The application uses the `PPE_MODEL_PATH` environment variable to configure the model location.

### Milestone 2 – Document Intelligence

**Objective:** Introduce intelligent document processing, organization, and information retrieval.

**Key Features**

- Upload PDF, DOCX, and UTF-8 TXT documents.
- Extract text and document content.
- Organize documents using repositories and categories.
- Process extracted text into searchable chunks.
- Generate vector embeddings.
- Store embeddings using ChromaDB.
- Perform semantic and keyword-based searches.
- Retrieve relevant document sections with source references.
- Filter documents using repository and document metadata.

**Technology:** Python, FastAPI, PyMuPDF, python-docx, Sentence Transformers, ChromaDB.

**Separate Implementation**

The repository also contains a standalone implementation of Document Intelligence under `milestone2/`.

This implementation uses:
- React 19
- Vite
- FastAPI
- ChromaDB
- Sentence Transformers

It is maintained separately from the integrated `VigilantAI/` application.

### Milestone 3 – AI-Powered Safety Assistant

**Objective:** Integrate visual PPE analysis with document retrieval to create an AI-powered Safety Assistant.

**Key Features**

- Combine saved workplace visual analysis with document knowledge retrieval.
- Answer safety-related questions using indexed documents.
- Use PPE analysis results as visual evidence.
- Retrieve relevant safety policies and document sections.
- Generate contextual responses using a Groq-powered language model.
- Provide grounded answers with supporting citations.
- Distinguish available evidence from insufficient information.
- Orchestrate AI workflows using LangGraph.

**AI Processing Workflow**

1. Receive a user query and, where applicable, visual input.
2. Process workplace images using the PPE detection model.
3. Retrieve relevant information from indexed documents.
4. Combine available visual and document evidence.
5. Generate a contextual response using the language model.
6. Return the answer with supporting information and citations.

**Technology:** YOLOv8, FastAPI, ChromaDB, Sentence Transformers, LangGraph, Groq, Firebase.

**Language Model:** `openai/gpt-oss-20b` through Groq.

### Milestone 4 – Workplace Safety Analytics Dashboard

**Objective:** Develop an analytics dashboard for monitoring workplace safety performance and reviewing PPE violations.

**Key Features**

- Interactive workplace safety dashboard.
- KPI cards displaying safety statistics.
- Visual representation of workplace safety data.
- Workplace Zone-based monitoring.
- PPE violation monitoring.
- Violation category filtering.
- Safety performance summaries.
- Analytical reports and PDF generation.
- Integration with visual analysis and document intelligence.
- Improved application organization and deployment configuration.

**Technology:** FastAPI, HTML, CSS, JavaScript, SQLite, Firebase, YOLOv8, Chart.js, ReportLab.

---

## System Architecture

The four milestones progressively extend the integrated VigilantAI application.

```text
                   VIGILANTAI
                       |
          +------------+------------+
          |            |            |
      MILESTONE 1  MILESTONE 2  MILESTONE 3
      PPE Detection Document     AI Safety
                    Intelligence Assistant
          |            |            |
          +------------+------------+
                       |
                  MILESTONE 4
                       |
              Analytics Dashboard
              Violation Monitoring
              Reports and Insights
```

### Application Architecture

```text
                  USER
                   |
                   v
          Static Web Frontend
             HTML / CSS / JS
                   |
                   v
             FastAPI Backend
                   |
       +-----------+-----------+
       |           |           |
       v           v           v
   PPE Engine   Document    Authentication
   YOLOv8       Services     Firebase
       |           |
       v           v
   OpenCV       Extraction
       |           |
       |           v
       |        Embeddings
       |           |
       |           v
       |        ChromaDB
       |           |
       +-----------+
             |
             v
       AI Safety Assistant
          LangGraph
             |
             v
        Groq LLM
             |
             v
      Analytics Dashboard
             |
             v
       Reports and Insights
```

---

## Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python, JavaScript |
| Backend | FastAPI |
| Frontend – Main Application | HTML, CSS, JavaScript |
| Frontend – Separate Milestone 2 | React 19, Vite |
| Computer Vision | YOLOv8, OpenCV |
| Authentication | Firebase Authentication, Firebase Admin SDK |
| Database | SQLite |
| Vector Database | ChromaDB |
| Embeddings | Sentence Transformers |
| Document Processing | PyMuPDF, python-docx |
| AI Orchestration | LangGraph |
| Generative AI | Groq, GPT-OSS 20B |
| Analytics | Chart.js |
| Report Generation | ReportLab |
| Deployment | Render |

---

## Repository Structure

```text
infosys-project/
│
├── VigilantAI/                         # Main integrated application
│   │
│   ├── backend/                        # FastAPI backend
│   │   ├── main.py
│   │   └── services/                   # Application services
│   │
│   ├── frontend/                       # HTML, CSS, JavaScript
│   │
│   ├── runs/                           # Trained PPE model
│   │   └── detect/
│   │       └── runs/
│   │           └── ppe/
│   │               └── vigilantai_ppe/
│   │                   └── weights/
│   │                       └── best.pt
│   │
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── .env.example
│   └── README.md
│
├── milestone2/                         # Separate Document Intelligence app
│   │
│   ├── backend/                        # FastAPI backend
│   ├── frontend/                       # React 19 + Vite
│   └── requirements.txt
│
├── render.yaml                         # Render deployment Blueprint
├── LICENSE                             # MIT License
└── README.md                           # Main project documentation
```

Generated files, local datasets, virtual environments, uploaded documents, and runtime databases may be excluded from Git.

---

## Installation and Setup

### Prerequisites

- Git
- Python 3.12.16 for Milestone 1
- Python 3 for Milestone 2
- Node.js and npm for the Milestone 2 frontend
- Firebase project
- Groq API key for AI-powered responses

### 1. Clone the Repository

```bash
git clone https://github.com/Sumedh901111/infosys-project.git
cd infosys-project
```

### 2. Run Milestone 1 – VigilantAI

Navigate to the application directory:

```bash
cd VigilantAI
```

Create a virtual environment:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Configure environment variables:

```bash
cp .env.example .env
```

Configure Firebase and Groq settings in `.env`.

Set `FIREBASE_SA_KEY_PATH` to a Firebase service-account JSON file stored outside the repository.

Start the application:

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Access the application:

- Main application: http://127.0.0.1:8000
- Document Intelligence: http://127.0.0.1:8000/documents

### 3. Run Milestone 1 Tests

From the `VigilantAI/` directory:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

### 4. Run Milestone 2 – Separate Document Intelligence Application

Open a new terminal from the repository root.

Start the backend:

```bash
cd milestone2
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Open another terminal from the repository root and start the frontend:

```bash
cd milestone2/frontend
npm ci
npm run dev
```

Access the frontend at:

http://localhost:5173

The frontend communicates with the FastAPI backend running at:

http://127.0.0.1:8000

---

## Deployment

### Milestone 1 – Render

The repository-root `render.yaml` configures the Render Blueprint for the `VigilantAI/` application.

Deployment configuration includes:

- Python 3.12.16.
- `VigilantAI` as the service root.
- One Uvicorn worker.
- Production environment settings.
- `/api/health/live` as the health-check endpoint.
- Configurable PPE model path.

Configure the following environment variables and Firebase Secret File in the Render Dashboard:

- `FIREBASE_SA_KEY_PATH`
- `FIREBASE_ADMIN_EMAIL`
- `FIREBASE_ADMIN_UID` (optional)
- `FIREBASE_WEB_API_KEY`
- `FIREBASE_AUTH_DOMAIN`
- `FIREBASE_PROJECT_ID`
- `GROQ_API_KEY`

The Firebase service-account JSON must be uploaded as a Render Secret File. Never store private credentials in the repository or deployment configuration.

**Render Free limitations**

The current deployment configuration uses ephemeral storage under `/tmp/vigilantai`.

The following data may be lost when the service restarts or sleeps:

- SQLite database
- Uploaded images and videos
- Uploaded documents
- Extracted document content
- ChromaDB vector indexes
- Generated annotations and reports
- Cached machine-learning models

This configuration is intended for demonstration and testing rather than durable production storage.

---

## Security and Data Handling

- Keep `.env` files and API keys out of Git.
- Never commit Firebase service-account credentials or private keys.
- Keep local credentials outside the repository.
- Do not commit virtual environments or generated runtime files.
- Verify Firebase ID tokens on the backend.
- Derive user ownership from verified authentication identity.
- Treat workplace media and uploaded documents as sensitive information.
- Back up important databases, documents, and vector indexes.

---

## Limitations

- PPE detection accuracy depends on image quality, camera angle, lighting, and model performance.
- The model can only identify the PPE classes it was trained to recognize.
- Image-only PDFs require OCR, which is not performed by the current document extraction workflow.
- AI-generated answers depend on the quality and availability of retrieved evidence.
- Render Free storage is ephemeral and unsuitable for retaining important application data.
- The standalone Milestone 2 implementation and integrated VigilantAI application are maintained separately.

---

## Future Scope

- Real-time CCTV-based workplace monitoring.
- Improved PPE detection accuracy and model evaluation.
- Advanced workplace safety analytics.
- Persistent cloud storage.
- Improved document retrieval and ranking.
- More comprehensive safety-policy analysis.
- Enhanced reporting and notification systems.
- Scalable production deployment.

---

## License

This repository includes a root [MIT License](LICENSE).

The MIT License applies to the project code covered by that license. Third-party libraries, models, pretrained weights, and datasets remain subject to their respective licenses and attribution requirements.

---

## Acknowledgements

Developed as part of the **Infosys Springboard Internship 7.0**.

**GitHub Repository:** [Sumedh901111/infosys-project](https://github.com/Sumedh901111/infosys-project)