from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from uuid import uuid4
from backend.repositories import classify_source_type

logger = logging.getLogger(__name__)
_COLLECTION_NAME = "documind_chunks"
_client = None
_collection = None
_persist_dir: Path | None = None
_active_collection_name = "documind_chunks"
_collection_override: ContextVar[Any | None] = ContextVar("vigilantai_chroma_collection", default=None)


def init_vector_store(persist_directory: Path) -> None:
    global _client, _collection, _persist_dir, _active_collection_name
    persist_directory.mkdir(parents=True, exist_ok=True)
    _persist_dir = persist_directory

    try:
        import chromadb
        from chromadb.config import Settings
    except ImportError as exc:
        raise RuntimeError("chromadb is not installed. Run: pip install chromadb") from exc

    logger.info("Initialising ChromaDB at %s", persist_directory)
    _client = chromadb.PersistentClient(path=str(persist_directory), settings=Settings(anonymized_telemetry=False))
    name_file = persist_directory / "active_collection.txt"
    try:
        candidate_name = name_file.read_text(encoding="utf-8").strip()
    except OSError:
        candidate_name = ""
    _active_collection_name = candidate_name if re.fullmatch(r"documind_chunks(?:_rebuild_[a-f0-9]{12})?", candidate_name) else _COLLECTION_NAME
    _collection = _client.get_or_create_collection(name=_active_collection_name, metadata={"hnsw:space": "cosine"})
    logger.info("ChromaDB ready – collection '%s' has %d entries", _active_collection_name, _collection.count())


def _ensure_ready():
    override = _collection_override.get()
    if override is not None:
        return override
    if _collection is None:
        raise RuntimeError("Vector store has not been initialised. Call init_vector_store() first.")
    return _collection


def create_shadow_collection():
    """Create a separately persisted collection for a safe whole-index rebuild."""
    if _client is None:
        raise RuntimeError("Vector store has not been initialised.")
    name = f"documind_chunks_rebuild_{uuid4().hex[:12]}"
    collection = _client.create_collection(name=name, metadata={"hnsw:space": "cosine"})
    return name, collection


@contextmanager
def use_collection(collection):
    """Route indexer reads/writes in this request context to a shadow collection."""
    token = _collection_override.set(collection)
    try:
        yield collection
    finally:
        _collection_override.reset(token)


def activate_collection(collection_name: str) -> str:
    """Atomically select a validated collection; retain the prior one for rollback."""
    global _collection, _active_collection_name
    if _client is None or _persist_dir is None:
        raise RuntimeError("Vector store has not been initialised.")
    collection = _client.get_collection(name=collection_name)
    pointer = _persist_dir / "active_collection.txt"
    temporary = _persist_dir / f".active_collection.{uuid4().hex}.tmp"
    temporary.write_text(collection_name, encoding="utf-8")
    temporary.replace(pointer)
    previous_name = _active_collection_name
    _collection = collection
    _active_collection_name = collection_name
    return previous_name


