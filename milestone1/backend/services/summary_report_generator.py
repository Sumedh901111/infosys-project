from __future__ import annotations

import io
from collections import defaultdict
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


NAVY = colors.HexColor("#18395f")
PALE_BLUE = colors.HexColor("#edf4fa")
PALE_GRAY = colors.HexColor("#f4f7fa")
TEXT = colors.HexColor("#26364b")
MUTED = colors.HexColor("#65758b")
GRID = colors.HexColor("#dce4ed")


def _number(value) -> str:
    return f"{int(value or 0):,}"


def _date_range(summary: dict) -> str:
    data_range = summary.get("data_range") or {}
    first = data_range.get("first_date")
    last = data_range.get("last_date")
    if not first and not last:
        return "No dated analysis records"
    if first == last:
        return str(first)
    return f"{first or 'unknown'} to {last or 'unknown'}"


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "SummaryTitle", parent=base["Title"], fontName="Helvetica-Bold",
            fontSize=21, leading=26, textColor=NAVY, alignment=TA_CENTER,
            spaceAfter=5,
        ),
        "subtitle": ParagraphStyle(
            "SummarySubtitle", parent=base["Normal"], fontName="Helvetica",
            fontSize=9, leading=13, textColor=MUTED, alignment=TA_CENTER,
            spaceAfter=13,
        ),
        "section": ParagraphStyle(
            "SummarySection", parent=base["Heading2"], fontName="Helvetica-Bold",
            fontSize=11, leading=14, textColor=NAVY, spaceBefore=9,
            spaceAfter=4, keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "SummaryBody", parent=base["BodyText"], fontName="Helvetica",
            fontSize=8.5, leading=12, textColor=TEXT, spaceAfter=5,
        ),
        "muted": ParagraphStyle(
            "SummaryMuted", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.5, leading=9, textColor=MUTED,
        ),
        "cell": ParagraphStyle(
            "SummaryCell", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.5, leading=9, textColor=TEXT,
        ),
        "header": ParagraphStyle(
            "SummaryHeader", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=7.5, leading=9, textColor=colors.white,
        ),
        "metric_label": ParagraphStyle(
            "SummaryMetricLabel", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=7.5, leading=9, textColor=NAVY,
        ),
    }


