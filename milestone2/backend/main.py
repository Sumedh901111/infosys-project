
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile, BadZipFile
from io import BytesIO
import json
import logging
import fitz  # PyMuPDF
from docx import Document

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
#  Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)
logger = logging.getLogger("documind")

# ---------------------------------------------------------------------------
#  App & directories
# ---------------------------------------------------------------------------

app = FastAPI(title="Document Intelligence API")

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
EXTRACTED_DIR = BASE_DIR / "extracted"
EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
VECTOR_STORE_DIR = BASE_DIR / "vector_store"
VECTOR_STORE_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
#  Initialise vector store on startup
# ---------------------------------------------------------------------------

from backend.chunking import chunk_document  # noqa: E402
from backend import embeddings as emb       # noqa: E402
from backend import vector_store as vs      # noqa: E402


@app.on_event("startup")
def _startup():
    try:
        vs.init_vector_store(VECTOR_STORE_DIR)
        logger.info("Vector store initialised at %s", VECTOR_STORE_DIR)
    except Exception:
        logger.exception("Vector store initialisation failed")


# ---------------------------------------------------------------------------
#  Pydantic models
# ---------------------------------------------------------------------------

class SemanticSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=50)


# ---------------------------------------------------------------------------
#  Helpers (unchanged from milestone 1)
# ---------------------------------------------------------------------------

def validate_file(filename: str, content: bytes) -> str:
    extension = Path(filename).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Upload PDF, DOCX, or TXT."
        )

    if not content:
        raise HTTPException(
            status_code=400,
            detail="The uploaded file is empty."
        )

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="File exceeds the 20 MB limit."
        )

    if extension == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail="Invalid PDF file."
        )

    if extension == ".docx":
        try:
            with ZipFile(BytesIO(content)) as archive:
                if (
                    "[Content_Types].xml" not in archive.namelist()
                    or "word/document.xml" not in archive.namelist()
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="Invalid DOCX document."
                    )
        except BadZipFile:
            raise HTTPException(
                status_code=400,
                detail="Invalid DOCX file."
            )

    if extension == ".txt":
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(
                status_code=400,
                detail="TXT file must use UTF-8 encoding."
            )

    return extension


def _validate_stored_name(stored_name: str) -> Path:
    """Validate the stored_name parameter and return the upload path."""
    if Path(stored_name).name != stored_name:
        raise HTTPException(
            status_code=400,
            detail="Invalid document filename."
        )
    file_path = UPLOAD_DIR / stored_name
    if not file_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Uploaded document not found."
        )
    return file_path


# ---------------------------------------------------------------------------
#  Existing endpoints (unchanged)
# ---------------------------------------------------------------------------

@app.get("/")
def home():
    return {
        "message": "Document Intelligence API is running",
        "supported_formats": ["PDF", "DOCX", "TXT"],
        "max_file_size_mb": 20
    }


@app.post("/api/documents/upload")
async def upload_document(file: UploadFile = File(...)):
    original_name = Path(file.filename or "").name

    if not original_name or original_name in {".", ".."}:
        raise HTTPException(
            status_code=400,
            detail="A valid filename is required."
        )

    content = await file.read(MAX_FILE_SIZE + 1)

    try:
        extension = validate_file(original_name, content)

        stored_name = f"{uuid4().hex}{extension}"
        destination = UPLOAD_DIR / stored_name

        with destination.open("xb") as output:
            output.write(content)

        return {
            "message": "Document uploaded and validated successfully",
            "document_id": stored_name.split(".")[0],
            "filename": original_name,
            "stored_name": stored_name,
            "file_type": extension[1:].upper(),
            "size_bytes": len(content),
            "status": "uploaded",
            "processing_status": "pending"
        }

    finally:
        await file.close()


@app.get("/api/documents")
def list_documents():
    documents = []

    for path in UPLOAD_DIR.iterdir():
        if path.is_file():
            doc_id = path.stem
            indexed = False
            try:
                indexed = vs.is_ready() and vs.is_document_indexed(doc_id)
            except Exception:
                pass

            documents.append({
                "stored_name": path.name,
                "size_bytes": path.stat().st_size,
                "indexed": indexed,
            })

    return {"documents": documents, "total": len(documents)}

def extract_document_text(file_path: Path) -> dict:
    extension = file_path.suffix.lower()
    pages = []

    if extension == ".pdf":
        with fitz.open(file_path) as pdf:
            for page_number, page in enumerate(pdf, start=1):
                pages.append({
                    "page": page_number,
                    "text": page.get_text("text").strip()
                })

    elif extension == ".docx":
        document = Document(file_path)
        text = "\n".join(
            paragraph.text
            for paragraph in document.paragraphs
            if paragraph.text.strip()
        )

        pages.append({
            "page": None,
            "text": text
        })

    elif extension == ".txt":
        text = file_path.read_text(encoding="utf-8")
        pages.append({
            "page": None,
            "text": text
        })

    else:
        raise HTTPException(
            status_code=400,
            detail="Unsupported document format."
        )

    full_text = "\n\n".join(
        page["text"] for page in pages if page["text"]
    )

    return {
        "filename": file_path.name,
        "file_type": extension[1:].upper(),
        "page_count": len(pages) if extension == ".pdf" else None,
        "character_count": len(full_text),
        "text": full_text,
        "pages": pages,
        "status": "completed" if full_text.strip() else "no_text_found"
    }