def active_collection_name() -> str:
    return _active_collection_name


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
    source_type: str | None = None,
    min_similarity: float = 0.28,
    query_text: str | None = None,
) -> list[dict[str, Any]]:
    col = _ensure_ready()
    where = _metadata_filter(owner_uid=owner_uid, repository_id=repository_id, category=category)
    collection_count = _count(None)
    ownership_where = _metadata_filter(owner_uid=owner_uid)
    owner_count = _count(ownership_where)
    total = _count(where)
    logger.info(
        "RAG retrieval filters: collection=%s persisted_path=%s chunks_before_filter=%d "
        "chunks_after_owner_filter=%d chunks_after_repository_category_filter=%d "
        "owner_filter=%s repository_filter=%s category_filter=%s",
        _active_collection_name, _persist_dir, collection_count, owner_count, total,
        owner_uid is not None, bool(repository_id), bool(category),
    )
    if total == 0:
        if collection_count == 0:
            reason = "collection_empty"
        elif owner_count == 0:
            reason = "no_chunks_for_authenticated_owner"
        else:
            reason = "repository_or_category_filter_has_no_chunks"
        logger.warning("RAG retrieval returned zero chunks: reason=%s", reason)
        return []

    effective_k = total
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
    similarity_scores: list[float] = []
    similarity_filtered = 0
    ids = results.get("ids", [[]])[0]
    docs = results.get("documents", [[]])[0]
    metas = results.get("metadatas", [[]])[0]
    distances = results.get("distances", [[]])[0]

    for i, chunk_id in enumerate(ids):
        meta = metas[i] if i < len(metas) else {}
        text = docs[i] if i < len(docs) else ""
        distance = distances[i] if i < len(distances) else 1.0
        similarity = round(max(0.0, 1.0 - distance), 4)
        similarity_scores.append(similarity)
        if similarity < min_similarity:
            continue
        similarity_filtered += 1
        canonical = _canonical_metadata(meta)
        resolved_source_type = canonical.get("source_type") or classify_source_type(
            canonical.get("category"),
            canonical.get("original_filename") or canonical.get("filename"),
            canonical.get("title"),
        )
        canonical["source_type"] = resolved_source_type
        canonical.setdefault("document_type", canonical.get("category") or "")
        if source_type and resolved_source_type != source_type:
            continue
        hit = {
            "chunk_id": chunk_id,
            "text": text,
            "similarity": similarity,
            "distance": round(distance, 4),
            **canonical,
        }
        if query_text:
            hit["relevance_score"] = _relevance_score(query_text, text, similarity)
        hits.append(hit)
    logger.info(
        "RAG retrieval similarity: queried_chunks=%d min_similarity=%.3f "
        "scores_sample=%s scores_logged=%d chunks_after_similarity_filter=%d",
        len(similarity_scores), min_similarity, similarity_scores[:25],
        min(len(similarity_scores), 25), similarity_filtered,
    )
    distinct = _deduplicate_hits(hits)
    selected = _select_section_diverse_hits(distinct, max(top_k, 1))
    logger.info(
        "RAG retrieval result counts: after_relevance_filter=%d after_deduplication=%d "
        "after_section_diversification=%d",
        similarity_filtered, len(distinct), len(selected),
    )
    if not selected:
        if not similarity_scores:
            reason = "vector_query_returned_no_candidates"
        elif not similarity_filtered:
            reason = "no_chunks_above_similarity_threshold"
        else:
            reason = "no_usable_text_after_deduplication"
        logger.warning("RAG retrieval returned zero chunks: reason=%s", reason)
    return selected


