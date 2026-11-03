from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_COLLECTION_NAME = "documind_chunks"
_client = None
_collection = None
_persist_dir: Path | None = None


def init_vector_store(persist_directory: Path) -> None:
    global _client, _collection, _persist_dir
    persist_directory.mkdir(parents=True, exist_ok=True)
    _persist_dir = persist_directory

    try:
        import chromadb
        from chromadb.config import Settings
    except ImportError as exc:
        raise RuntimeError("chromadb is not installed. Run: pip install chromadb") from exc

    logger.info("Initialising ChromaDB at %s", persist_directory)
    _client = chromadb.PersistentClient(path=str(persist_directory), settings=Settings(anonymized_telemetry=False))
    _collection = _client.get_or_create_collection(name=_COLLECTION_NAME, metadata={"hnsw:space": "cosine"})
    logger.info("ChromaDB ready – collection '%s' has %d entries", _COLLECTION_NAME, _collection.count())


def _ensure_ready():
    if _collection is None:
        raise RuntimeError("Vector store has not been initialised. Call init_vector_store() first.")
    return _collection


def add_chunks(chunk_ids: list[str], texts: list[str], embeddings: list[list[float]], metadatas: list[dict[str, Any]]) -> int:
    col = _ensure_ready()
    if not chunk_ids:
        return 0

    safe_metas = []
    for meta in metadatas:
        safe = {}
        for key, value in meta.items():
            if value is None:
                safe[key] = ""
            else:
                safe[key] = value
        safe_metas.append(safe)

    col.upsert(ids=chunk_ids, documents=texts, embeddings=embeddings, metadatas=safe_metas)
    return len(chunk_ids)


def _metadata_filter(
    *,
    doc_id: str | None = None,
    owner_uid: str | None = None,
    repository_id: str | None = None,
    category: str | None = None,
) -> dict | None:
    clauses = []
    if doc_id is not None:
        clauses.append({"doc_id": doc_id})
    if owner_uid is not None:
        clauses.append({"owner_uid": owner_uid})
    if repository_id:
        clauses.append({"repository_id": repository_id})
    if category:
        clauses.append({"category": category})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def _owner_filter(doc_id: str | None, owner_uid: str | None) -> dict | None:
    return _metadata_filter(doc_id=doc_id, owner_uid=owner_uid)


def get_document_chunk_ids(doc_id: str, owner_uid: str | None = None) -> list[str]:
    col = _ensure_ready()
    results = col.get(where=_owner_filter(doc_id, owner_uid), include=[])
    return list(results.get("ids", []))


def remove_ids(chunk_ids: list[str]) -> int:
    if not chunk_ids:
        return 0
    col = _ensure_ready()
    col.delete(ids=chunk_ids)
    return len(chunk_ids)


def migrate_legacy_chunks(admin_uid: str) -> int:
    """Assign existing chunks without an owner to the Admin without reindexing."""
    col = _ensure_ready()
    results = col.get(include=["metadatas"])
    ids = results.get("ids", [])
    metadatas = results.get("metadatas", [])
    legacy_ids = []
    legacy_metadata = []
    for chunk_id, metadata in zip(ids, metadatas):
        updated = dict(metadata or {})
        if not updated.get("owner_uid"):
            updated["owner_uid"] = admin_uid
            legacy_ids.append(chunk_id)
            legacy_metadata.append(updated)
    if legacy_ids:
        col.update(ids=legacy_ids, metadatas=legacy_metadata)
    return len(legacy_ids)


def remove_document(doc_id: str, owner_uid: str | None = None) -> int:
    col = _ensure_ready()
    results = col.get(where=_owner_filter(doc_id, owner_uid), include=[])
    existing_ids = results.get("ids", [])
    if existing_ids:
        col.delete(ids=existing_ids)
    return len(existing_ids)


def get_document_chunks(doc_id: str, owner_uid: str | None = None) -> list[dict[str, Any]]:
    col = _ensure_ready()
    results = col.get(
        where=_owner_filter(doc_id, owner_uid), include=["documents", "metadatas"]
    )

    chunks: list[dict[str, Any]] = []
    ids = results.get("ids", [])
    docs = results.get("documents", [])
    metas = results.get("metadatas", [])

    for i, chunk_id in enumerate(ids):
        meta = metas[i] if i < len(metas) else {}
        text = docs[i] if i < len(docs) else ""
        chunks.append({"chunk_id": chunk_id, "text": text, **meta})

    chunks.sort(key=lambda item: item.get("chunk_index", 0))
    return chunks


def is_document_indexed(doc_id: str, owner_uid: str | None = None) -> bool:
    try:
        col = _ensure_ready()
        results = col.get(where=_owner_filter(doc_id, owner_uid), include=[], limit=1)
        return bool(results.get("ids"))
    except Exception as exc:
        logger.warning("Error checking index status for %s: %s", doc_id, exc)
        return False


def _count(where: dict | None) -> int:
    col = _ensure_ready()
    try:
        return col.count(where=where) if where else col.count()
    except TypeError:
        results = col.get(where=where, include=[]) if where else col.get(include=[])
        return len(results.get("ids", []))


def search(
    query_embedding: list[float],
    top_k: int = 5,
    owner_uid: str | None = None,
    repository_id: str | None = None,
    category: str | None = None,
    min_similarity: float = 0.28,
) -> list[dict[str, Any]]:
    col = _ensure_ready()
    where = _metadata_filter(owner_uid=owner_uid, repository_id=repository_id, category=category)
    total = _count(where)
    if total == 0:
        return []

    effective_k = min(max(top_k, 1), total)
    query_options = {
        "query_embeddings": [query_embedding],
        "n_results": effective_k,
        "include": ["documents", "metadatas", "distances"],
    }
    if where:
        query_options["where"] = where
    results = col.query(
        **query_options,
    )

    hits: list[dict[str, Any]] = []
    ids = results.get("ids", [[]])[0]
    docs = results.get("documents", [[]])[0]
    metas = results.get("metadatas", [[]])[0]
    distances = results.get("distances", [[]])[0]

    for i, chunk_id in enumerate(ids):
        meta = metas[i] if i < len(metas) else {}
        text = docs[i] if i < len(docs) else ""
        distance = distances[i] if i < len(distances) else 1.0
        similarity = round(max(0.0, 1.0 - distance), 4)
        if similarity < min_similarity:
            continue
        hits.append({
            "chunk_id": chunk_id,
            "text": text,
            "similarity": similarity,
            "distance": round(distance, 4),
            **meta,
        })
    return hits


def total_chunks(owner_uid: str | None = None) -> int:
    try:
        return _count({"owner_uid": owner_uid} if owner_uid else None)
    except Exception:
        return 0


def indexed_doc_ids(owner_uid: str | None = None) -> set[str]:
    try:
        col = _ensure_ready()
        options = {"include": ["metadatas"]}
        if owner_uid:
            options["where"] = {"owner_uid": owner_uid}
        metadata = col.get(**options)
        metas = metadata.get("metadatas", [])
        return {str(meta.get("doc_id", "")) for meta in metas if meta.get("doc_id")}
    except Exception as exc:
        logger.warning("Error retrieving indexed doc IDs: %s", exc)
        return set()


def is_ready() -> bool:
    return _collection is not None
