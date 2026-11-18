import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from backend.config import DATABASE_PATH, DOCUMENT_UPLOAD_DIR, MEDIA_UPLOAD_DIR, RESULTS_DIR


@contextmanager
def database_connection() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row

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
                datetime.now(timezone.utc).isoformat(),
                record.get("error"),
                json.dumps(record["detections"]) if record.get("detections") is not None else None,
                record.get("annotated_filename"),
                json.dumps(record["safety_assessment"]) if record.get("safety_assessment") is not None else None,
                record.get("owner_uid"),
            ),
        )

    return get_analysis(record["analysis_id"])


def _serialize_record(row: sqlite3.Row) -> dict:
    record = dict(row)
    record["detections"] = json.loads(record.pop("detections_json") or "[]")
    assessment_json = record.pop("safety_assessment_json", None)
    record["safety_assessment"] = json.loads(assessment_json) if assessment_json else None
    return record


def get_analysis(analysis_id: str, owner_uid: str | None = None) -> dict | None:
    owner_clause = " AND owner_uid = ?" if owner_uid is not None else ""
    parameters = (analysis_id, owner_uid) if owner_uid is not None else (analysis_id,)
    with database_connection() as connection:
        row = connection.execute(
            f"SELECT * FROM analyses WHERE analysis_id = ?{owner_clause}", parameters
        ).fetchone()

    return _serialize_record(row) if row else None


def list_analyses(
    limit: int = 50,
    status: str | None = None,
    media_type: str | None = None,
    violation: bool | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    owner_uid: str | None = None,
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

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with database_connection() as connection:
        rows = connection.execute(
            f"SELECT * FROM analyses{where_clause} ORDER BY created_at DESC LIMIT ?",
            (*parameters, max(1, min(limit, 200))),
        ).fetchall()

    analyses = [_serialize_record(row) for row in rows]
    if violation is not None:
        analyses = [
            analysis
            for analysis in analyses
            if analysis["detections"]
            and all(item.get("violation") is not None for item in analysis["detections"])
            and any(item.get("violation") is True for item in analysis["detections"])
            == violation
        ]
    return analyses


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

    class_counts: dict[str, int] = {}
    label_display_map: dict[str, str] = {}
    activity_counts: dict[str, int] = {}
    image_count = 0
    video_count = 0
    detection_count = 0
    people_detected_count = 0
    confidence_scores = []
    person_scores = []
    risk_counts: dict[str, int] = {}
    violation_counts: dict[str, int] = {}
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
            if not detection_class or item.get("class_name") == detection_class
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
            # Normalize label case for aggregation
            label_key = label.lower()
            class_counts[label_key] = class_counts.get(label_key, 0) + 1
            # Store a display-friendly label (title case) if not already stored
            if label_key not in label_display_map:
                label_display_map[label_key] = label.title()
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
                score_activity.setdefault(day, []).append(numeric_score)
                risk_level = str(person.get("risk_level", "unknown"))
                risk_counts[risk_level] = risk_counts.get(risk_level, 0) + 1
            else:
                insufficient_person_count += 1

        for violation in assessment.get("violation_details", []):
            category = str(violation.get("item", "unknown"))
            violation_counts[category] = violation_counts.get(category, 0) + 1
            model_indicated_violation_count += 1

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
        "ppe_detection_count": sum(
            count for label, count in class_counts.items() if label not in {"person", "none"}
        ),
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
            {"label": label_display_map.get(label, label.title()), "count": count}
            for label, count in sorted(class_counts.items())
            if label not in {"person", "none"}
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
            {"label": label, "count": count}
            for label, count in sorted(violation_counts.items())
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
