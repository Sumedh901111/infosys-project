import json
import hashlib
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from backend.config import DATABASE_PATH, DOCUMENT_UPLOAD_DIR, MEDIA_UPLOAD_DIR, RESULTS_DIR


def _normalize_violation_item(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _violation_identity(analysis_id: str, person_id: str, item: str) -> str:
    stable_key = "\0".join((analysis_id, person_id, _normalize_violation_item(item)))
    return hashlib.sha256(stable_key.encode("utf-8")).hexdigest()


def _sync_saved_analysis_violations(connection: sqlite3.Connection, analysis: dict) -> None:
    assessment = analysis.get("safety_assessment") or {}
    if analysis.get("status") != "completed" or not isinstance(assessment, dict):
        return
    grouped: dict[tuple[str, str], list[dict]] = {}
    confirmed = list(assessment.get("violation_details") or [])
    # Older assessments may have stored explicit negative evidence in the
    # person/item record without materializing a violation_details entry.
    # Reconstruct only when that saved assessment explicitly marked the item
    # missing and retained negative-class evidence.
    for person in assessment.get("person_assessments") or []:
        person_id = str(person.get("person_id") or "").strip()
        if not person_id:
            continue
        for item_result in person.get("all_supported_items") or person.get("assessed_items") or []:
            status = str(item_result.get("status") or "").casefold()
            evidence_items = item_result.get("negative_evidence") or []
            if status not in {"explicitly_missing", "missing"} or not evidence_items:
                continue
            confirmed.extend({"person_id": person_id, "item": item_result.get("item"), **evidence} for evidence in evidence_items)

    for violation in confirmed:
        person_id = str(violation.get("person_id") or "").strip()
        item = _normalize_violation_item(violation.get("item"))
        if not person_id or item not in {"helmet", "vest", "gloves", "boots", "goggles"}:
            continue
        grouped.setdefault((person_id, item), []).append(violation)
    for (person_id, item), evidence_items in grouped.items():
        violation_id = _violation_identity(analysis["analysis_id"], person_id, item)
        evidence = [{
            key: detail[key]
            for key in ("class_name", "confidence", "bbox_xyxy", "frame_index")
            if key in detail
        } for detail in evidence_items]
        evidence = list({
            json.dumps(item, sort_keys=True, separators=(",", ":")): item
            for item in evidence
        }.values())
        evidence_json = json.dumps(evidence, separators=(",", ":"))
        violation = evidence_items[0]
        recorded_status = violation.get("resolution_status")
        resolution_status = recorded_status if recorded_status in {"pending", "resolved"} else "pending"
        resolved_at = violation.get("resolved_at") if resolution_status == "resolved" else None
        resolved_by = violation.get("resolved_by") if resolution_status == "resolved" else None
        remarks = violation.get("resolution_remarks") or violation.get("remarks")
        inserted = connection.execute(
            """
            INSERT OR IGNORE INTO violations (
                violation_id, analysis_id, person_id, item, status, created_at,
                resolved_at, resolved_by, remarks, evidence_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                violation_id,
                analysis["analysis_id"],
                person_id,
                item,
                resolution_status,
                analysis.get("created_at") or datetime.now(timezone.utc).isoformat(),
                resolved_at,
                resolved_by,
                remarks,
                evidence_json,
            ),
        )
        # Fill the additive evidence field for legacy rows without changing status/history.
        connection.execute(
            "UPDATE violations SET evidence_json = ? WHERE violation_id = ? "
            "AND (evidence_json IS NULL OR evidence_json = '')",
            (evidence_json, violation_id),
        )
        if inserted.rowcount:
            changed_at = resolved_at or analysis.get("created_at") or datetime.now(timezone.utc).isoformat()
            connection.execute(
                """
                INSERT INTO violation_resolution_history (
                    violation_id, previous_status, new_status, changed_at,
                    changed_by, remarks
                ) VALUES (?, NULL, ?, ?, ?, ?)
                """,
                (
                    violation_id,
                    resolution_status,
                    changed_at,
                    resolved_by or "system",
                    remarks or "Violation recorded from saved assessment.",
                ),
            )


@contextmanager
def database_connection() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    with database_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS analyses (
                analysis_id TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL,
                media_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                error TEXT,
                detections_json TEXT,
                annotated_filename TEXT,
                safety_assessment_json TEXT,
                owner_uid TEXT
            )
            """
        )
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(analyses)").fetchall()
        }
        if "safety_assessment_json" not in columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN safety_assessment_json TEXT")
        if "owner_uid" not in columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN owner_uid TEXT")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS violations (
                violation_id TEXT PRIMARY KEY,
                analysis_id TEXT NOT NULL,
                person_id TEXT NOT NULL,
                item TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('pending', 'resolved')),
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                resolved_by TEXT,
                remarks TEXT,
                UNIQUE (analysis_id, person_id, item),
                FOREIGN KEY (analysis_id) REFERENCES analyses(analysis_id)
            )
            """
        )
        violation_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(violations)").fetchall()
        }
        if "evidence_json" not in violation_columns:
            connection.execute("ALTER TABLE violations ADD COLUMN evidence_json TEXT")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS violation_resolution_history (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                violation_id TEXT NOT NULL,
                previous_status TEXT,
                new_status TEXT NOT NULL CHECK (new_status IN ('pending', 'resolved')),
                changed_at TEXT NOT NULL,
                changed_by TEXT NOT NULL,
                remarks TEXT,
                FOREIGN KEY (violation_id) REFERENCES violations(violation_id)
            )
            """
        )
        connection.execute("CREATE INDEX IF NOT EXISTS violations_analysis_idx ON violations(analysis_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS violations_status_idx ON violations(status)")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS analyses_created_at_idx "
            "ON analyses(created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS analyses_status_idx ON analyses(status)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                stored_name TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                file_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                indexed INTEGER DEFAULT 0,
                owner_uid TEXT
            )
            """
        )
        document_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(documents)").fetchall()
        }
        document_column_defs = {
            "owner_uid": "TEXT",
            "repository_id": "TEXT",
            "category": "TEXT",
            "title": "TEXT",
            "extraction_status": "TEXT",
            "extraction_error": "TEXT",
            "indexing_status": "TEXT",
            "chunk_count": "INTEGER DEFAULT 0",
            "embedding_model": "TEXT",
            "indexed_at": "TEXT",
            "processing_status": "TEXT",
        }
        for column_name, column_type in document_column_defs.items():
            if column_name not in document_columns:
                connection.execute(
                    f"ALTER TABLE documents ADD COLUMN {column_name} {column_type}"
                )
        connection.execute(
            "UPDATE documents SET category = 'Other Documents' WHERE category IS NULL OR category = ''"
        )
        connection.execute(
            "UPDATE documents SET processing_status = 'uploaded' WHERE processing_status IS NULL OR processing_status = ''"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS repositories (
                repository_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                owner_uid TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS media_uploads (
                stored_filename TEXT PRIMARY KEY,
                owner_uid TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute("CREATE INDEX IF NOT EXISTS analyses_owner_idx ON analyses(owner_uid)")
        connection.execute("CREATE INDEX IF NOT EXISTS documents_owner_idx ON documents(owner_uid)")
        connection.execute("CREATE INDEX IF NOT EXISTS documents_repository_idx ON documents(repository_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS documents_category_idx ON documents(category)")
        connection.execute("CREATE INDEX IF NOT EXISTS media_uploads_owner_idx ON media_uploads(owner_uid)")
        connection.execute("CREATE INDEX IF NOT EXISTS repositories_owner_idx ON repositories(owner_uid)")
        existing_assessments = connection.execute(
            "SELECT analysis_id, status, created_at, safety_assessment_json FROM analyses "
            "WHERE status = 'completed' AND safety_assessment_json IS NOT NULL"
        ).fetchall()
        for row in existing_assessments:
            _sync_saved_analysis_violations(connection, {
                "analysis_id": row["analysis_id"],
                "status": row["status"],
                "created_at": row["created_at"],
                "safety_assessment": json.loads(row["safety_assessment_json"] or "{}"),
            })


def ownership_schema_ready() -> bool:
    """Check ownership schema without writing to the project database."""
    if not DATABASE_PATH.is_file():
        return False
    try:
        connection = sqlite3.connect(f"{DATABASE_PATH.as_uri()}?mode=ro", uri=True)
        try:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            if not {"analyses", "documents", "media_uploads"}.issubset(tables):
                return False
            for table in ("analyses", "documents", "media_uploads"):
                columns = {
                    row[1]
                    for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if "owner_uid" not in columns:
                    return False
            return True
        finally:
            connection.close()
    except sqlite3.Error:
        return False


def migrate_legacy_ownership(admin_uid: str) -> None:
    """Assign unowned database rows and existing local files to the Admin."""
    if not admin_uid:
        raise ValueError("An Admin UID is required for ownership migration.")

    initialize_database()
    with database_connection() as connection:
        connection.execute("UPDATE analyses SET owner_uid = ? WHERE owner_uid IS NULL", (admin_uid,))
        connection.execute("UPDATE documents SET owner_uid = ? WHERE owner_uid IS NULL", (admin_uid,))
        connection.execute("UPDATE media_uploads SET owner_uid = ? WHERE owner_uid IS NULL", (admin_uid,))

        if DOCUMENT_UPLOAD_DIR.is_dir():
            for path in DOCUMENT_UPLOAD_DIR.iterdir():
                if not path.is_file() or path.name.startswith("."):
                    continue
                connection.execute(
                    """
                    INSERT OR IGNORE INTO documents (
                        stored_name, original_filename, file_type, size_bytes,
                        created_at, indexed, owner_uid
                    ) VALUES (?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        path.name,
                        path.name,
                        path.suffix.lstrip(".").upper() or "DOC",
                        path.stat().st_size,
                        datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                        admin_uid,
                    ),
                )
                connection.execute(
                    "UPDATE documents SET owner_uid = ? WHERE stored_name = ? AND owner_uid IS NULL",
                    (admin_uid, path.name),
                )

        if MEDIA_UPLOAD_DIR.is_dir():
            for path in MEDIA_UPLOAD_DIR.iterdir():
                if not path.is_file() or path.name.startswith("."):
                    continue
                connection.execute(
                    """
                    INSERT OR IGNORE INTO media_uploads (stored_filename, owner_uid, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (
                        path.name,
                        admin_uid,
                        datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                    ),
                )


def register_media_upload(stored_filename: str, owner_uid: str) -> None:
    with database_connection() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO media_uploads (stored_filename, owner_uid, created_at) VALUES (?, ?, ?)",
            (stored_filename, owner_uid, datetime.now(timezone.utc).isoformat()),
        )


def create_analysis(record: dict) -> dict:
    created_at = datetime.now(timezone.utc).isoformat()
    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO analyses (
                analysis_id, original_filename, stored_filename, media_type,
                size_bytes, status, created_at, error, detections_json,
                annotated_filename, safety_assessment_json, owner_uid
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["analysis_id"],
                record["original_filename"],
                record["stored_filename"],
                record["media_type"],
                record["size_bytes"],
                record["status"],
                created_at,
                record.get("error"),
                json.dumps(record["detections"]) if record.get("detections") is not None else None,
                record.get("annotated_filename"),
                json.dumps(record["safety_assessment"]) if record.get("safety_assessment") is not None else None,
                record.get("owner_uid"),
            ),
        )
        _sync_saved_analysis_violations(connection, {
            **record,
            "created_at": created_at,
        })

    return get_analysis(record["analysis_id"])


def _serialize_record(row: sqlite3.Row) -> dict:
    record = dict(row)
    record["detections"] = json.loads(record.pop("detections_json") or "[]")
    assessment_json = record.pop("safety_assessment_json", None)
    record["safety_assessment"] = json.loads(assessment_json) if assessment_json else None
    return record


def _attach_violation_resolution(records: list[dict]) -> list[dict]:
    analysis_ids = list(dict.fromkeys(record["analysis_id"] for record in records))
    if not analysis_ids:
        return records
    resolution_by_key = {}
    with database_connection() as connection:
        for start in range(0, len(analysis_ids), 500):
            batch = analysis_ids[start:start + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = connection.execute(
                f"SELECT violation_id, analysis_id, person_id, item, status, created_at, resolved_at, resolved_by, remarks, evidence_json "
                f"FROM violations WHERE analysis_id IN ({placeholders})",
                batch,
            ).fetchall()
            for row in rows:
                resolution_by_key[(row["analysis_id"], row["person_id"], _normalize_violation_item(row["item"]))] = dict(row)
    for record in records:
        assessment = record.get("safety_assessment")
        if not isinstance(assessment, dict):
            continue
        details = assessment.setdefault("violation_details", [])
        represented = set()
        for violation in details:
            person_id = str(violation.get("person_id") or "").strip()
            item = _normalize_violation_item(violation.get("item"))
            if person_id and item:
                represented.add((person_id, item))
            resolution = resolution_by_key.get((record["analysis_id"], person_id, item))
            if resolution:
                violation.update({
                    "violation_id": resolution["violation_id"],
                    "resolution_status": resolution["status"],
                    "resolved_at": resolution["resolved_at"],
                    "resolved_by": resolution["resolved_by"],
                    "resolution_remarks": resolution["remarks"],
                })
            else:
                violation.setdefault("resolution_status", "pending")
        for (analysis_id, person_id, item), resolution in resolution_by_key.items():
            if analysis_id != record["analysis_id"] or (person_id, item) in represented:
                continue
            try:
                evidence = json.loads(resolution.get("evidence_json") or "[]")
            except (TypeError, json.JSONDecodeError):
                evidence = []
            details.append({
                "violation_id": resolution["violation_id"],
                "person_id": person_id,
                "item": item,
                "description": f"Missing {item.title()}",
                "resolution_status": resolution["status"],
                "created_at": resolution["created_at"],
                "resolved_at": resolution["resolved_at"],
                "resolved_by": resolution["resolved_by"],
                "resolution_remarks": resolution["remarks"],
                "evidence": evidence,
            })
    return records


def list_violations(owner_uid: str | None = None, status: str | None = None) -> list[dict]:
    conditions = []
    parameters = []
    if owner_uid is not None:
        conditions.append("a.owner_uid = ?")
        parameters.append(owner_uid)
    if status:
        conditions.append("v.status = ?")
        parameters.append(status)
    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT v.violation_id, v.analysis_id, v.person_id, v.item, v.status,
                   v.created_at, v.resolved_at, v.resolved_by, v.remarks, v.evidence_json,
                   a.original_filename, a.media_type
            FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id
            """ + where_clause + " ORDER BY v.created_at DESC, v.violation_id",
            parameters,
        ).fetchall()
    items = [dict(row) for row in rows]
    for item in items:
        try:
            item["evidence"] = json.loads(item.pop("evidence_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["evidence"] = []
    return items


def update_violation_status(
    violation_id: str,
    status: str,
    changed_by: str,
    remarks: str | None = None,
    owner_uid: str | None = None,
) -> dict | None:
    if status not in {"pending", "resolved"}:
        raise ValueError("Unsupported violation resolution status.")
    now = datetime.now(timezone.utc).isoformat()
    with database_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        query = (
            "SELECT v.* FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id "
            "WHERE v.violation_id = ?"
        )
        parameters = [violation_id]
        if owner_uid is not None:
            query += " AND a.owner_uid = ?"
            parameters.append(owner_uid)
        current = connection.execute(query, parameters).fetchone()
        if current is None:
            return None
        previous_status = current["status"]
        if previous_status == status:
            return {"conflict": True, "status": previous_status}
        resolved_at = now if status == "resolved" else None
        resolved_by = changed_by if status == "resolved" else None
        connection.execute(
            "UPDATE violations SET status = ?, resolved_at = ?, resolved_by = ?, remarks = ? WHERE violation_id = ?",
            (status, resolved_at, resolved_by, remarks, violation_id),
        )
        connection.execute(
            """
            INSERT INTO violation_resolution_history (
                violation_id, previous_status, new_status, changed_at, changed_by, remarks
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (violation_id, previous_status, status, now, changed_by, remarks),
        )
        updated = connection.execute(
            "SELECT * FROM violations WHERE violation_id = ?", (violation_id,)
        ).fetchone()
    return dict(updated)


def get_violation_history(violation_id: str, owner_uid: str | None = None) -> list[dict] | None:
    with database_connection() as connection:
        query = (
            "SELECT h.event_id, h.violation_id, h.previous_status, h.new_status, h.changed_at, h.changed_by, h.remarks "
            "FROM violation_resolution_history h JOIN violations v ON v.violation_id = h.violation_id "
            "JOIN analyses a ON a.analysis_id = v.analysis_id WHERE h.violation_id = ?"
        )
        parameters = [violation_id]
        if owner_uid is not None:
            query += " AND a.owner_uid = ?"
            parameters.append(owner_uid)
        exists = connection.execute(
            "SELECT 1 FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id WHERE v.violation_id = ?"
            + (" AND a.owner_uid = ?" if owner_uid is not None else ""),
            parameters,
        ).fetchone()
        if not exists:
            return None
        rows = connection.execute(query + " ORDER BY h.event_id", parameters).fetchall()
    return [dict(row) for row in rows]


def get_analysis(analysis_id: str, owner_uid: str | None = None) -> dict | None:
    owner_clause = " AND owner_uid = ?" if owner_uid is not None else ""
    parameters = (analysis_id, owner_uid) if owner_uid is not None else (analysis_id,)
    with database_connection() as connection:
        row = connection.execute(
            f"SELECT * FROM analyses WHERE analysis_id = ?{owner_clause}", parameters
        ).fetchone()

    if not row:
        return None
    return _attach_violation_resolution([_serialize_record(row)])[0]


def list_analyses(
    limit: int = 50,
    status: str | None = None,
    media_type: str | None = None,
    violation: bool | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    owner_uid: str | None = None,
    resolution_status: str | None = None,
    violation_category: str | None = None,
    offset: int = 0,
) -> list[dict]:
    conditions = []
    parameters = []

    if owner_uid is not None:
        conditions.append("owner_uid = ?")
        parameters.append(owner_uid)

    if status:
        conditions.append("status = ?")
        parameters.append(status)
    if media_type:
        conditions.append("media_type = ?")
        parameters.append(media_type)
    if date_from:
        conditions.append("substr(created_at, 1, 10) >= ?")
        parameters.append(date_from)
    if date_to:
        conditions.append("substr(created_at, 1, 10) <= ?")
        parameters.append(date_to)
    if resolution_status in {"pending", "resolved"}:
        conditions.append(
            "analysis_id IN (SELECT analysis_id FROM violations WHERE status = ?)"
        )
        parameters.append(resolution_status)
    if violation_category:
        conditions.append(
            "analysis_id IN (SELECT analysis_id FROM violations WHERE item = ?)"
        )
        parameters.append(violation_category)
    if violation is True:
        conditions.append("analysis_id IN (SELECT analysis_id FROM violations)")
    elif violation is False:
        conditions.append("analysis_id NOT IN (SELECT analysis_id FROM violations)")

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with database_connection() as connection:
        rows = connection.execute(
            f"SELECT * FROM analyses{where_clause} ORDER BY created_at DESC, analysis_id DESC LIMIT ? OFFSET ?",
            (*parameters, max(1, min(limit, 201)), max(0, offset)),
        ).fetchall()

    return _attach_violation_resolution([_serialize_record(row) for row in rows])


def analytics_summary(
    start_date: str | None = None,
    end_date: str | None = None,
    media_type: str | None = None,
    status: str | None = None,
    detection_class: str | None = None,
    safety_rules_configured: bool = False,
    safety_rule_config: dict | None = None,
    owner_uid: str | None = None,
) -> dict:
    conditions = []
    parameters = []

    if owner_uid is not None:
        conditions.append("owner_uid = ?")
        parameters.append(owner_uid)

    if start_date:
        conditions.append("substr(created_at, 1, 10) >= ?")
        parameters.append(start_date)
    if end_date:
        conditions.append("substr(created_at, 1, 10) <= ?")
        parameters.append(end_date)
    if media_type:
        conditions.append("media_type = ?")
        parameters.append(media_type)
    if status:
        conditions.append("status = ?")
        parameters.append(status)

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with database_connection() as connection:
        rows = connection.execute(
            f"SELECT analysis_id, original_filename, status, media_type, created_at, detections_json, safety_assessment_json FROM analyses{where_clause} ORDER BY created_at",
            parameters,
        ).fetchall()

    base_records = []
    available_classes = set()
    for row in rows:
        detections = json.loads(row["detections_json"] or "[]")
        assessment_json = row["safety_assessment_json"]
        record = {
            "analysis_id": row["analysis_id"],
            "original_filename": row["original_filename"],
            "status": row["status"],
            "media_type": row["media_type"],
            "created_at": row["created_at"],
            "detections": detections,
            "safety_assessment": json.loads(assessment_json) if assessment_json else None,
        }
        base_records.append(record)
        if record["status"] == "completed":
            available_classes.update(
                str(item["class_name"])
                for item in detections
                if item.get("class_name")
            )

    records = base_records
    if detection_class:
        records = base_records
        if detection_class:
            # Filter records to those containing the specified detection class (case‑insensitive)
            records = [
                record
                for record in base_records
                if record["status"] == "completed"
                and any(
                    (item.get("class_name") or "").lower() == detection_class.lower()
                    for item in record["detections"]
                )
            ]

    completed_records = [record for record in records if record["status"] == "completed"]
    failed_count = sum(record["status"] == "failed" for record in records)
    status_counts: dict[str, int] = {}
    for record in records:
        current_status = record["status"]
        status_counts[current_status] = status_counts.get(current_status, 0) + 1

    # Canonical PPE categories deliberately exclude explicit absence classes such as
    # ``no_gloves``: those are assessment evidence, not equipment detections.
    ppe_categories = {
        "helmet": {"helmet", "hardhat", "hard hat"},
        "safety vest": {"vest", "safety vest", "high visibility vest", "hi vis vest"},
        "gloves": {"glove", "gloves", "safety gloves"},
        "safety boots": {"boot", "boots", "safety boot", "safety boots", "footwear"},
        "goggles": {"goggle", "goggles", "safety goggles", "glasses", "eye protection"},
    }
    category_labels = {
        "helmet": "Helmet",
        "safety vest": "Vest",
        "gloves": "Gloves",
        "safety boots": "Boots",
        "goggles": "Goggles",
    }
    normalized_categories = {
        re.sub(r"[^a-z0-9]+", " ", label.casefold()).strip(): category
        for category, aliases in ppe_categories.items()
        for label in aliases
    }
    ppe_counts: dict[str, int] = {category: 0 for category in ppe_categories}
    class_counts: dict[str, int] = {}
    label_display_map: dict[str, str] = {}
    activity_counts: dict[str, int] = {}
    image_count = 0
    video_count = 0
    detection_count = 0
    people_detected_count = 0
    confidence_scores = []
    person_scores = []
    configured_score_points = 0.0
    configured_score_denominator = 0.0
    risk_counts: dict[str, int] = {}
    score_activity: dict[str, list[float]] = {}
    assessed_analyses_count = 0
    assessed_person_count = 0
    insufficient_person_count = 0
    model_indicated_violation_count = 0

    for record in completed_records:
        if record["media_type"] == "image":
            image_count += 1
        elif record["media_type"] == "video":
            video_count += 1

        day = record["created_at"][:10]
        activity_counts[day] = activity_counts.get(day, 0) + 1
        all_detections = record["detections"]
        detections = [
            item
            for item in all_detections
            if not detection_class
            or str(item.get("class_name") or "").casefold() == detection_class.casefold()
        ]
        detection_count += len(detections)
        detected_people = sum(
            1
            for item in all_detections
            if str(item.get("class_name") or "").strip().lower() == "person"
        )
        people_detected_count += detected_people

        for detection in detections:
            label = detection.get("class_name")
            if not label:
                continue
            normalized_label = re.sub(r"[^a-z0-9]+", " ", str(label).casefold()).strip()
            category = normalized_categories.get(normalized_label)
            if category:
                ppe_counts[category] += 1
            # Keep the legacy all-class distribution intact for existing API clients.
            class_key = str(label).casefold()
            class_counts[class_key] = class_counts.get(class_key, 0) + 1
            label_display_map.setdefault(class_key, str(label).title())
            confidence = detection.get("confidence")
            if isinstance(confidence, (int, float)) and 0 <= confidence <= 1:
                confidence_scores.append(float(confidence))

        assessment = record["safety_assessment"]
        if not assessment or assessment.get("status") not in {"completed", "insufficient_data"}:
            continue
        assessed_analyses_count += 1
        people = assessment.get("person_assessments", [])
        assessed_person_count += len(people)
        for person in people:
            score = person.get("safety_score")
            if isinstance(score, (int, float)) and 0 <= score <= 100:
                numeric_score = float(score)
                person_scores.append(numeric_score)
                assessed_items = person.get("assessed_items") or []
                weights = [
                    float(item["weight"])
                    for item in assessed_items
                    if isinstance(item, dict)
                    and isinstance(item.get("weight"), (int, float))
                    and item["weight"] > 0
                ]
                if not weights:
                    assessment_weights = assessment.get("weights") or {}
                    configured_items = person.get("configured_items") or assessment.get("configured_required_items") or []
                    weights = [
                        float(assessment_weights.get(item, 1))
                        for item in configured_items
                        if isinstance(assessment_weights.get(item, 1), (int, float))
                        and assessment_weights.get(item, 1) > 0
                    ]
                score_denominator = sum(weights) or 1.0
                configured_score_points += numeric_score * score_denominator
                configured_score_denominator += score_denominator
                score_activity.setdefault(day, []).append(numeric_score)
                risk_level = str(person.get("risk_level", "unknown"))
                risk_counts[risk_level] = risk_counts.get(risk_level, 0) + 1
            else:
                insufficient_person_count += 1

    violation_counts: dict[str, int] = {category: 0 for category in ppe_categories}
    resolution_counts = {"pending": 0, "resolved": 0}
    analysis_ids = list(dict.fromkeys(record["analysis_id"] for record in records))
    with database_connection() as connection:
        for start in range(0, len(analysis_ids), 500):
            batch = analysis_ids[start:start + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = connection.execute(
                f"SELECT status, item, COUNT(*) AS total FROM violations "
                f"WHERE analysis_id IN ({placeholders}) GROUP BY status, item",
                batch,
            ).fetchall()
            for row in rows:
                resolution_counts[row["status"]] += row["total"]
                category = normalized_categories.get(
                    re.sub(r"[^a-z0-9]+", " ", str(row["item"] or "").casefold()).strip()
                )
                if category:
                    violation_counts[category] += row["total"]
    model_indicated_violation_count = sum(resolution_counts.values())

    confidence_histogram = []
    if confidence_scores:
        bins = [0] * 10
        for confidence in confidence_scores:
            bins[min(int(confidence * 10), 9)] += 1
        confidence_histogram = [
            {
                "label": f"{index / 10:.1f}-{(index + 1) / 10:.1f}",
                "count": count,
            }
            for index, count in enumerate(bins)
        ]

    score_bins = [0] * 5
    for score in person_scores:
        score_bins[min(int(score // 20), 4)] += 1
    score_distribution = [
        {"label": f"{index * 20}-{index * 20 + 19 if index < 4 else 100}", "count": count}
        for index, count in enumerate(score_bins)
    ] if person_scores else []

    filtered_dates = [record["created_at"][:10] for record in records]

    return {
        "completed_analyses": len(completed_records),
        "images_analyzed": image_count,
        "videos_analyzed": video_count,
        "total_detections": detection_count,
        "ppe_detection_count": sum(ppe_counts.values()),
        "total_people_detected": people_detected_count,
        "failed_analyses": failed_count,
        "total_violations": None,
        "safety_rules_configured": safety_rules_configured,
        "assessed_analyses_count": assessed_analyses_count,
        "assessed_person_count": assessed_person_count,
        "scored_person_count": len(person_scores),
        "insufficient_person_count": insufficient_person_count,
        "mean_person_score": round(sum(person_scores) / len(person_scores), 1) if person_scores else None,
        "model_indicated_violation_count": model_indicated_violation_count,
        "confirmed_violation_count": model_indicated_violation_count,
        "resolved_violation_count": resolution_counts["resolved"],
        "pending_violation_count": resolution_counts["pending"],
        "resolution_tracking_available": True,
        "resolution_percentage": round(100 * resolution_counts["resolved"] / model_indicated_violation_count, 1)
        if model_indicated_violation_count else None,
        "configured_ppe_score_percent": round(configured_score_points / configured_score_denominator, 1)
        if configured_score_denominator else None,
        "safety_rule_config": safety_rule_config if safety_rules_configured else None,
        "scheduled_jobs_available": False,
        "queued_analyses": [
            {
                "analysis_id": record["analysis_id"],
                "original_filename": record["original_filename"],
                "media_type": record["media_type"],
                "status": record["status"],
                "created_at": record["created_at"],
            }
            for record in records
            if record["status"] in {"pending", "processing", "queued"}
        ],
        "filtered_analysis_count": len(records),
        "confidence_sample_count": len(confidence_scores),
        "available_detection_classes": sorted(available_classes),
        "applied_filters": {
            "start_date": start_date,
            "end_date": end_date,
            "media_type": media_type,
            "status": status,
            "detection_class": detection_class,
        },
        "data_range": {
            "first_date": min(filtered_dates) if filtered_dates else None,
            "last_date": max(filtered_dates) if filtered_dates else None,
        },
        "class_distribution": [
            {"label": label_display_map.get(label, label.title()), "count": count}
            for label, count in sorted(class_counts.items())
        ],
        "ppe_class_distribution": [
            {"label": category_labels[category], "count": count}
            for category, count in ppe_counts.items()
        ],
        "media_distribution": [
            {"label": label, "count": count}
            for label, count in (("image", image_count), ("video", video_count))
        ],
        "status_distribution": [
            {"label": label, "count": count}
            for label, count in sorted(status_counts.items())
        ],
        "confidence_histogram": confidence_histogram,
        "person_score_distribution": score_distribution,
        "person_risk_distribution": [
            {"label": label, "count": count}
            for label, count in sorted(risk_counts.items())
        ],
        "person_score_trend": [
            {
                "date": day,
                "average_score": round(sum(scores) / len(scores), 1),
                "scored_people": len(scores),
            }
            for day, scores in sorted(score_activity.items())
        ],
        "violation_distribution": [
            {"label": f"Missing {category_labels[category]}", "count": count}
            for category, count in violation_counts.items()
            if count
        ],
        "activity": [
            {"date": date, "count": count}
            for date, count in sorted(activity_counts.items())
        ],
    }


def _serialize_document(row: sqlite3.Row | dict) -> dict:
    data = dict(row)
    data["indexed"] = bool(data.get("indexed"))
    data["chunk_count"] = int(data.get("chunk_count") or 0)
    data["category"] = data.get("category") or "Other Documents"
    data["processing_status"] = data.get("processing_status") or "uploaded"
    data["title"] = data.get("title") or data.get("original_filename")
    return data


def save_document_record(record: dict) -> dict:
    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO documents (
                stored_name, original_filename, file_type, size_bytes, created_at, indexed,
                owner_uid, repository_id, category, title, extraction_status, extraction_error,
                indexing_status, chunk_count, embedding_model, indexed_at, processing_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(stored_name) DO UPDATE SET
                original_filename = excluded.original_filename,
                file_type = excluded.file_type,
                size_bytes = excluded.size_bytes,
                indexed = excluded.indexed,
                owner_uid = COALESCE(documents.owner_uid, excluded.owner_uid),
                repository_id = COALESCE(excluded.repository_id, documents.repository_id),
                category = COALESCE(excluded.category, documents.category),
                title = COALESCE(excluded.title, documents.title),
                extraction_status = COALESCE(excluded.extraction_status, documents.extraction_status),
                extraction_error = excluded.extraction_error,
                indexing_status = COALESCE(excluded.indexing_status, documents.indexing_status),
                chunk_count = COALESCE(excluded.chunk_count, documents.chunk_count),
                embedding_model = COALESCE(excluded.embedding_model, documents.embedding_model),
                indexed_at = COALESCE(excluded.indexed_at, documents.indexed_at),
                processing_status = COALESCE(excluded.processing_status, documents.processing_status)
            """,
            (
                record["stored_name"],
                record["original_filename"],
                record["file_type"],
                record["size_bytes"],
                record.get("created_at") or datetime.now(timezone.utc).isoformat(),
                1 if record.get("indexed") else 0,
                record.get("owner_uid"),
                record.get("repository_id"),
                record.get("category") or "Other Documents",
                record.get("title") or record["original_filename"],
                record.get("extraction_status"),
                record.get("extraction_error"),
                record.get("indexing_status"),
                record.get("chunk_count") or 0,
                record.get("embedding_model"),
                record.get("indexed_at"),
                record.get("processing_status") or "uploaded",
            ),
        )
    return get_document_record(record["stored_name"]) or {}


def get_document_record(stored_name: str, owner_uid: str | None = None) -> dict | None:
    owner_clause = " AND d.owner_uid = ?" if owner_uid is not None else ""
    parameters = (stored_name, owner_uid) if owner_uid is not None else (stored_name,)
    with database_connection() as connection:
        row = connection.execute(
            f"""
            SELECT d.*, r.name AS repository_name
            FROM documents d
            LEFT JOIN repositories r ON r.repository_id = d.repository_id
            WHERE d.stored_name = ?{owner_clause}
            """,
            parameters,
        ).fetchone()
    return _serialize_document(row) if row else None


def update_document_indexed(stored_name: str, indexed: bool, owner_uid: str | None = None) -> None:
    update_document_index_state(
        stored_name,
        indexed=indexed,
        indexing_status="indexed" if indexed else "not_indexed",
        owner_uid=owner_uid,
    )


def update_document_index_state(
    stored_name: str,
    *,
    indexed: bool,
    indexing_status: str,
    chunk_count: int | None = None,
    embedding_model: str | None = None,
    indexed_at: str | None = None,
    owner_uid: str | None = None,
) -> None:
    assignments = ["indexed = ?", "indexing_status = ?"]
    parameters: list = [1 if indexed else 0, indexing_status]
    if chunk_count is not None:
        assignments.append("chunk_count = ?")
        parameters.append(chunk_count)
    if embedding_model is not None:
        assignments.append("embedding_model = ?")
        parameters.append(embedding_model)
    if indexed_at is not None:
        assignments.append("indexed_at = ?")
        parameters.append(indexed_at)
    owner_clause = " AND owner_uid = ?" if owner_uid is not None else ""
    parameters.append(stored_name)
    if owner_uid is not None:
        parameters.append(owner_uid)
    with database_connection() as connection:
        connection.execute(
            f"UPDATE documents SET {', '.join(assignments)} WHERE stored_name = ?{owner_clause}",
            parameters,
        )


def update_document_extraction_state(
    stored_name: str,
    *,
    extraction_status: str,
    extraction_error: str | None = None,
    title: str | None = None,
    processing_status: str | None = None,
) -> None:
    assignments = ["extraction_status = ?", "extraction_error = ?"]
    parameters: list = [extraction_status, extraction_error]
    if title:
        assignments.append("title = ?")
        parameters.append(title)
    if processing_status:
        assignments.append("processing_status = ?")
        parameters.append(processing_status)
    parameters.append(stored_name)
    with database_connection() as connection:
        connection.execute(
            f"UPDATE documents SET {', '.join(assignments)} WHERE stored_name = ?",
            parameters,
        )


def list_document_records(
    owner_uid: str | None = None,
    *,
    repository_id: str | None = None,
    category: str | None = None,
    file_type: str | None = None,
    status: str | None = None,
    title: str | None = None,
) -> list[dict]:
    conditions = []
    parameters: list = []
    if owner_uid is not None:
        conditions.append("d.owner_uid = ?")
        parameters.append(owner_uid)
    if repository_id:
        conditions.append("d.repository_id = ?")
        parameters.append(repository_id)
    if category:
        conditions.append("d.category = ?")
        parameters.append(category)
    if file_type:
        conditions.append("UPPER(d.file_type) = ?")
        parameters.append(file_type.upper())
    if title:
        conditions.append("(d.title LIKE ? OR d.original_filename LIKE ?)")
        like = f"%{title}%"
        parameters.extend([like, like])
    if status:
        normalized = status.strip().lower()
        if normalized == "indexed":
            conditions.append("d.indexed = 1")
        elif normalized == "uploaded":
            conditions.append("(d.extraction_status IS NULL OR d.extraction_status = '')")
        else:
            conditions.append("(LOWER(d.extraction_status) = ? OR LOWER(d.processing_status) = ? OR LOWER(d.indexing_status) = ?)")
            parameters.extend([normalized, normalized, normalized])

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with database_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT d.*, r.name AS repository_name
            FROM documents d
            LEFT JOIN repositories r ON r.repository_id = d.repository_id
            {where_clause}
            ORDER BY d.created_at DESC
            """,
            parameters,
        ).fetchall()
    return [_serialize_document(row) for row in rows]


def delete_document_record(stored_name: str, owner_uid: str | None = None) -> None:
    owner_clause = " AND owner_uid = ?" if owner_uid is not None else ""
    parameters = (stored_name, owner_uid) if owner_uid is not None else (stored_name,)
    with database_connection() as connection:
        connection.execute(
            f"DELETE FROM documents WHERE stored_name = ?{owner_clause}", parameters
        )


def create_repository(record: dict) -> dict:
    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO repositories (repository_id, name, description, owner_uid, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                record["repository_id"],
                record["name"].strip(),
                (record.get("description") or "").strip(),
                record["owner_uid"],
                record.get("created_at") or datetime.now(timezone.utc).isoformat(),
            ),
        )
    return get_repository(record["repository_id"]) or {}


def get_repository(repository_id: str, owner_uid: str | None = None) -> dict | None:
    owner_clause = " AND owner_uid = ?" if owner_uid is not None else ""
    parameters = (repository_id, owner_uid) if owner_uid is not None else (repository_id,)
    with database_connection() as connection:
        row = connection.execute(
            f"SELECT * FROM repositories WHERE repository_id = ?{owner_clause}",
            parameters,
        ).fetchone()
    return dict(row) if row else None


def list_repositories(owner_uid: str | None = None) -> list[dict]:
    conditions = []
    parameters: list = []
    if owner_uid is not None:
        conditions.append("r.owner_uid = ?")
        parameters.append(owner_uid)
    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with database_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT r.*, COUNT(d.stored_name) AS document_count
            FROM repositories r
            LEFT JOIN documents d ON d.repository_id = r.repository_id
            {where_clause}
            GROUP BY r.repository_id
            ORDER BY r.name COLLATE NOCASE
            """,
            parameters,
        ).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        item["document_count"] = int(item.get("document_count") or 0)
        results.append(item)
    return results


def delete_repository(repository_id: str, owner_uid: str | None = None) -> None:
    record = get_repository(repository_id, owner_uid=owner_uid)
    if not record:
        return
    with database_connection() as connection:
        linked = connection.execute(
            "SELECT COUNT(*) FROM documents WHERE repository_id = ?",
            (repository_id,),
        ).fetchone()[0]
        if linked:
            raise ValueError("Repository still contains documents. Move or delete them first.")
        owner_clause = " AND owner_uid = ?" if owner_uid is not None else ""
        parameters = (repository_id, owner_uid) if owner_uid is not None else (repository_id,)
        connection.execute(
            f"DELETE FROM repositories WHERE repository_id = ?{owner_clause}",
            parameters,
        )
