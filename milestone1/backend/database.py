import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
RESULTS_DIR = BASE_DIR / "results"
DATABASE_PATH = RESULTS_DIR / "vigilantai.sqlite3"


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
                annotated_filename TEXT
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS analyses_created_at_idx "
            "ON analyses(created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS analyses_status_idx ON analyses(status)"
        )


def create_analysis(record: dict) -> dict:
    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO analyses (
                analysis_id, original_filename, stored_filename, media_type,
                size_bytes, status, created_at, error, detections_json,
                annotated_filename
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            ),
        )

    return get_analysis(record["analysis_id"])


def _serialize_record(row: sqlite3.Row) -> dict:
    record = dict(row)
    record["detections"] = json.loads(record.pop("detections_json") or "[]")
    return record


def get_analysis(analysis_id: str) -> dict | None:
    with database_connection() as connection:
        row = connection.execute(
            "SELECT * FROM analyses WHERE analysis_id = ?", (analysis_id,)
        ).fetchone()

    return _serialize_record(row) if row else None


def list_analyses(
    limit: int = 50,
    status: str | None = None,
    media_type: str | None = None,
    violation: bool | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict]:
    conditions = []
    parameters = []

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


def analytics_summary() -> dict:
    with database_connection() as connection:
        completed_rows = connection.execute(
            "SELECT media_type, created_at, detections_json FROM analyses "
            "WHERE status = 'completed' ORDER BY created_at"
        ).fetchall()

    class_counts: dict[str, int] = {}
    violation_counts: dict[str, int] = {}
    activity_counts: dict[str, int] = {}
    image_count = 0
    video_count = 0
    detection_count = 0
    violation_count = 0

    for row in completed_rows:
        if row["media_type"] == "image":
            image_count += 1
        elif row["media_type"] == "video":
            video_count += 1

        day = row["created_at"][:10]
        activity_counts[day] = activity_counts.get(day, 0) + 1
        detections = json.loads(row["detections_json"] or "[]")
        detection_count += len(detections)

        for detection in detections:
            label = str(detection.get("class_name", "Unknown"))
            class_counts[label] = class_counts.get(label, 0) + 1
            if detection.get("violation"):
                violation_count += 1
                violation_counts[label] = violation_counts.get(label, 0) + 1

    return {
        "completed_analyses": len(completed_rows),
        "images_analyzed": image_count,
        "videos_analyzed": video_count,
        "total_detections": detection_count,
        "total_violations": violation_count,
        "class_distribution": [
            {"label": label, "count": count}
            for label, count in sorted(class_counts.items())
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