@app.post("/api/documents/{stored_name}/extract")
def extract_uploaded_document(stored_name: str):
    file_path = _validate_stored_name(stored_name)

    result = extract_document_text(file_path)

    output_path = EXTRACTED_DIR / f"{file_path.stem}.json"
    temporary_path = EXTRACTED_DIR / f"{file_path.stem}.tmp"

    try:
        temporary_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
        temporary_path.replace(output_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()

    return {
        "message": "Document extraction finished",
        "document": stored_name,
        "processing_status": result["status"],
        "character_count": result["character_count"],
        "page_count": result["page_count"],
        "extracted_data_file": output_path.name,
        "preview": result["text"][:1000]
    }


@app.get("/api/documents/{stored_name}/text")
def get_extracted_text(stored_name: str):
    if Path(stored_name).name != stored_name:
        raise HTTPException(
            status_code=400,
            detail="Invalid document filename."
        )

    file_path = UPLOAD_DIR / stored_name

    if not file_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Uploaded document not found."
        )

    output_path = EXTRACTED_DIR / f"{file_path.stem}.json"

    if not output_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Document has not been extracted yet."
        )

    return json.loads(output_path.read_text(encoding="utf-8"))


@app.get("/api/search")
def search_documents(q: str):
    query = q.strip().lower()

    if not query:
        raise HTTPException(
            status_code=400,
            detail="Search query cannot be empty."
        )

    results = []

    for json_path in EXTRACTED_DIR.glob("*.json"):
        try:
            data = json.loads(
                json_path.read_text(encoding="utf-8")
            )
        except (json.JSONDecodeError, OSError):
            continue

        pages = data.get("pages", [])

        for page in pages:
            page_text = page.get("text", "")
            if query not in page_text.lower():
                continue

            text_lower = page_text.lower()
            position = text_lower.find(query)

            start = max(0, position - 100)
            end = min(len(page_text), position + len(query) + 200)

            results.append({
                "filename": data.get("filename", json_path.name),
                "page": page.get("page"),
                "snippet": page_text[start:end].strip()
            })

    return {
        "query": q,
        "total_results": len(results),
        "results": results
    }


# ===================================================================
#  Milestone 2 – New endpoints
# ===================================================================


# ---------------------------------------------------------------------------
#  Index a single document
# ---------------------------------------------------------------------------

@app.post("/api/documents/{stored_name}/index")
def index_document(stored_name: str):
    """Chunk, embed, and store a document in the vector database."""
    file_path = _validate_stored_name(stored_name)
    doc_id = file_path.stem

    # ---- 1.  Ensure extraction exists ----
    extracted_path = EXTRACTED_DIR / f"{doc_id}.json"
    if not extracted_path.is_file():
        # Auto-extract first
        logger.info("Auto-extracting %s before indexing", stored_name)
        extract_uploaded_document(stored_name)

    try:
        extracted = json.loads(extracted_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to read extracted data: {exc}"
        )

    full_text = (extracted.get("text") or "").strip()
    if not full_text:
        raise HTTPException(
            status_code=422,
            detail="Document contains no extractable text."
        )

    # ---- 2.  Chunk ----
    try:
        chunks = chunk_document(extracted, stored_name=stored_name)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Chunking failed: {exc}"
        )

    if not chunks:
        raise HTTPException(
            status_code=422,
            detail="No chunks produced from document text."
        )

    # ---- 3.  Embed ----
    try:
        texts = [c["text"] for c in chunks]
        vectors = emb.embed_texts(texts)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Embedding generation failed: {exc}"
        )

    # ---- 4.  Remove old chunks for this doc (idempotent re-index) ----
    try:
        vs.remove_document(doc_id)
    except Exception:
        pass  # may not exist yet

    # ---- 5.  Store in vector DB ----
    metadatas = [
        {
            "doc_id": c["doc_id"],
            "filename": c["filename"],
            "stored_name": c["stored_name"],
            "chunk_index": c["chunk_index"],
            "page": c["page"],
        }
        for c in chunks
    ]

    try:
        added = vs.add_chunks(
            chunk_ids=[c["chunk_id"] for c in chunks],
            texts=texts,
            embeddings=vectors,
            metadatas=metadatas,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Vector store error: {exc}"
        )

    logger.info(
        "Indexed %s – %d chunks stored", stored_name, added,
    )

    return {
        "message": "Document indexed successfully",
        "stored_name": stored_name,
        "doc_id": doc_id,
        "chunk_count": added,
        "embedding_model": emb.get_model_name(),
        "status": "indexed",
    }