def _canonical_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Add consistent aliases while retaining legacy Chroma metadata fields."""
    result = dict(metadata or {})
    source = result.get("source") or result.get("original_filename") or result.get("filename")
    section = result.get("section") or result.get("section_heading")
    subsection = result.get("subsection") or ""
    page = result.get("page")
    try:
        page = int(page) if page not in (None, "", "None") else None
    except (TypeError, ValueError):
        page = None
    owner_id = result.get("owner_id") or result.get("owner_uid")
    if source:
        result.setdefault("source", source)
    if section:
        result.setdefault("section", section)
    if subsection:
        result.setdefault("subsection", subsection)
    result["page"] = page
    if owner_id:
        result.setdefault("owner_id", owner_id)
    if not result.get("section_heading") and (section or subsection):
        result["section_heading"] = " > ".join(part for part in (section, subsection) if part)
    return result


_QUERY_STOP_WORDS = {
    "a", "an", "and", "are", "at", "be", "before", "by", "can", "do", "does",
    "for", "from", "how", "in", "is", "it", "me", "of", "on", "or", "should",
    "the", "their", "them", "there", "this", "to", "was", "what", "when", "where", "about",
    "which", "who", "with", "would", "you",
}
_ADMIN_CONTENT_MARKERS = (
    "table of contents", "document control", "revision history", "revision record",
    "approved by", "prepared by", "document number", "effective date", "version history",
)


def _terms(text: str) -> set[str]:
    terms = {word for word in re.findall(r"[a-z0-9]+", str(text).casefold()) if len(word) > 2}
    return terms - _QUERY_STOP_WORDS


def _relevance_score(query: str, text: str, similarity: float) -> float:
    query_terms = _terms(query)
    body_terms = _terms(text)
    coverage = len(query_terms & body_terms) / max(1, len(query_terms))
    score = 0.82 * similarity + 0.18 * coverage
    normalized = " ".join(re.findall(r"[a-z0-9]+", str(text).casefold()))
    if any(marker in normalized for marker in _ADMIN_CONTENT_MARKERS) and coverage < 0.2:
        score -= 0.16
    return round(score, 6)


def _normalize_chunk_text(text: str) -> str:
    """Normalize case, whitespace, and punctuation for content comparison."""
    return " ".join(re.findall(r"[a-z0-9]+", str(text).casefold()))


def _near_duplicate(left: str, right: str) -> bool:
    # Require substantial content and a very high textual ratio to avoid
    # collapsing distinct policies that share only a short boilerplate phrase.
    if min(len(left), len(right)) < 100:
        return False
    return SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.93


_POLICY_CONDITION_MARKERS = {
    "if", "when", "unless", "only", "during", "while", "near", "inside", "within",
    "before", "after", "handling", "operating", "performing", "entering",
}


def _condition_signature(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", str(text).casefold())
    return {word for word in words if word in _POLICY_CONDITION_MARKERS}


def _same_section(left: dict, right: dict) -> bool:
    left_section = re.sub(r"\W+", " ", str(left.get("section_heading") or left.get("section") or "").casefold()).strip()
    right_section = re.sub(r"\W+", " ", str(right.get("section_heading") or right.get("section") or "").casefold()).strip()
    # Exact section identity is meaningful within one document. Chunks with no
    # section metadata can still be copies across files and are compared by text.
    if left_section or right_section:
        left_doc = left.get("doc_id") or left.get("stored_name") or left.get("source") or ""
        right_doc = right.get("doc_id") or right.get("stored_name") or right.get("source") or ""
        return bool(left_section and left_section == right_section and left_doc == right_doc)
    return True


def _are_near_duplicate_hits(left: dict, right: dict) -> bool:
    left_heading = str(left.get("section_heading") or left.get("section") or "").strip().casefold()
    right_heading = str(right.get("section_heading") or right.get("section") or "").strip().casefold()
    exact_match = _normalize_chunk_text(left.get("text", "")) == _normalize_chunk_text(right.get("text", ""))
    if exact_match:
        # Preserve identical wording when distinct headings establish different scopes.
        return not (left_heading and right_heading and left_heading != right_heading)
    # Closely worded requirements in distinct sections can carry different task or zone scope.
    if not _same_section(left, right):
        return False
    left_text = _normalize_chunk_text(left.get("text", ""))
    right_text = _normalize_chunk_text(right.get("text", ""))
    if _condition_signature(left.get("text", "")) != _condition_signature(right.get("text", "")):
        return False
    return _near_duplicate(left_text, right_text)


def _deduplicate_hits(
    hits: list[dict[str, Any]], max_results: int | None = None
) -> list[dict[str, Any]]:
    """Collapse exact and near-identical chunks, retaining the strongest hit."""
    ranked = sorted(
        hits,
        key=lambda item: float(item.get("relevance_score", item.get("similarity")) or 0),
        reverse=True,
    )
    unique: list[dict[str, Any]] = []
    normalized: list[str] = []
    for hit in ranked:
        text_key = _normalize_chunk_text(hit.get("text", ""))
        if not text_key:
            continue
        duplicate_index = next(
            (
                index for index, existing_text in enumerate(normalized)
                if _are_near_duplicate_hits(hit, unique[index])
            ),
            None,
        )
        if duplicate_index is None:
            unique.append(dict(hit))
            normalized.append(text_key)
            if max_results is not None and len(unique) >= max_results:
                break
            continue

        # Ranked order means the retained record has the highest similarity.
        existing = unique[duplicate_index]
        sources = list(existing.get("duplicate_sources", []))
        source = {
            key: hit.get(key)
            for key in ("chunk_id", "stored_name", "original_filename", "filename", "page", "section_heading")
            if hit.get(key) not in (None, "")
        }
        if source and source not in sources:
            sources.append(source)
        if sources:
            existing["duplicate_sources"] = sources

    return unique


def _section_key(hit: dict) -> tuple[str, str]:
    doc = str(hit.get("doc_id") or hit.get("stored_name") or hit.get("source") or hit.get("filename") or "")
    section = str(hit.get("section_heading") or hit.get("section") or hit.get("subsection") or "").casefold()
    section = re.sub(r"\W+", " ", section).strip()
    return doc, section


def _select_section_diverse_hits(hits: list[dict], top_k: int) -> list[dict]:
    """Take the strongest passage per section first, then backfill from remaining passages."""
    ranked = sorted(
        hits,
        key=lambda item: float(item.get("relevance_score", item.get("similarity")) or 0),
        reverse=True,
    )
    chosen: list[dict] = []
    deferred: list[dict] = []
    section_keys: set[tuple[str, str]] = set()
    for hit in ranked:
        key = _section_key(hit)
        if key not in section_keys:
            chosen.append(hit)
            section_keys.add(key)
            if len(chosen) == top_k:
                return chosen
        else:
            deferred.append(hit)
    return (chosen + deferred)[:top_k]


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
