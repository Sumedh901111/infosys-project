import json
import hashlib
import math
import re
import sqlite3
from uuid import uuid4
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator

from backend.config import DATABASE_PATH, DOCUMENT_UPLOAD_DIR, MEDIA_UPLOAD_DIR, RESULTS_DIR


# Retained only to identify and remove metadata fabricated by the old migration.
_LEGACY_WORKPLACE_LOCATIONS = (
    "Zone A - Framing",
    "Zone B - Scaffolding",
    "Loading Dock 4",
    "Warehouse Floor",
    "Welding Workshop",
    "Assembly Line 2",
)

_LEGACY_WORKPLACE_DEPARTMENTS = (
    "Site Construction",
    "Logistics & Staging",
    "Civil Engineering",
    "Fabrication",
    "Safety Operations",
)

PPE_SEVERITY_MAP = {
    "helmet": "Critical",
    "vest": "High",
    "boots": "High",
    "goggles": "Medium",
    "gloves": "Medium",
}


def _legacy_workplace_location(analysis_id: str) -> str:
    hash_val = int(hashlib.md5(str(analysis_id or "").encode("utf-8")).hexdigest(), 16)
    return _LEGACY_WORKPLACE_LOCATIONS[hash_val % len(_LEGACY_WORKPLACE_LOCATIONS)]


def _legacy_workplace_department(analysis_id: str, item: str) -> str:
    hash_val = int(hashlib.md5(f"{analysis_id}:{item}".encode("utf-8")).hexdigest(), 16)
    return _LEGACY_WORKPLACE_DEPARTMENTS[hash_val % len(_LEGACY_WORKPLACE_DEPARTMENTS)]