# ---------------------------------------------------------------------------
#  Index all unindexed documents
# ---------------------------------------------------------------------------

@app.post("/api/documents/index-all")
def index_all_documents():
    """Index every uploaded document that has not yet been indexed."""
    results = {"indexed": [], "skipped": [], "failed": []}

    for path in sorted(UPLOAD_DIR.iterdir()):
        if not path.is_file():
            continue

        stored_name = path.name
        doc_id = path.stem

        if vs.is_ready() and vs.is_document_indexed(doc_id):
            results["skipped"].append(stored_name)
            continue

        try:
            resp = index_document(stored_name)
            results["indexed"].append({
                "stored_name": stored_name,
                "chunk_count": resp["chunk_count"],
            })
        except HTTPException as exc:
            results["failed"].append({
                "stored_name": stored_name,
                "error": exc.detail,
            })
        except Exception as exc:
            results["failed"].append({
                "stored_name": stored_name,
                "error": str(exc),
            })

    return {
        "message": "Batch indexing complete",
        "indexed_count": len(results["indexed"]),
        "skipped_count": len(results["skipped"]),
        "failed_count": len(results["failed"]),
        **results,
    }


# ---------------------------------------------------------------------------
#  Get chunks for a document
# ---------------------------------------------------------------------------

@app.get("/api/documents/{stored_name}/chunks")
def get_document_chunks(stored_name: str):
    """Return the indexed chunk details for a specific document."""
    if Path(stored_name).name != stored_name:
        raise HTTPException(status_code=400, detail="Invalid document filename.")

    doc_id = stored_name.rsplit(".", 1)[0]

    if not vs.is_ready():
        raise HTTPException(status_code=503, detail="Vector store not ready.")

    chunks = vs.get_document_chunks(doc_id)

    # Return a text preview instead of full text
    previews = []
    for c in chunks:
        text = c.get("text", "")
        previews.append({
            "chunk_id": c.get("chunk_id"),
            "chunk_index": c.get("chunk_index", 0),
            "page": c.get("page") if c.get("page") != "" else None,
            "preview": text[:200] + ("…" if len(text) > 200 else ""),
            "length": len(text),
        })

    return {
        "stored_name": stored_name,
        "doc_id": doc_id,
        "total_chunks": len(previews),
        "chunks": previews,
    }


# ---------------------------------------------------------------------------
#  Knowledge-base statistics
# ---------------------------------------------------------------------------

@app.get("/api/knowledge/stats")
def knowledge_stats():
    """Return real statistics about the knowledge base."""
    uploaded_count = sum(1 for p in UPLOAD_DIR.iterdir() if p.is_file())

    if vs.is_ready():
        indexed_ids = vs.indexed_doc_ids()
        chunk_count = vs.total_chunks()
        db_status = "connected"
    else:
        indexed_ids = set()
        chunk_count = 0
        db_status = "not_initialised"

    return {
        "total_documents": uploaded_count,
        "indexed_documents": len(indexed_ids),
        "total_chunks": chunk_count,
        "embedding_model": emb.get_model_name(),
        "vector_db_status": db_status,
    }


# ---------------------------------------------------------------------------
#  Semantic search
# ---------------------------------------------------------------------------

@app.post("/api/knowledge/search")
def semantic_search(body: SemanticSearchRequest):
    """Perform semantic search across all indexed document chunks."""
    query_text = body.query.strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    if not vs.is_ready():
        raise HTTPException(
            status_code=503,
            detail="Vector store is not initialised.",
        )

    if vs.total_chunks() == 0:
        return {
            "query": query_text,
            "top_k": body.top_k,
            "total_results": 0,
            "results": [],
        }

    # Generate query embedding
    try:
        query_vector = emb.embed_query(query_text)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate query embedding: {exc}",
        )

    # Search the vector store
    try:
        hits = vs.search(query_vector, top_k=body.top_k)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Vector search failed: {exc}",
        )

    results = []
    for hit in hits:
        page_val = hit.get("page")
        if page_val == "" or page_val is None:
            page_val = None
        else:
            try:
                page_val = int(page_val)
            except (ValueError, TypeError):
                page_val = None

        results.append({
            "chunk_id": hit.get("chunk_id"),
            "filename": hit.get("filename", ""),
            "stored_name": hit.get("stored_name", ""),
            "page": page_val,
            "chunk_index": hit.get("chunk_index", 0),
            "similarity": hit.get("similarity", 0),
            "distance": hit.get("distance", 1),
            "text": hit.get("text", ""),
        })

    return {
        "query": query_text,
        "top_k": body.top_k,
        "total_results": len(results),
        "results": results,
    }