def _table(rows, widths, *, header=True):
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
    ]
    if header:
        style.extend([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE_GRAY]),
        ])
    else:
        style.extend([
            ("BACKGROUND", (0, 0), (-1, -1), PALE_BLUE),
            ("BOX", (0, 0), (-1, -1), 0.6, GRID),
        ])
    return Table(rows, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT", style=TableStyle(style))


def _observation_text(summary: dict) -> list[str]:
    completed = int(summary.get("completed_analyses") or 0)
    detections = int(summary.get("ppe_detection_count") or 0)
    people = int(summary.get("total_people_detected") or 0)
    assessments = int(summary.get("assessed_analyses_count") or 0)
    violations = int(summary.get("confirmed_violation_count") or 0)
    observations = []

    if completed:
        observations.append(
            f"The saved history contains {completed:,} completed analysis records, "
            f"with {detections:,} persisted PPE detections and {people:,} saved person detections."
        )
    else:
        observations.append("No completed analysis records are present in this report period.")

    classes = summary.get("ppe_class_distribution") or []
    if classes:
        leading = max(classes, key=lambda item: int(item.get("count") or 0))
        observations.append(
            f"The most frequently recorded detection category is {escape(str(leading.get('label') or 'Unknown'))} "
            f"({int(leading.get('count') or 0):,} detections)."
        )
    else:
        observations.append("No PPE detection categories are recorded in the completed analysis history.")

    if not summary.get("safety_rules_configured"):
        observations.append("Safety rules were not configured for this summary; no violation conclusion is available.")
    elif assessments == 0:
        observations.append("No configured safety assessments are present; this report cannot characterize PPE violations.")
    elif violations:
        distribution = summary.get("violation_distribution") or []
        leading_violation = max(distribution, key=lambda item: int(item.get("count") or 0), default=None)
        if leading_violation:
            observations.append(
                f"Saved assessments contain {violations:,} explicit missing-PPE violation records. "
                f"The most frequent category is {escape(str(leading_violation.get('label') or 'Unknown'))} "
                f"({int(leading_violation.get('count') or 0):,})."
            )
        else:
            observations.append(f"Saved assessments contain {violations:,} explicit missing-PPE violation records.")
    else:
        observations.append(
            "No explicit missing-PPE violation records are present in the saved assessments. "
            "This does not establish that every required item was worn."
        )
    return observations


def generate_workplace_summary_pdf(summary: dict) -> bytes:
    """Create an aggregate report from the caller-scoped persisted analytics summary."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        title="VigilantAI Workplace Safety Summary",
        author="VigilantAI Workplace Safety",
        leftMargin=0.62 * inch,
        rightMargin=0.62 * inch,
        topMargin=0.62 * inch,
        bottomMargin=0.62 * inch,
    )
    styles = _styles()
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    story = [
        Paragraph("Workplace Safety Summary", styles["title"]),
        Paragraph(
            f"Persisted analysis history: {_date_range(summary)}<br/>Generated {generated}",
            styles["subtitle"],
        ),
        Paragraph("Historical analysis statistics", styles["section"]),
    ]

    metric_rows = [
        [Paragraph("Completed analyses", styles["metric_label"]), Paragraph("Failed analyses", styles["metric_label"]), Paragraph("Person detections", styles["metric_label"])],
        [Paragraph(_number(summary.get("completed_analyses")), styles["cell"]), Paragraph(_number(summary.get("failed_analyses")), styles["cell"]), Paragraph(_number(summary.get("total_people_detected")), styles["cell"])],
        [Paragraph("PPE detections", styles["metric_label"]), Paragraph("Safety assessments", styles["metric_label"]), Paragraph("Confirmed PPE violations", styles["metric_label"])],
        [Paragraph(_number(summary.get("ppe_detection_count")), styles["cell"]), Paragraph(_number(summary.get("assessed_analyses_count")), styles["cell"]), Paragraph(_number(summary.get("confirmed_violation_count")), styles["cell"])],
    ]
    story.extend([_table(metric_rows, [2.34 * inch] * 3, header=False), Spacer(1, 7)])

    story.append(Paragraph("PPE detection distribution", styles["section"]))
    ppe_rows = [[Paragraph("Detection category", styles["header"]), Paragraph("Saved detections", styles["header"])]]
    ppe_rows.extend([
        [Paragraph(escape(str(item.get("label") or "Unknown")), styles["cell"]), Paragraph(_number(item.get("count")), styles["cell"])]
        for item in (summary.get("ppe_class_distribution") or [])
    ])
    if len(ppe_rows) == 1:
        ppe_rows.append([Paragraph("No saved detection categories", styles["muted"]), Paragraph("0", styles["cell"])])
    story.append(_table(ppe_rows, [4.6 * inch, 2.42 * inch]))

    story.append(Paragraph("Confirmed violation statistics", styles["section"]))
    violation_rows = [[Paragraph("PPE category", styles["header"]), Paragraph("Explicit violation records", styles["header"])]]
    violation_rows.extend([
        [Paragraph(escape(str(item.get("label") or "Unknown")), styles["cell"]), Paragraph(_number(item.get("count")), styles["cell"])]
        for item in (summary.get("violation_distribution") or [])
    ])
    if len(violation_rows) == 1:
        note = "Safety rules not configured" if not summary.get("safety_rules_configured") else "No explicit violations recorded"
        violation_rows.append([Paragraph(note, styles["muted"]), Paragraph("0", styles["cell"])])
    story.append(_table(violation_rows, [4.6 * inch, 2.42 * inch]))

    story.append(Paragraph("Assessment outcomes", styles["section"]))
    outcome_labels = {
        "confirmed_violation": "Confirmed Violation",
        "no_violation": "No Violation",
        "needs_review": "Needs Review (excluded from both final outcomes)",
    }
    outcome_counts = {item.get("outcome"): item.get("count", 0) for item in (summary.get("assessment_outcome_distribution") or [])}
    outcome_rows = [[Paragraph("Outcome", styles["header"]), Paragraph("Completed assessments", styles["header"])]]
    outcome_rows.extend([
        [Paragraph(outcome_labels[outcome], styles["cell"]), Paragraph(_number(outcome_counts.get(outcome)), styles["cell"])]
        for outcome in ("confirmed_violation", "no_violation", "needs_review")
    ])
    story.append(_table(outcome_rows, [4.6 * inch, 2.42 * inch]))

    story.append(Paragraph("Analysis history", styles["section"]))
    monthly_counts: dict[str, int] = defaultdict(int)
    for item in summary.get("activity") or []:
        date_value = str(item.get("date") or "")
        if len(date_value) >= 7:
            monthly_counts[date_value[:7]] += int(item.get("count") or 0)
    history_rows = [[Paragraph("Month", styles["header"]), Paragraph("Completed analyses", styles["header"])]]
    history_rows.extend([
        [Paragraph(escape(month), styles["cell"]), Paragraph(_number(count), styles["cell"])]
        for month, count in sorted(monthly_counts.items())
    ])
    if len(history_rows) == 1:
        history_rows.append([Paragraph("No completed analyses in history", styles["muted"]), Paragraph("0", styles["cell"])])
    story.append(_table(history_rows, [4.6 * inch, 2.42 * inch]))

    story.append(Paragraph("Safety observations", styles["section"]))
    for observation in _observation_text(summary):
        story.append(Paragraph(f"- {observation}", styles["body"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "This report summarizes saved model detections and configured safety assessments. "
        "It does not infer compliance from missing or unassessed evidence.",
        styles["muted"],
    ))

    def draw_footer(canvas, _document):
        canvas.saveState()
        page_width, _page_height = letter
        canvas.setStrokeColor(GRID)
        canvas.line(doc.leftMargin, 0.48 * inch, page_width - doc.rightMargin, 0.48 * inch)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(doc.leftMargin, 0.31 * inch, "VigilantAI | Workplace Safety")
        canvas.drawRightString(page_width - doc.rightMargin, 0.31 * inch, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    doc.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return buffer.getvalue()
