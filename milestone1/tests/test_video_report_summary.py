import fitz

from backend.services.report_generator import generate_analysis_pdf


def test_video_report_groups_repeated_detections_and_reports_unavailable_tracking():
    detections = [
        {
            "class_name": "person" if index % 4 == 0 else "helmet",
            "confidence": 0.82,
            "bbox_xyxy": [1, 2, 30, 40],
            "frame_index": index // 4,
        }
        for index in range(820)
    ]
    record = {
        "analysis_id": "video-summary-test",
        "original_filename": "worksite.mp4",
        "stored_filename": "stored.mp4",
        "media_type": "video",
        "status": "completed",
        "created_at": "2026-11-18T12:00:00+00:00",
        "detections": detections,
        "safety_assessment": {
            "status": "not_available",
            "rules_configured": False,
            "person_assessments": [],
            "video_summary": {
                "frames_processed": 24,
                "unique_worker_count": None,
            },
        },
    }

    pdf = generate_analysis_pdf(record)
    with fitz.open(stream=pdf, filetype="pdf") as document:
        text = "\n".join(page.get_text() for page in document)
        page_count = len(document)

    assert page_count <= 4
    assert "820 object detections" in text
    assert "205 person detections" in text
    assert "Frames processed: 24" in text
    assert "Unique tracked workers: unavailable" in text
    assert "Detection count" in text