def _normalize_violation_item(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _validate_violation_date_range(start_date: str | None, end_date: str | None) -> None:
    if any(value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (start_date, end_date)):
        raise ValueError("Dates must be valid YYYY-MM-DD values.")
    try:
        start = date.fromisoformat(start_date) if start_date else None
        end = date.fromisoformat(end_date) if end_date else None
    except (TypeError, ValueError) as error:
        raise ValueError("Dates must be valid YYYY-MM-DD values.") from error
    if start and end and start > end:
        raise ValueError("From date must be on or before To date.")


def _like_search_term(value: str) -> str:
    """Escape SQL LIKE metacharacters so user input is searched literally."""
    escaped = value.strip().casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _violation_identity(analysis_id: str, person_id: str, item: str) -> str:
    stable_key = "\0".join((analysis_id, person_id, _normalize_violation_item(item)))
    return hashlib.sha256(stable_key.encode("utf-8")).hexdigest()


_NEGATIVE_CLASS_TO_ITEM = {
    "no helmet": "helmet", "no hardhat": "helmet", "no vest": "vest",
    "no glove": "gloves", "no gloves": "gloves", "no boot": "boots",
    "no boots": "boots", "no goggle": "goggles", "no goggles": "goggles",
}
_POSITIVE_CLASS_TO_ITEM = {
    "helmet": "helmet", "hardhat": "helmet", "vest": "vest", "safety vest": "vest",
    "glove": "gloves", "gloves": "gloves", "boot": "boots", "boots": "boots",
    "safety boot": "boots", "safety boots": "boots", "goggle": "goggles", "goggles": "goggles",
}


def _is_confirmed_finding(finding: dict, item: str, threshold: float = 0.70) -> bool:
    label = re.sub(r"[^a-z0-9]+", " ", str(finding.get("class_name") or "").casefold()).strip()
    bbox = finding.get("bbox_xyxy")
    try:
        confidence = float(finding.get("confidence"))
    except (TypeError, ValueError):
        return False
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False
    try:
        coords = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return False
    return (
        _NEGATIVE_CLASS_TO_ITEM.get(label) == item
        and all(math.isfinite(value) for value in coords)
        and coords[2] > coords[0] and coords[3] > coords[1]
        and 0 <= confidence <= 1 and confidence >= threshold
    )


def _has_positive_evidence(item_result: dict, item: str, threshold: float = 0.70) -> bool:
    for evidence in item_result.get("positive_evidence") or []:
        if not isinstance(evidence, dict):
            continue
        label = re.sub(r"[^a-z0-9]+", " ", str(evidence.get("class_name") or "").casefold()).strip()
        if _POSITIVE_CLASS_TO_ITEM.get(label) != item:
            continue
        bbox = evidence.get("bbox_xyxy")
        try:
            confidence = float(evidence.get("confidence"))
            coords = [float(value) for value in bbox]
        except (TypeError, ValueError):
            continue
        if (len(coords) == 4 and all(math.isfinite(value) for value in coords)
                and coords[2] > coords[0] and coords[3] > coords[1]
                and threshold <= confidence <= 1):
            return True
    return False


def derive_assessment_outcome(assessment: dict | None, media_type: str, *, has_violation: bool = False) -> str:
    """Return one machine outcome, keeping unresolved evidence out of either final count."""
    if not isinstance(assessment, dict):
        return "needs_review"
    allowed_items = {"helmet", "vest", "gloves", "boots", "goggles"}
    configured_items = set(assessment.get("configured_required_items") or assessment.get("required_items") or allowed_items)
    try:
        evidence_threshold = float(assessment.get("ppe_confidence_threshold", 0.70))
    except (TypeError, ValueError):
        evidence_threshold = 0.70
    valid_assessment_findings = any(
        isinstance(finding, dict)
        and bool(str(finding.get("person_id") or "").strip())
        and (item := _normalize_violation_item(finding.get("item"))) in allowed_items & configured_items
        and _is_confirmed_finding(finding, item, evidence_threshold)
        for finding in assessment.get("violation_details") or []
    )
    if has_violation or valid_assessment_findings:
        return "confirmed_violation"
    if media_type != "image" or not assessment.get("rules_configured", False):
        return "needs_review"
    required = assessment.get("configured_required_items") or assessment.get("required_items") or []
    try:
        positive_threshold = float(assessment.get("ppe_confidence_threshold", 0.70))
    except (TypeError, ValueError):
        positive_threshold = 0.70
    people = assessment.get("person_assessments") or []
    if not required or not people:
        return "needs_review"
    for person in people:
        item_results = person.get("all_supported_items") or person.get("assessed_items") or []
        statuses = {str(item.get("item")): str(item.get("status")) for item in item_results if isinstance(item, dict)}
        if any(
            statuses.get(item) != "present"
            or not next((_has_positive_evidence(entry, item, positive_threshold) for entry in item_results if isinstance(entry, dict) and entry.get("item") == item), False)
            for item in required
        ):
            return "needs_review"
    return "no_violation"


def _sync_saved_analysis_violations(connection: sqlite3.Connection, analysis: dict) -> None:
    assessment = analysis.get("safety_assessment") or {}
    if analysis.get("status") != "completed" or not isinstance(assessment, dict):
        return
    grouped: dict[tuple[str, str], list[dict]] = {}
    allowed_items = {"helmet", "vest", "gloves", "boots", "goggles"}
    configured_items = set(assessment.get("configured_required_items") or assessment.get("required_items") or allowed_items)
    try:
        threshold = float(assessment.get("ppe_confidence_threshold", 0.70))
    except (TypeError, ValueError):
        threshold = 0.70
    confirmed = [
        finding for finding in (assessment.get("violation_details") or [])
        if isinstance(finding, dict)
        and (item := _normalize_violation_item(finding.get("item"))) in allowed_items & configured_items
        and _is_confirmed_finding(finding, item, threshold)
    ]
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
            item = _normalize_violation_item(item_result.get("item"))
            if item not in allowed_items & configured_items:
                continue
            confirmed.extend(
                {"person_id": person_id, "item": item_result.get("item"), **evidence}
                for evidence in evidence_items if isinstance(evidence, dict) and _is_confirmed_finding(evidence, item, threshold)
            )

    for violation in confirmed:
        person_id = str(violation.get("person_id") or "").strip()
        item = _normalize_violation_item(violation.get("item"))
        if not person_id or item not in allowed_items & configured_items:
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
        recorded_status = violation.get("resolution_status") or violation.get("status")
        resolution_status = recorded_status if recorded_status in {"pending", "reviewed", "resolved"} else "pending"
        resolved_at = violation.get("resolved_at") if resolution_status == "resolved" else None
        resolved_by = violation.get("resolved_by") if resolution_status == "resolved" else None
        remarks = violation.get("resolution_remarks") or violation.get("remarks")
        corrective_action = violation.get("corrective_action")
        severity = violation.get("severity") or PPE_SEVERITY_MAP.get(item, "Medium")
        zone = violation.get("zone") or analysis.get("zone")
        inserted = connection.execute(
            """
            INSERT OR IGNORE INTO violations (
                violation_id, analysis_id, person_id, item, status, created_at,
                resolved_at, resolved_by, remarks, evidence_json, location,
                department, zone, corrective_action, severity
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                None,
                None,
                zone,
                corrective_action,
                severity,
            ),
        )
        # Fill the additive fields for legacy rows without changing status/history.
        connection.execute(
            "UPDATE violations SET evidence_json = ? WHERE violation_id = ? "
            "AND (evidence_json IS NULL OR evidence_json = '')",
            (evidence_json, violation_id),
        )
        connection.execute(
            "UPDATE violations SET zone = coalesce(zone, ?), severity = coalesce(severity, ?) WHERE violation_id = ?",
            (zone, severity, violation_id),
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
                owner_uid TEXT,
                assessment_outcome TEXT,
                review_decision TEXT,
                zone TEXT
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
        if "assessment_outcome" not in columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN assessment_outcome TEXT")
        if "review_decision" not in columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN review_decision TEXT")
        if "zone" not in columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN zone TEXT")
        # Upgrade existing violations table if it does not yet permit 'reviewed'
        table_sql_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='violations'"
        ).fetchone()
        if table_sql_row and "reviewed" not in table_sql_row[0].casefold():
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute(
                """
                CREATE TABLE violations_upgrade (
                    violation_id TEXT PRIMARY KEY,
                    analysis_id TEXT NOT NULL,
                    person_id TEXT NOT NULL,
                    item TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'reviewed', 'resolved')),
                    created_at TEXT NOT NULL,
                    resolved_at TEXT,
                    resolved_by TEXT,
                    remarks TEXT,
                    evidence_json TEXT,
                    location TEXT,
                    department TEXT,
                    zone TEXT,
                    corrective_action TEXT,
                    severity TEXT,
                    UNIQUE (analysis_id, person_id, item),
                    FOREIGN KEY (analysis_id) REFERENCES analyses(analysis_id)
                )
                """
            )
            v_cols = [r["name"] for r in connection.execute("PRAGMA table_info(violations)").fetchall()]
            common_v = ", ".join(v_cols)
            connection.execute(f"INSERT INTO violations_upgrade ({common_v}) SELECT {common_v} FROM violations")
            connection.execute("DROP TABLE violations")
            connection.execute("ALTER TABLE violations_upgrade RENAME TO violations")
            connection.execute("CREATE INDEX IF NOT EXISTS violations_analysis_idx ON violations(analysis_id)")
            connection.execute("CREATE INDEX IF NOT EXISTS violations_status_idx ON violations(status)")
            connection.execute("PRAGMA foreign_keys = ON")

        history_sql_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='violation_resolution_history'"
        ).fetchone()
        if history_sql_row and "reviewed" not in history_sql_row[0].casefold():
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute(
                """
                CREATE TABLE violation_resolution_history_upgrade (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    violation_id TEXT NOT NULL,
                    previous_status TEXT,
                    new_status TEXT NOT NULL CHECK (new_status IN ('pending', 'reviewed', 'resolved')),
                    changed_at TEXT NOT NULL,
                    changed_by TEXT NOT NULL,
                    remarks TEXT,
                    FOREIGN KEY (violation_id) REFERENCES violations(violation_id)
                )
                """
            )
            h_cols = [r["name"] for r in connection.execute("PRAGMA table_info(violation_resolution_history)").fetchall()]
            common_h = ", ".join(h_cols)
            connection.execute(f"INSERT INTO violation_resolution_history_upgrade ({common_h}) SELECT {common_h} FROM violation_resolution_history")
            connection.execute("DROP TABLE violation_resolution_history")
            connection.execute("ALTER TABLE violation_resolution_history_upgrade RENAME TO violation_resolution_history")
            connection.execute("PRAGMA foreign_keys = ON")

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS violations (
                violation_id TEXT PRIMARY KEY,
                analysis_id TEXT NOT NULL,
                person_id TEXT NOT NULL,
                item TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('pending', 'reviewed', 'resolved')),
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                resolved_by TEXT,
                remarks TEXT,
                evidence_json TEXT,
                location TEXT,
                department TEXT,
                zone TEXT,
                corrective_action TEXT,
                severity TEXT,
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
        if "location" not in violation_columns:
            connection.execute("ALTER TABLE violations ADD COLUMN location TEXT")
        if "department" not in violation_columns:
            connection.execute("ALTER TABLE violations ADD COLUMN department TEXT")
        if "zone" not in violation_columns:
            connection.execute("ALTER TABLE violations ADD COLUMN zone TEXT")
        if "corrective_action" not in violation_columns:
            connection.execute("ALTER TABLE violations ADD COLUMN corrective_action TEXT")
        if "severity" not in violation_columns:
            connection.execute("ALTER TABLE violations ADD COLUMN severity TEXT")

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS violation_resolution_history (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                violation_id TEXT NOT NULL,
                previous_status TEXT,
                new_status TEXT NOT NULL CHECK (new_status IN ('pending', 'reviewed', 'resolved')),
                changed_at TEXT NOT NULL,
                changed_by TEXT NOT NULL,
                remarks TEXT,
                FOREIGN KEY (violation_id) REFERENCES violations(violation_id)
            )
            """
        )
        # Remove legacy hash-derived workplace labels once. Keep real supplied
        # values intact; missing metadata remains NULL and displays as Not provided.
        connection.execute("CREATE TABLE IF NOT EXISTS schema_migrations (migration_id TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        metadata_migration = "2026_11_remove_fabricated_workplace_metadata"
        migration_applied = connection.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?", (metadata_migration,)
        ).fetchone()
        if not migration_applied:
            for row in connection.execute("SELECT violation_id, analysis_id, item, location, department FROM violations").fetchall():
                legacy_location = _legacy_workplace_location(row["analysis_id"])
                legacy_department = _legacy_workplace_department(row["analysis_id"], row["item"])
                connection.execute(
                    "UPDATE violations SET location = ?, department = ? WHERE violation_id = ?",
                    (None if row["location"] == legacy_location else row["location"],
                     None if row["department"] == legacy_department else row["department"], row["violation_id"]),
                )
            connection.execute(
                "INSERT INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
                (metadata_migration, datetime.now(timezone.utc).isoformat()),
            )

        # Severity is an intrinsic category property; workplace metadata has no safe default.
        unassigned = connection.execute(
            "SELECT violation_id, item FROM violations WHERE severity IS NULL"
        ).fetchall()
        for u in unassigned:
            sev = PPE_SEVERITY_MAP.get(u["item"], "Medium")
            connection.execute(
                "UPDATE violations SET severity = coalesce(severity, ?) WHERE violation_id = ?",
                (sev, u["violation_id"]),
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
            "CREATE INDEX IF NOT EXISTS analyses_outcome_idx ON analyses(assessment_outcome, review_decision)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS assessment_review_history (
                review_id TEXT PRIMARY KEY,
                analysis_id TEXT NOT NULL,
                decision TEXT NOT NULL CHECK (decision IN ('needs_review', 'confirmed_violation', 'no_violation')),
                person_id TEXT,
                item TEXT,
                notes TEXT NOT NULL,
                changed_by TEXT NOT NULL,
                changed_at TEXT NOT NULL,
                FOREIGN KEY (analysis_id) REFERENCES analyses(analysis_id)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS assessment_review_analysis_idx ON assessment_review_history(analysis_id, changed_at)"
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
                created_at TEXT NOT NULL,
                zone TEXT
            )
            """
        )
        media_upload_columns = {row["name"] for row in connection.execute("PRAGMA table_info(media_uploads)").fetchall()}
        if "zone" not in media_upload_columns:
            connection.execute("ALTER TABLE media_uploads ADD COLUMN zone TEXT")
        connection.execute("CREATE INDEX IF NOT EXISTS analyses_owner_idx ON analyses(owner_uid)")
        connection.execute("CREATE INDEX IF NOT EXISTS documents_owner_idx ON documents(owner_uid)")
        connection.execute("CREATE INDEX IF NOT EXISTS documents_repository_idx ON documents(repository_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS documents_category_idx ON documents(category)")
        connection.execute("CREATE INDEX IF NOT EXISTS media_uploads_owner_idx ON media_uploads(owner_uid)")
        connection.execute("CREATE INDEX IF NOT EXISTS repositories_owner_idx ON repositories(owner_uid)")
        existing_assessments = connection.execute(
            "SELECT analysis_id, status, created_at, safety_assessment_json, zone FROM analyses "
            "WHERE status = 'completed' AND safety_assessment_json IS NOT NULL"
        ).fetchall()
        for row in existing_assessments:
            _sync_saved_analysis_violations(connection, {
                "analysis_id": row["analysis_id"],
                "status": row["status"],
                "created_at": row["created_at"],
                "zone": row["zone"],
                "safety_assessment": json.loads(row["safety_assessment_json"] or "{}"),
            })
        # Recalculate the derived machine outcome from trusted evidence and the
        # persisted violation table. Keep analysis/media/history rows unchanged.
        outcome_rows = connection.execute(
            "SELECT analysis_id, media_type, safety_assessment_json FROM analyses WHERE status = 'completed'"
        ).fetchall()
        for row in outcome_rows:
            assessment = json.loads(row["safety_assessment_json"] or "{}") if row["safety_assessment_json"] else None
            has_violation = connection.execute(
                "SELECT 1 FROM violations WHERE analysis_id = ? LIMIT 1", (row["analysis_id"],)
            ).fetchone() is not None
            outcome = derive_assessment_outcome(assessment, row["media_type"], has_violation=has_violation)
            connection.execute(
                "UPDATE analyses SET assessment_outcome = ? WHERE analysis_id = ?",
                (outcome, row["analysis_id"]),
            )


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


def register_media_upload(stored_filename: str, owner_uid: str, zone: str | None = None) -> None:
    with database_connection() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO media_uploads (stored_filename, owner_uid, created_at, zone) VALUES (?, ?, ?, ?)",
            (stored_filename, owner_uid, datetime.now(timezone.utc).isoformat(), zone),
        )


def create_analysis(record: dict) -> dict:
    created_at = datetime.now(timezone.utc).isoformat()
    assessment = record.get("safety_assessment")
    outcome = None
    if record.get("status") == "completed":
        outcome = derive_assessment_outcome(assessment, record.get("media_type", ""))
        if isinstance(assessment, dict):
            assessment = {**assessment, "outcome": outcome}
    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO analyses (
                analysis_id, original_filename, stored_filename, media_type,
                size_bytes, status, created_at, error, detections_json,
                annotated_filename, safety_assessment_json, owner_uid,
                assessment_outcome, review_decision, zone
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                json.dumps(assessment) if assessment is not None else None,
                record.get("owner_uid"),
                outcome,
                None,
                record.get("zone"),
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
    record["outcome"] = record.get("review_decision") or record.get("assessment_outcome")
    return record


def _attach_violation_resolution(records: list[dict]) -> list[dict]:
    analysis_ids = list(dict.fromkeys(record["analysis_id"] for record in records))
    if not analysis_ids:
        return records
    resolution_by_key = {}
    review_by_analysis: dict[str, list[dict]] = {}
    with database_connection() as connection:
        for start in range(0, len(analysis_ids), 500):
            batch = analysis_ids[start:start + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = connection.execute(
                f"SELECT violation_id, analysis_id, person_id, item, status, created_at, resolved_at, resolved_by, remarks, evidence_json, zone "
                f"FROM violations WHERE analysis_id IN ({placeholders})",
                batch,
            ).fetchall()
            for row in rows:
                resolution_by_key[(row["analysis_id"], row["person_id"], _normalize_violation_item(row["item"]))] = dict(row)
            reviews = connection.execute(
                f"SELECT review_id, analysis_id, decision, person_id, item, notes, changed_by, changed_at "
                f"FROM assessment_review_history WHERE analysis_id IN ({placeholders}) ORDER BY changed_at, review_id",
                batch,
            ).fetchall()
            for review in reviews:
                review_by_analysis.setdefault(review["analysis_id"], []).append(dict(review))
    for record in records:
        record["review_history"] = review_by_analysis.get(record["analysis_id"], [])
        if any(key[0] == record["analysis_id"] for key in resolution_by_key):
            record["outcome"] = "confirmed_violation"
        assessment = record.get("safety_assessment")
        if not isinstance(assessment, dict):
            continue
        # The persisted violations table is authoritative for confirmed labels.
        # Assessment payloads can contain stale or malformed model diagnostics.
        details = []
        for (analysis_id, person_id, item), resolution in resolution_by_key.items():
            if analysis_id != record["analysis_id"]:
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
                "zone": resolution.get("zone"),
            })
        assessment["violation_details"] = details
        if details:
            record["outcome"] = "confirmed_violation"
        elif record.get("review_decision") == "no_violation":
            record["outcome"] = "no_violation"
        elif record.get("review_decision") == "needs_review":
            record["outcome"] = "needs_review"
        else:
            record["outcome"] = derive_assessment_outcome(assessment, record.get("media_type", ""))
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
                   v.zone, v.corrective_action, v.severity,
                   a.original_filename, a.media_type, a.annotated_filename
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


def get_violation_detail(violation_id: str, owner_uid: str | None = None) -> dict | None:
    with database_connection() as connection:
        query = (
            """
            SELECT v.violation_id, v.analysis_id, v.person_id, v.item, v.status,
                   v.created_at, v.resolved_at, v.resolved_by, v.remarks, v.evidence_json,
                   v.zone, v.corrective_action, v.severity,
                   a.original_filename, a.media_type, a.annotated_filename
            FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id
            WHERE v.violation_id = ?
            """
        )
        parameters = [violation_id]
        if owner_uid is not None:
            query += " AND a.owner_uid = ?"
            parameters.append(owner_uid)
        row = connection.execute(query, parameters).fetchone()
        if not row:
            return None
        res = dict(row)
        try:
            res["evidence"] = json.loads(res.pop("evidence_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            res["evidence"] = []
        return res


def update_violation_status(
    violation_id: str,
    status: str,
    changed_by: str,
    remarks: str | None = None,
    corrective_action: str | None = None,
    owner_uid: str | None = None,
) -> dict | None:
    if status not in {"pending", "reviewed", "resolved"}:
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
        if (
            previous_status == status
            and corrective_action is None
            and (remarks is None or remarks == current["remarks"])
        ):
            return {"conflict": True, "status": previous_status}
        resolved_at = now if status == "resolved" else None
        resolved_by = changed_by if status == "resolved" else None
        new_action = corrective_action if corrective_action is not None else current["corrective_action"]
        new_remarks = remarks if remarks is not None else current["remarks"]

        connection.execute(
            "UPDATE violations SET status = ?, resolved_at = ?, resolved_by = ?, remarks = ?, corrective_action = ? WHERE violation_id = ?",
            (status, resolved_at, resolved_by, new_remarks, new_action, violation_id),
        )
        hist_note = remarks or corrective_action or f"Status set to {status}."
        connection.execute(
            """
            INSERT INTO violation_resolution_history (
                violation_id, previous_status, new_status, changed_at, changed_by, remarks
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (violation_id, previous_status, status, now, changed_by, hist_note),
        )
        updated = connection.execute(
            """
            SELECT v.violation_id, v.analysis_id, v.person_id, v.item, v.status,
                   v.created_at, v.resolved_at, v.resolved_by, v.remarks, v.evidence_json,
                   v.zone, v.corrective_action, v.severity,
                   a.original_filename, a.media_type, a.annotated_filename
            FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id
            WHERE v.violation_id = ?
            """,
            (violation_id,),
        ).fetchone()
    res = dict(updated)
    try:
        res["evidence"] = json.loads(res.pop("evidence_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        res["evidence"] = []
    return res


def query_violations(
    owner_uid: str | None = None,
    status: str | None = None,
    item: str | None = None,
    zone: str | None = None,
    severity: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    page: int = 1,
    limit: int = 20,
) -> dict:
    _validate_violation_date_range(start_date, end_date)
    conditions = []
    parameters = []
    if owner_uid is not None:
        conditions.append("a.owner_uid = ?")
        parameters.append(owner_uid)
    if status and status.lower() != "all":
        statuses = [s.strip().lower() for s in status.split(",") if s.strip()]
        if len(statuses) == 1:
            conditions.append("v.status = ?")
            parameters.append(statuses[0])
        elif statuses:
            placeholders = ",".join("?" for _ in statuses)
            conditions.append(f"v.status IN ({placeholders})")
            parameters.extend(statuses)
    if item and item.lower() != "all":
        norm_item = _normalize_violation_item(item)
        conditions.append("v.item = ?")
        parameters.append(norm_item)
    if zone and zone.lower() != "all":
        if zone.casefold() == "not provided":
            conditions.append("(v.zone IS NULL OR trim(v.zone) = '')")
        else:
            conditions.append("v.zone = ?")
            parameters.append(zone)
    if severity and severity.lower() != "all":
        conditions.append("v.severity = ?")
        parameters.append(severity.title())
    if start_date:
        conditions.append("substr(v.created_at, 1, 10) >= ?")
        parameters.append(start_date)
    if end_date:
        conditions.append("substr(v.created_at, 1, 10) <= ?")
        parameters.append(end_date)
    if search and search.strip():
        term = _like_search_term(search)
        search_clause = (
            "LOWER(v.violation_id) LIKE ? ESCAPE '\\' OR LOWER(v.person_id) LIKE ? ESCAPE '\\' "
            "OR LOWER(v.item) LIKE ? ESCAPE '\\' "
            "OR LOWER(CASE v.item WHEN 'vest' THEN 'missing safety vest' ELSE 'missing ' || v.item END) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(v.zone, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(v.corrective_action, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(v.remarks, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(a.original_filename, '')) LIKE ? ESCAPE '\\'"
        )
        if search.strip().casefold() == "not provided":
            search_clause += " OR v.zone IS NULL OR trim(v.zone) = ''"
        conditions.append(f"({search_clause})")
        parameters.extend([term] * 8)

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""

    sort_map = {
        "created_at": "v.created_at",
        "date": "v.created_at",
        "item": "v.item",
        "zone": "v.zone",
        "status": "v.status",
        "severity": "CASE v.severity WHEN 'Critical' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 WHEN 'Low' THEN 4 ELSE 5 END",
    }
    sort_column = sort_map.get(str(sort_by).lower(), "v.created_at")
    direction = "ASC" if str(sort_order).lower() == "asc" else "DESC"

    page = max(1, int(page or 1))
    limit = max(1, min(200, int(limit or 20)))
    offset = (page - 1) * limit

    with database_connection() as connection:
        count_query = (
            "SELECT COUNT(*) AS total FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id"
            + where_clause
        )
        total = connection.execute(count_query, parameters).fetchone()["total"]

        data_query = (
            f"""
            SELECT v.violation_id, v.analysis_id, v.person_id, v.item, v.status,
                   v.created_at, v.resolved_at, v.resolved_by, v.remarks, v.evidence_json,
                   v.zone, v.corrective_action, v.severity,
                   a.original_filename, a.media_type, a.annotated_filename
            FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id
            {where_clause}
            ORDER BY {sort_column} {direction}, v.violation_id
            LIMIT ? OFFSET ?
            """
        )
        rows = connection.execute(data_query, parameters + [limit, offset]).fetchall()

    items = [dict(row) for row in rows]
    for item_row in items:
        try:
            item_row["evidence"] = json.loads(item_row.pop("evidence_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            item_row["evidence"] = []

    pages = (total + limit - 1) // limit if total else 0
    return {
        "items": items,
        "total": total,
        "page": page,
        "limit": limit,
        "pages": pages,
        "has_more": (page * limit) < total,
    }


def violation_monitoring_metrics(
    owner_uid: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    zone: str | None = None,
    item: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    search: str | None = None,
) -> dict:
    _validate_violation_date_range(start_date, end_date)
    conditions = []
    parameters = []
    if owner_uid is not None:
        conditions.append("a.owner_uid = ?")
        parameters.append(owner_uid)
    if start_date:
        conditions.append("substr(v.created_at, 1, 10) >= ?")
        parameters.append(start_date)
    if end_date:
        conditions.append("substr(v.created_at, 1, 10) <= ?")
        parameters.append(end_date)
    if zone and zone.lower() != "all":
        if zone.casefold() == "not provided":
            conditions.append("(v.zone IS NULL OR trim(v.zone) = '')")
        else:
            conditions.append("v.zone = ?")
            parameters.append(zone)
    if item and item.lower() != "all":
        conditions.append("v.item = ?")
        parameters.append(_normalize_violation_item(item))
    if status and status.lower() not in ("all", ""):
        statuses = [value.strip().lower() for value in status.split(",") if value.strip()]
        if len(statuses) == 1:
            conditions.append("v.status = ?")
            parameters.append(statuses[0])
        elif statuses:
            conditions.append("v.status IN (" + ",".join("?" for _ in statuses) + ")")
            parameters.extend(statuses)
    if severity and severity.lower() != "all":
        conditions.append("v.severity = ?")
        parameters.append(severity.title())
    if search and search.strip():
        term = _like_search_term(search)
        search_clause = (
            "LOWER(v.violation_id) LIKE ? ESCAPE '\\' OR LOWER(v.person_id) LIKE ? ESCAPE '\\' "
            "OR LOWER(v.item) LIKE ? ESCAPE '\\' "
            "OR LOWER(CASE v.item WHEN 'vest' THEN 'missing safety vest' ELSE 'missing ' || v.item END) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(v.zone, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(v.corrective_action, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(v.remarks, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(a.original_filename, '')) LIKE ? ESCAPE '\\'"
        )
        if search.strip().casefold() == "not provided":
            search_clause += " OR v.zone IS NULL OR trim(v.zone) = ''"
        conditions.append(f"({search_clause})")
        parameters.extend([term] * 8)

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""

    category_display_map = {
        "helmet": "Missing Helmet",
        "vest": "Missing Safety Vest",
        "gloves": "Missing Gloves",
        "goggles": "Missing Goggles",
        "boots": "Missing Boots",
    }

    with database_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT v.violation_id, v.status, v.item, v.zone,
                   v.severity, v.corrective_action, v.created_at, v.resolved_at
            FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id
            {where_clause}
            ORDER BY v.created_at
            """,
            parameters,
        ).fetchall()

        avail_params = [owner_uid] if owner_uid is not None else []
        avail_where = " AND a.owner_uid = ?" if owner_uid is not None else ""
        avail_zones = [
            r["zone"] for r in connection.execute(
                f"SELECT DISTINCT v.zone FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id WHERE v.zone IS NOT NULL AND trim(v.zone) != ''{avail_where} ORDER BY v.zone",
                avail_params,
            ).fetchall()
        ]
        missing_zone = connection.execute(
            "SELECT 1 FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id "
            f"WHERE (v.zone IS NULL OR trim(v.zone) = ''){avail_where} LIMIT 1",
            avail_params,
        ).fetchone()
        if missing_zone:
            avail_zones.append("Not provided")
        avail_items = [
            r["item"] for r in connection.execute(
                f"SELECT DISTINCT v.item FROM violations v JOIN analyses a ON a.analysis_id = v.analysis_id WHERE v.item IS NOT NULL{avail_where} ORDER BY v.item",
                avail_params,
            ).fetchall()
        ]

    total = len(rows)
    status_counts = {"pending": 0, "reviewed": 0, "resolved": 0}
    # Keep the chart's category axis stable across filters and empty data. Counts
    # remain derived only from persisted violation rows; categories with no
    # matching records are shown as zero rather than being omitted.
    cat_counts: dict[str, int] = {
        "helmet": 0,
        "vest": 0,
        "gloves": 0,
        "boots": 0,
        "goggles": 0,
    }
    zone_counts: dict[str, int] = {}
    sev_counts: dict[str, int] = {}
    with_action_count = 0
    daily_stats: dict[str, dict[str, int]] = {}

    for row in rows:
        st = row["status"] if row["status"] in status_counts else "pending"
        status_counts[st] += 1

        it = row["item"]
        cat_counts[it] = cat_counts.get(it, 0) + 1

        workplace_zone = row["zone"] or "Not provided"
        zone_counts[workplace_zone] = zone_counts.get(workplace_zone, 0) + 1

        sev = row["severity"] or "Medium"
        sev_counts[sev] = sev_counts.get(sev, 0) + 1

        if row["corrective_action"] and str(row["corrective_action"]).strip():
            with_action_count += 1

        day = str(row["created_at"])[:10]
        if day:
            dstat = daily_stats.setdefault(day, {"detected": 0, "resolved": 0})
            dstat["detected"] += 1
            if row["status"] == "resolved":
                dstat["resolved"] += 1

    by_category = [
        {"item": it, "category": category_display_map.get(it, f"Missing {it.title()}"), "count": cnt}
        for it, cnt in sorted(cat_counts.items(), key=lambda x: x[1], reverse=True)
    ]
    by_zone = [
        {"zone": workplace_zone, "count": cnt}
        for workplace_zone, cnt in sorted(zone_counts.items(), key=lambda x: x[1], reverse=True)
    ]
    sev_order = {"Critical": 1, "High": 2, "Medium": 3, "Low": 4}
    by_severity = [
        {"severity": sev, "count": cnt}
        for sev, cnt in sorted(sev_counts.items(), key=lambda x: sev_order.get(x[0], 99))
    ]
    trend = [
        {"date": day, "detected": stats["detected"], "resolved": stats["resolved"]}
        for day, stats in sorted(daily_stats.items())
    ]

    res_rate = round(100.0 * status_counts["resolved"] / total, 1) if total else 0.0

    return {
        "total_violations": total,
        "pending_violations": status_counts["pending"],
        "reviewed_violations": status_counts["reviewed"],
        "resolved_violations": status_counts["resolved"],
        "resolution_rate": res_rate,
        "by_category": by_category,
        "by_zone": by_zone,
        "by_severity": by_severity,
        "trend": trend,
        "corrective_action_stats": {
            "recorded_count": with_action_count,
            "pending_count": total - with_action_count,
            "percentage": round(100.0 * with_action_count / total, 1) if total else 0.0,
        },
        "available_zones": avail_zones,
        "available_items": [
            {"item": it, "label": category_display_map.get(it, it.title())}
            for it in avail_items
        ],
    }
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


def record_assessment_review(
    analysis_id: str,
    decision: str,
    notes: str,
    changed_by: str,
    *,
    person_id: str | None = None,
    item: str | None = None,
    findings: list[dict] | None = None,
    verified_present: list[dict] | None = None,
    owner_uid: str | None = None,
) -> dict | None:
    """Persist an authorized human review and its audit event; optionally create a reviewer-confirmed violation."""
    if decision not in {"needs_review", "confirmed_violation", "no_violation"}:
        raise ValueError("Unsupported assessment review decision.")
    notes = str(notes or "").strip()
    if not notes:
        raise ValueError("Review notes are required.")
    now = datetime.now(timezone.utc).isoformat()
    review_id = uuid4().hex
    saved_findings: list[dict] = []
    with database_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        query = "SELECT * FROM analyses WHERE analysis_id = ?"
        params: list[object] = [analysis_id]
        if owner_uid is not None:
            query += " AND owner_uid = ?"
            params.append(owner_uid)
        analysis = connection.execute(query, params).fetchone()
        if analysis is None:
            return None
        if analysis["status"] != "completed":
            raise ValueError("Only completed analyses can be reviewed.")
        if analysis["assessment_outcome"] != "needs_review":
            raise ValueError("Only analyses in the Needs Review queue can receive a review decision.")
        assessment = json.loads(analysis["safety_assessment_json"] or "{}")

        if decision == "confirmed_violation":
            selections = findings or ([{"person_id": person_id, "item": item}] if person_id and item else [])
            if not selections:
                raise ValueError("Select at least one person and missing PPE category.")
            people = {str(person.get("person_id")): person for person in assessment.get("person_assessments") or []}
            configured_items = set(assessment.get("configured_required_items") or assessment.get("required_items") or {"helmet", "vest", "gloves", "boots", "goggles"})
            normalized = []
            for finding in selections:
                selected_person = str(finding.get("person_id") or "").strip()
                selected_item = _normalize_violation_item(finding.get("item"))
                if selected_person not in people:
                    raise ValueError("Every selected person must belong to this saved assessment.")
                if selected_item not in {"helmet", "vest", "gloves", "boots", "goggles"} or selected_item not in configured_items:
                    raise ValueError("Every selected PPE category must be required by this assessment's workplace policy.")
                pair = (selected_person, selected_item)
                if pair not in normalized:
                    normalized.append(pair)
            for selected_person, selected_item in normalized:
                finding_review_id = uuid4().hex
                evidence_json = json.dumps([{
                    "source": "authorized_human_review", "review_id": finding_review_id, "notes": notes,
                }], separators=(",", ":"))
                violation_id = _violation_identity(analysis_id, selected_person, selected_item)
                connection.execute(
                    """INSERT OR IGNORE INTO violations (
                        violation_id, analysis_id, person_id, item, status, created_at,
                        remarks, evidence_json, location, department, zone, severity
                    ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, NULL, NULL, ?, ?)""",
                    (violation_id, analysis_id, selected_person, selected_item, now, notes, evidence_json,
                     analysis["zone"], PPE_SEVERITY_MAP.get(selected_item, "Medium")),
                )
                saved_findings.append({"person_id": selected_person, "item": selected_item, "violation_id": violation_id})
                connection.execute(
                    "INSERT INTO assessment_review_history (review_id, analysis_id, decision, person_id, item, notes, changed_by, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (finding_review_id, analysis_id, decision, selected_person, selected_item, notes, changed_by, now),
                )
        elif decision == "no_violation":
            existing = connection.execute(
                "SELECT 1 FROM violations WHERE analysis_id = ? LIMIT 1", (analysis_id,)
            ).fetchone()
            if existing:
                raise ValueError("This analysis already has confirmed violation records and cannot be marked No Violation.")
            required = assessment.get("configured_required_items") or assessment.get("required_items") or []
            try:
                positive_threshold = float(assessment.get("ppe_confidence_threshold", 0.70))
            except (TypeError, ValueError):
                positive_threshold = 0.70
            people = assessment.get("person_assessments") or []
            if analysis["media_type"] != "image" or not required or not people:
                raise ValueError("No Violation requires a complete image assessment with positively verified required PPE for every person.")
            verified_pairs = {
                (str(entry.get("person_id") or ""), _normalize_violation_item(entry.get("item")))
                for entry in (verified_present or []) if isinstance(entry, dict)
            }
            required_pairs = set()
            for person in people:
                results = person.get("all_supported_items") or person.get("assessed_items") or []
                by_item = {entry.get("item"): entry for entry in results if isinstance(entry, dict)}
                for category in required:
                    pair = (str(person.get("person_id") or ""), category)
                    required_pairs.add(pair)
                    model_positive = by_item.get(category, {}).get("status") == "present" and _has_positive_evidence(by_item.get(category, {}), category, positive_threshold)
                    if not model_positive and pair not in verified_pairs:
                        raise ValueError("No Violation requires positive model evidence or an explicit reviewer verification for every required item and person.")
            if verified_pairs - required_pairs:
                raise ValueError("Reviewer verification includes a person or PPE category outside this assessment.")
            for selected_person, category in sorted(required_pairs):
                    connection.execute(
                        "INSERT INTO assessment_review_history (review_id, analysis_id, decision, person_id, item, notes, changed_by, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (uuid4().hex, analysis_id, decision, selected_person, category, notes, changed_by, now),
                    )
        if decision == "needs_review":
            connection.execute(
                "INSERT INTO assessment_review_history (review_id, analysis_id, decision, person_id, item, notes, changed_by, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (review_id, analysis_id, decision, person_id, item, notes, changed_by, now),
            )
        connection.execute(
            "UPDATE analyses SET review_decision = ? WHERE analysis_id = ?",
            (decision, analysis_id),
        )
    return {
        "review_id": review_id,
        "analysis_id": analysis_id,
        "decision": decision,
        "person_id": person_id,
        "item": item,
        "notes": notes,
        "changed_by": changed_by,
        "changed_at": now,
        "findings": saved_findings,
    }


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
    outcome: str | None = None,
    offset: int = 0,
) -> list[dict]:
    where_clause, parameters = _analysis_where_clause(
        status=status, media_type=media_type, violation=violation,
        date_from=date_from, date_to=date_to, owner_uid=owner_uid,
        resolution_status=resolution_status, violation_category=violation_category,
        outcome=outcome,
    )
    with database_connection() as connection:
        rows = connection.execute(
            f"SELECT * FROM analyses{where_clause} ORDER BY created_at DESC, analysis_id DESC LIMIT ? OFFSET ?",
            (*parameters, max(1, min(limit, 201)), max(0, offset)),
        ).fetchall()

    return _attach_violation_resolution([_serialize_record(row) for row in rows])


def _analysis_where_clause(
    *, status=None, media_type=None, violation=None, date_from=None, date_to=None,
    owner_uid=None, resolution_status=None, violation_category=None, outcome=None,
):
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
    if resolution_status in {"pending", "reviewed", "resolved"}:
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
    if outcome in {"confirmed_violation", "no_violation", "needs_review"}:
        if outcome == "confirmed_violation":
            conditions.append(
                "(assessment_outcome = 'confirmed_violation' OR review_decision = 'confirmed_violation' "
                "OR analysis_id IN (SELECT analysis_id FROM violations))"
            )
        else:
            conditions.append(
                "coalesce(review_decision, assessment_outcome) = ? "
                "AND analysis_id NOT IN (SELECT analysis_id FROM violations)"
            )
            parameters.append(outcome)

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    return where_clause, parameters


def count_analyses(
    status: str | None = None, media_type: str | None = None,
    violation: bool | None = None, date_from: str | None = None,
    date_to: str | None = None, owner_uid: str | None = None,
    resolution_status: str | None = None, violation_category: str | None = None,
    outcome: str | None = None,
) -> int:
    """Return the exact number of saved analyses matching list_analyses filters."""
    where_clause, parameters = _analysis_where_clause(
        status=status, media_type=media_type, violation=violation,
        date_from=date_from, date_to=date_to, owner_uid=owner_uid,
        resolution_status=resolution_status, violation_category=violation_category,
        outcome=outcome,
    )
    with database_connection() as connection:
        row = connection.execute(f"SELECT COUNT(*) AS total FROM analyses{where_clause}", parameters).fetchone()
    return int(row["total"] or 0)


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
            f"SELECT analysis_id, original_filename, status, media_type, created_at, detections_json, safety_assessment_json, assessment_outcome, review_decision FROM analyses{where_clause} ORDER BY created_at",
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
            "assessment_outcome": row["assessment_outcome"],
            "review_decision": row["review_decision"],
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
    outcome_counts = {"confirmed_violation": 0, "no_violation": 0, "needs_review": 0}

    for record in completed_records:
        current_outcome = record.get("review_decision") or record.get("assessment_outcome")
        if current_outcome not in outcome_counts:
            current_outcome = derive_assessment_outcome(record.get("safety_assessment"), record.get("media_type", ""))
        outcome_counts[current_outcome] += 1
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
    resolution_counts = {"pending": 0, "reviewed": 0, "resolved": 0}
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
                status_key = row["status"] if row["status"] in resolution_counts else "pending"
                resolution_counts[status_key] += row["total"]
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
        "confirmed_violation_analysis_count": outcome_counts["confirmed_violation"],
        "no_violation_analysis_count": outcome_counts["no_violation"],
        "needs_review_analysis_count": outcome_counts["needs_review"],
        "assessment_outcome_distribution": [
            {"outcome": outcome, "count": count}
            for outcome, count in outcome_counts.items()
        ],
        "resolved_violation_count": resolution_counts["resolved"],
        "pending_violation_count": resolution_counts["pending"],
        "reviewed_violation_count": resolution_counts["reviewed"],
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
