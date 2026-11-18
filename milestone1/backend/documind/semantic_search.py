from __future__ import annotations

import json
from pathlib import Path

from fastapi import HTTPException

from .config import EXTRACTED_DIR
from backend.repositories import classify_source_type


def keyword_search_documents(
    query: str,
    owner_uid: str | None = None,
    repository_id: str | None = None,
    category: str | None = None,
    source_type: str | None = None,
) -> list[dict]:
    query_text = query.strip().lower()
    if not query_text:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    from backend.database import list_document_records

    records = {
        record["stored_name"]: record
        for record in list_document_records(
            owner_uid=owner_uid,
            repository_id=repository_id,
            category=category,
        )
    }
    allowed_doc_ids = {
        stored_name.rsplit(".", 1)[0]: record
        for stored_name, record in records.items()
    }
    results = []
    for json_path in EXTRACTED_DIR.glob("*.json"):
        record = allowed_doc_ids.get(json_path.stem)
        if not record:
            continue
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        filename = record.get("original_filename") or data.get("filename") or json_path.name
        document_source_type = classify_source_type(
            record.get("category"), filename, data.get("title") or record.get("title")
        )
        if source_type and document_source_type != source_type:
            continue
        for page in data.get("pages", []):
            page_units = page.get("sections") or [{"heading": None, "text": page.get("text", "")}]
            for unit in page_units:
                page_text = unit.get("text") or ""
                if query_text not in page_text.lower():
                    continue
                text_lower = page_text.lower()
                position = text_lower.find(query_text)
                start = max(0, position - 120)
                end = min(len(page_text), position + len(query_text) + 240)
                results.append({
                    "filename": filename,
                    "original_filename": filename,
                    "stored_name": record["stored_name"],
                    "repository": record.get("repository_name") or "",
                    "repository_id": record.get("repository_id") or "",
                    "category": record.get("category") or "",
                    "document_type": record.get("category") or "",
                    "source_type": document_source_type,
                    "file_type": record.get("file_type") or "",
                    "section_heading": unit.get("heading") or "",
                    "page": page.get("page"),
                    "snippet": page_text[start:end].strip(),
                    "text": page_text,
                    "similarity": None,
                    "mode": "keyword",
                })
    return results


def get_document_chunks_by_name(stored_name: str, doc_store: object) -> list[dict]:
    if Path(stored_name).name != stored_name:
        raise HTTPException(status_code=400, detail="Invalid document filename.")
    doc_id = stored_name.rsplit(".", 1)[0]
    return doc_store.get_document_chunks(doc_id)


# ==========================================
# CONSERVATIVE ZONE-AWARE POLICY RELEVANCE
# ==========================================

import re

GENERIC_ZONE_WORDS = {
    "zone", "zones", "area", "areas", "workplace", "location", "locations",
    "different", "various", "multiple", "all", "general", "other", "these",
    "those", "specific", "designated", "work", "safety", "requires", "require",
    "required", "requirements", "requirement", "must", "applies", "apply",
    "rules", "standards", "standard", "ppe", "the", "for", "across",
}


