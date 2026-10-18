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
                annotated_filename TEXT,
                safety_assessment_json TEXT
            )
            """
        )
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(analyses)").fetchall()
        }
        if "safety_assessment_json" not in columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN safety_assessment_json TEXT")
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
                annotated_filename, safety_assessment_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            ),
        )

    return get_analysis(record["analysis_id"])


def _serialize_record(row: sqlite3.Row) -> dict:
    record = dict(row)
    record["detections"] = json.loads(record.pop("detections_json") or "[]")
    assessment_json = record.pop("safety_assessment_json", None)
    record["safety_assessment"] = json.loads(assessment_json) if assessment_json else None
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


def analytics_summary(
    start_date: str | None = None,
    end_date: str | None = None,
    media_type: str | None = None,
    status: str | None = None,
    detection_class: str | None = None,
    safety_rules_configured: bool = False,
    safety_rule_config: dict | None = None,
) -> dict:
    conditions = []
    parameters = []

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
        detections = [
            item
            for item in record["detections"]
            if not detection_class or item.get("class_name") == detection_class
        ]
        detection_count += len(detections)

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
        "failed_analyses": failed_count,
        "total_violations": None,
        "safety_rules_configured": safety_rules_configured,
        "assessed_analyses_count": assessed_analyses_count,
        "assessed_person_count": assessed_person_count,
        "scored_person_count": len(person_scores),
        "insufficient_person_count": insufficient_person_count,
        "mean_person_score": round(sum(person_scores) / len(person_scores), 1) if person_scores else None,
        "model_indicated_violation_count": model_indicated_violation_count,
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
