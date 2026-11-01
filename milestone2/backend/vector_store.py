"""
Vector store module backed by ChromaDB.

Manages a persistent local ChromaDB collection.  Supports adding,
replacing, and removing document chunks, as well as semantic search.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
#  Defaults
# ---------------------------------------------------------------------------

_COLLECTION_NAME = "documind_chunks"

# ---------------------------------------------------------------------------
#  Lazy-loaded singleton
# ---------------------------------------------------------------------------

_client = None
_collection = None
_persist_dir: Path | None = None


def init_vector_store(persist_directory: Path) -> None:
    """Initialise (or re-initialise) the ChromaDB client and collection.

    ``persist_directory`` is the folder where ChromaDB will store its
    data files.  The directory is created if it does not exist.
    """
    global _client, _collection, _persist_dir

    persist_directory.mkdir(parents=True, exist_ok=True)
    _persist_dir = persist_directory

    try:
        import chromadb
        from chromadb.config import Settings
    except ImportError as exc:
        raise RuntimeError(
            "chromadb is not installed.  Run:  pip install chromadb"
        ) from exc

    logger.info("Initialising ChromaDB at %s", persist_directory)

    _client = chromadb.PersistentClient(
        path=str(persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )

    _collection = _client.get_or_create_collection(
        name=_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )

    logger.info(
        "ChromaDB ready – collection '%s' has %d entries",
        _COLLECTION_NAME,
        _collection.count(),
    )


def _ensure_ready():
    if _collection is None:
        raise RuntimeError(
            "Vector store has not been initialised.  "
            "Call init_vector_store() first."
        )
    return _collection


# ---------------------------------------------------------------------------
#  CRUD helpers
# ---------------------------------------------------------------------------

def add_chunks(
    chunk_ids: list[str],
    texts: list[str],
    embeddings: list[list[float]],
    metadatas: list[dict[str, Any]],
) -> int:
    """Upsert chunks into the collection.  Returns the count added."""
    col = _ensure_ready()
    if not chunk_ids:
        return 0

    # ChromaDB metadata values must be str, int, float, or bool.
    # Replace None values with empty strings.
    safe_metas = []
    for meta in metadatas:
        safe = {}
        for k, v in meta.items():
            if v is None:
                safe[k] = ""
            else:
                safe[k] = v
        safe_metas.append(safe)

    col.upsert(
        ids=chunk_ids,
        documents=texts,
        embeddings=embeddings,
        metadatas=safe_metas,
    )
    return len(chunk_ids)


def remove_document(doc_id: str) -> int:
    """Delete all chunks belonging to a document.  Returns count deleted."""
    col = _ensure_ready()

    # Fetch existing IDs for the document
    results = col.get(where={"doc_id": doc_id}, include=[])
    existing_ids = results.get("ids", [])
    if existing_ids:
        col.delete(ids=existing_ids)
    return len(existing_ids)


def get_document_chunks(doc_id: str) -> list[dict[str, Any]]:
    """Return all stored chunks for a given document ID."""
    col = _ensure_ready()
    results = col.get(
        where={"doc_id": doc_id},
        include=["documents", "metadatas"],
    )

    chunks: list[dict[str, Any]] = []
    ids = results.get("ids", [])
    docs = results.get("documents", [])
    metas = results.get("metadatas", [])

    for i, cid in enumerate(ids):
        meta = metas[i] if i < len(metas) else {}
        text = docs[i] if i < len(docs) else ""
        chunks.append({
            "chunk_id": cid,
            "text": text,
            **meta,
        })

    # Sort by chunk_index if available
    chunks.sort(key=lambda c: c.get("chunk_index", 0))
    return chunks


def is_document_indexed(doc_id: str) -> bool:
    """Return True if the document has at least one indexed chunk."""
    col = _ensure_ready()
    results = col.get(where={"doc_id": doc_id}, include=[], limit=1)
    return bool(results.get("ids"))


def search(
    query_embedding: list[float],
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Search for the ``top_k`` most similar chunks.

    Returns a list of dicts with keys:
        chunk_id, text, score, and all stored metadata.
    """
    col = _ensure_ready()
    total = col.count()
    if total == 0:
        return []

    # Limit top_k to the number of stored items
    effective_k = min(top_k, total)

    results = col.query(
        query_embeddings=[query_embedding],
        n_results=effective_k,
        include=["documents", "metadatas", "distances"],
    )

    hits: list[dict[str, Any]] = []
    ids = results.get("ids", [[]])[0]
    docs = results.get("documents", [[]])[0]
    metas = results.get("metadatas", [[]])[0]
    dists = results.get("distances", [[]])[0]

    for i, cid in enumerate(ids):
        meta = metas[i] if i < len(metas) else {}
        text = docs[i] if i < len(docs) else ""
        distance = dists[i] if i < len(dists) else 1.0
        # Convert cosine distance to a similarity score
        similarity = round(1.0 - distance, 4)
        hits.append({
            "chunk_id": cid,
            "text": text,
            "similarity": similarity,
            "distance": round(distance, 4),
            **meta,
        })

    return hits


# ---------------------------------------------------------------------------
#  Statistics
# ---------------------------------------------------------------------------

def total_chunks() -> int:
    """Return the total number of chunks in the collection."""
    col = _ensure_ready()
    return col.count()


def indexed_doc_ids() -> set[str]:
    """Return the set of unique doc_ids that have at least one indexed chunk."""
    col = _ensure_ready()
    all_meta = col.get(include=["metadatas"])
    metas = all_meta.get("metadatas", [])
    return {m.get("doc_id", "") for m in metas if m.get("doc_id")}


def is_ready() -> bool:
    """Return True if the vector store has been initialised."""
    return _collection is not None