def _normalize_zone_str(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", val.casefold()).strip()


def extract_zone_references(text: str, metadata: dict | None = None) -> list[str]:
    """
    Extract explicit workplace-zone references from text and chunk metadata.
    Avoids inventing zone names or inferring equivalence.
    """
    targets = [text or ""]
    if metadata:
        for key in ("section_heading", "filename", "original_filename", "title"):
            val = metadata.get(key)
            if val and isinstance(val, str):
                targets.append(val)
    combined = " \n ".join(targets)

    # Require an identifier after "Zone"; a generic mention of "zones" or
    # "the zone" is not evidence of a named workplace location. Also accept
    # explicit named forms such as "Construction Zone" and "Fabrication Area".
    patterns = [
        r"\bZone(?!s\b)\s*[-_:]*\s*([A-Za-z0-9]+)(?:\s*[-–—]\s*([A-Za-z][A-Za-z0-9]*))?\b",
        r"\b([A-Za-z][A-Za-z0-9]*)\s+(Zone|Area)(?:\s+([A-Z]|[0-9]+))?\b",
        r"\b(?:Bay|Sector|Building)\s*[-_:]*\s*([A-Za-z0-9]+)\b",
    ]

    found = []
    seen = set()
    for pattern in patterns:
        for match in re.finditer(pattern, combined, re.IGNORECASE):
            full_str = match.group(0).strip()
            if pattern.startswith(r"\bZone") and match.group(1).casefold() in GENERIC_ZONE_WORDS:
                continue
            if match.lastindex and match.group(2) and match.group(2).casefold() in {"zone", "area"}:
                if match.group(1).casefold() in GENERIC_ZONE_WORDS:
                    continue
            label = re.sub(r"[,.:;]+$", "", full_str).strip()
            norm = _normalize_zone_str(label)
            if norm and norm not in seen:
                seen.add(norm)
                found.append(label)

    return found


def is_zone_match(user_zone: str, candidate_zone: str) -> bool:
    """Check for an explicit normalized zone-label match."""
    u = _normalize_zone_str(user_zone)
    c = _normalize_zone_str(candidate_zone)
    if not u or not c:
        return False
    return u == c


def classify_zone_relevance(user_zone: str | None, hits: list[dict]) -> dict:
    """
    Compare user-supplied zone with zones mentioned in retrieved policy evidence.
    Classifies relevance as:
      - exact_zone_match
      - zone_not_specified
      - zone_mismatch

    Preserves all evidence as unverified or mismatched without silently discarding.
    """
    clean_user_zone = user_zone.strip() if user_zone and user_zone.strip() else None

    if not hits:
        return {
            "classification": "zone_not_specified",
            "user_supplied_zone": clean_user_zone,
            "has_exact_match": False,
            "has_mismatch": False,
            "confirmed_sources": [],
            "unverified_sources": [],
            "mismatched_sources": [],
            "summary": (
                "No policy evidence was retrieved. Policy applicability could not be verified."
                if clean_user_zone
                else "No policy evidence was retrieved, and no workplace zone was specified."
            ),
            "sources_evaluated": [],
        }

    if not clean_user_zone or clean_user_zone.casefold() in {"not specified", "none", "unknown"}:
        sources_eval = []
        for hit in hits:
            detected = extract_zone_references(hit.get("text", ""), hit)
            sources_eval.append({
                "chunk_id": hit.get("chunk_id"),
                "zone_relevance": "zone_not_specified",
                "detected_zones": detected,
            })
        return {
            "classification": "zone_not_specified",
            "user_supplied_zone": None,
            "has_exact_match": False,
            "has_mismatch": False,
            "confirmed_sources": [],
            "unverified_sources": [h.get("chunk_id") for h in hits],
            "mismatched_sources": [],
            "summary": "No workplace zone was specified by the user. Policy applicability is unverified for any specific zone.",
            "sources_evaluated": sources_eval,
        }

    confirmed_sources = []
    unverified_sources = []
    mismatched_sources = []
    sources_eval = []

    for hit in hits:
        text = hit.get("text", "")
        detected = extract_zone_references(text, hit)

        matches_user_zone = any(
            is_zone_match(clean_user_zone, detected_zone)
            for detected_zone in detected
        )

        if matches_user_zone:
            chunk_rel = "exact_zone_match"
            confirmed_sources.append(hit.get("chunk_id") or hit.get("filename"))
        elif detected:
            chunk_rel = "zone_mismatch"
            mismatched_sources.append(hit.get("chunk_id") or hit.get("filename"))
        else:
            chunk_rel = "zone_not_specified"
            unverified_sources.append(hit.get("chunk_id") or hit.get("filename"))

        sources_eval.append({
            "chunk_id": hit.get("chunk_id"),
            "zone_relevance": chunk_rel,
            "detected_zones": detected,
        })

    if confirmed_sources:
        overall_classification = "exact_zone_match"
        summary = (
            f"Exact zone match confirmed for '{clean_user_zone}' in {len(confirmed_sources)} retrieved policy source(s)."
            + (f" {len(unverified_sources)} source(s) have unverified zone applicability." if unverified_sources else "")
            + (f" {len(mismatched_sources)} source(s) specify other zones." if mismatched_sources else "")
        )
    elif mismatched_sources:
        overall_classification = "zone_mismatch"
        summary = (
            f"Retrieved policy evidence mentions other workplace zones and does not establish a connection to '{clean_user_zone}'. "
            f"Applicability to '{clean_user_zone}' could not be verified."
        )
    else:
        overall_classification = "zone_not_specified"
        summary = (
            f"No zone-specific evidence exists in retrieved documents. "
            f"Applicability of policies to '{clean_user_zone}' could not be verified."
        )

    return {
        "classification": overall_classification,
        "user_supplied_zone": clean_user_zone,
        "has_exact_match": bool(confirmed_sources),
        "has_mismatch": bool(mismatched_sources),
        "confirmed_sources": confirmed_sources,
        "unverified_sources": unverified_sources,
        "mismatched_sources": mismatched_sources,
        "summary": summary,
        "sources_evaluated": sources_eval,
    }
