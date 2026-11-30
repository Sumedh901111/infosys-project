from datetime import datetime, timezone
import io
import logging
from pathlib import Path
import resource
import sys
from xml.sax.saxutils import escape

from PIL import Image as PILImage

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from backend.config import ANNOTATED_DIR, MEDIA_UPLOAD_DIR

logger = logging.getLogger(__name__)

PAGE_WIDTH, PAGE_HEIGHT = letter
MARGIN = 40
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN  # 612 - 80 = 532 pt
_pyplot = None


def _log_report_memory(stage: str) -> None:
    try:
        with open("/proc/self/status", encoding="ascii") as status_file:
            for line in status_file:
                if line.startswith("VmRSS:"):
                    logger.info("Report process memory stage=%s metric=rss_mb value=%.1f", stage, int(line.split()[1]) / 1024)
                    return
    except (OSError, ValueError, IndexError):
        pass
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        value = peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024
        logger.info("Report process memory stage=%s metric=peak_rss_mb value=%.1f", stage, value)
    except (AttributeError, OSError, ValueError):
        logger.info("Report process memory stage=%s metric=unavailable", stage)


def _get_pyplot():
    """Load Matplotlib only when a PDF chart is actually requested."""
    global _pyplot
    if _pyplot is None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as pyplot

        _pyplot = pyplot
    return _pyplot


class NumberedCanvas(canvas.Canvas):
    """Canvas that enables two-pass total page count and professional headers/footers."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def _draw_page_decorations(self, page_count: int):
        self.saveState()
        self.setFont("Helvetica-Bold", 7)
        self.setFillColor(colors.HexColor("#64748b"))

        # Header for pages > 1
        if self._pageNumber > 1:
            self.drawString(MARGIN, PAGE_HEIGHT - 28, "VigilantAI Workplace Safety")
            self.setFont("Helvetica", 7)
            self.drawRightString(PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 28, "PPE Detection & Compliance Report")
            self.setStrokeColor(colors.HexColor("#cbd5e1"))
            self.setLineWidth(0.5)
            self.line(MARGIN, PAGE_HEIGHT - 32, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 32)

        # Footer on all pages
        self.setFont("Helvetica", 7.5)
        self.setFillColor(colors.HexColor("#64748b"))
        self.drawString(MARGIN, 24, "VigilantAI Automated Workplace PPE Detection System — Confidential")
        page_text = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(PAGE_WIDTH - MARGIN, 24, page_text)
        self.setStrokeColor(colors.HexColor("#cbd5e1"))
        self.setLineWidth(0.5)
        self.line(MARGIN, 34, PAGE_WIDTH - MARGIN, 34)

        self.restoreState()


def _format_size(size_bytes: int | float | None) -> str:
    if size_bytes is None or not isinstance(size_bytes, (int, float)):
        return "Unknown"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _format_datetime(iso_str: str | None) -> str:
    if not iso_str:
        return "Unknown"
    try:
        clean_str = iso_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_str)
        return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        return str(iso_str)


def _generate_class_chart(detections: list[dict]) -> io.BytesIO | None:
    counts: dict[str, int] = {}
    for d in detections:
        name = str(d.get("class_name", "unlabeled")).strip()
        if name:
            counts[name] = counts.get(name, 0) + 1

    if not counts:
        return None

    sorted_counts = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    labels = [k for k, _ in sorted_counts]
    values = [v for _, v in sorted_counts]

    plt = _get_pyplot()
    fig, ax = plt.subplots(figsize=(4.2, 2.3), dpi=180)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#f8fafc")

    bar_colors = ["#0ea5e9", "#14b8a6", "#38bdf8", "#0284c7", "#6366f1", "#8b5cf6"]
    colors_cycle = [bar_colors[i % len(bar_colors)] for i in range(len(labels))]

    bars = ax.bar(labels, values, color=colors_cycle, edgecolor="#cbd5e1", width=0.55, linewidth=0.7)
    for bar in bars:
        height = bar.get_height()
        ax.annotate(
            f"{int(height)}",
            xy=(bar.get_x() + bar.get_width() / 2, height),
            xytext=(0, 2),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8,
            fontweight="bold",
            color="#0f172a",
        )

    ax.set_title("Detections by Class", fontsize=9, fontweight="bold", color="#0f172a", pad=6)
    ax.set_ylabel("Count", fontsize=8, color="#475569")
    ax.tick_params(axis="x", labelsize=7.5, colors="#334155")
    ax.tick_params(axis="y", labelsize=7.5, colors="#334155")
    ax.yaxis.get_major_locator().set_params(integer=True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#cbd5e1")
    ax.spines["bottom"].set_color("#cbd5e1")
    ax.grid(axis="y", linestyle="--", alpha=0.5, color="#cbd5e1")

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)
    buf.seek(0)
    return buf


def _generate_confidence_chart(detections: list[dict]) -> io.BytesIO | None:
    confidences = []
    for d in detections:
        c = d.get("confidence")
        if isinstance(c, (int, float)) and 0 <= c <= 1:
            confidences.append(float(c))

    if not confidences:
        return None

    plt = _get_pyplot()
    bins = [0.2, 0.4, 0.6, 0.8, 1.0]
    bin_labels = ["20-40%", "40-60%", "60-80%", "80-100%"]
    counts = [0] * 4
    for c in confidences:
        if c < 0.4:
            counts[0] += 1
        elif c < 0.6:
            counts[1] += 1
        elif c < 0.8:
            counts[2] += 1
        else:
            counts[3] += 1

    fig, ax = plt.subplots(figsize=(4.2, 2.3), dpi=180)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#f8fafc")

    colors_list = ["#f59e0b", "#10b981", "#0ea5e9", "#0284c7"]
    bars = ax.bar(bin_labels, counts, color=colors_list, edgecolor="#cbd5e1", width=0.55, linewidth=0.7)
    for bar in bars:
        height = bar.get_height()
        if height > 0:
            ax.annotate(
                f"{int(height)}",
                xy=(bar.get_x() + bar.get_width() / 2, height),
                xytext=(0, 2),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=8,
                fontweight="bold",
                color="#0f172a",
            )

    ax.set_title("Model Confidence Distribution", fontsize=9, fontweight="bold", color="#0f172a", pad=6)
    ax.set_ylabel("Detections", fontsize=8, color="#475569")
    ax.tick_params(axis="x", labelsize=7.5, colors="#334155")
    ax.tick_params(axis="y", labelsize=7.5, colors="#334155")
    ax.yaxis.get_major_locator().set_params(integer=True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#cbd5e1")
    ax.spines["bottom"].set_color("#cbd5e1")
    ax.grid(axis="y", linestyle="--", alpha=0.5, color="#cbd5e1")

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)
    buf.seek(0)
    return buf


def _generate_person_score_chart(person_assessments: list[dict]) -> io.BytesIO | None:
    scored_people = [
        p for p in person_assessments
        if isinstance(p.get("safety_score"), (int, float)) and 0 <= p["safety_score"] <= 100
    ]
    if not scored_people:
        return None

    plt = _get_pyplot()
    labels = [p.get("person_id", f"Person-{i+1}") for i, p in enumerate(scored_people)]
    scores = [float(p["safety_score"]) for p in scored_people]

    fig, ax = plt.subplots(figsize=(4.2, 2.3), dpi=180)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#f8fafc")

    bar_colors = [
        "#10b981" if s >= 90 else "#f59e0b" if s >= 70 else "#ef4444"
        for s in scores
    ]
    bars = ax.bar(labels, scores, color=bar_colors, edgecolor="#cbd5e1", width=0.55, linewidth=0.7)
    for bar in bars:
        height = bar.get_height()
        ax.annotate(
            f"{height:.1f}",
            xy=(bar.get_x() + bar.get_width() / 2, height),
            xytext=(0, 2),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8,
            fontweight="bold",
            color="#0f172a",
        )

    ax.set_title("Person Safety Scores (out of 100)", fontsize=9, fontweight="bold", color="#0f172a", pad=6)
    ax.set_ylabel("Score", fontsize=8, color="#475569")
    ax.set_ylim(0, 105)
    ax.tick_params(axis="x", labelsize=7.5, colors="#334155")
    ax.tick_params(axis="y", labelsize=7.5, colors="#334155")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#cbd5e1")
    ax.spines["bottom"].set_color("#cbd5e1")
    ax.grid(axis="y", linestyle="--", alpha=0.5, color="#cbd5e1")

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)
    buf.seek(0)
    return buf


def generate_analysis_pdf(record: dict, detector_info: dict | None = None) -> bytes:
    """
    Generate a complete, professional, multi-page PDF report for a saved analysis record.
    Uses real database records and files. Does not invent scores or detections.
    """
    analysis_id = str(record.get("analysis_id", "Unknown"))
    _log_report_memory("before_pdf_generation")
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        title=f"VigilantAI_Report_{analysis_id}",
        author="VigilantAI Workplace Safety",
        subject="PPE Detection & Safety Analysis Report",
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
    )

    sample_styles = getSampleStyleSheet()

    # Base typography styles
    title_style = ParagraphStyle(
        "CoverTitle",
        parent=sample_styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "CoverSubtitle",
        parent=sample_styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#64748b"),
        spaceAfter=12,
    )
    section_heading_style = ParagraphStyle(
        "SectionHeading",
        parent=sample_styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=14,
        spaceAfter=8,
        keepWithNext=True,
    )
    section_subheading_style = ParagraphStyle(
        "SectionSubHeading",
        parent=sample_styles["Heading3"],
        fontName="Helvetica-Bold",
        fontSize=9.5,
        leading=13,
        textColor=colors.HexColor("#334155"),
        spaceBefore=8,
        spaceAfter=4,
        keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "BodyDark",
        parent=sample_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#334155"),
    )
    body_muted = ParagraphStyle(
        "BodyMuted",
        parent=sample_styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#64748b"),
    )
    table_cell_style = ParagraphStyle(
        "TableCell",
        parent=sample_styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=10.5,
        textColor=colors.HexColor("#1e293b"),
    )
    table_cell_bold = ParagraphStyle(
        "TableCellBold",
        parent=table_cell_style,
        fontName="Helvetica-Bold",
    )
    table_header_style = ParagraphStyle(
        "TableHeader",
        parent=sample_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10.5,
        textColor=colors.white,
    )
    notice_text = ParagraphStyle(
        "NoticeText",
        parent=sample_styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#991b1b"),
    )
    disclaimer_style = ParagraphStyle(
        "Disclaimer",
        parent=sample_styles["Normal"],
        fontName="Helvetica",
        fontSize=7.5,
        leading=10.5,
        textColor=colors.HexColor("#64748b"),
    )

    story = []

    analysis_id = str(record.get("analysis_id", "Unknown"))
    status = str(record.get("status", "unknown")).lower()
    media_type = str(record.get("media_type", "unknown"))
    original_filename = str(record.get("original_filename", "Unknown"))
    stored_filename = str(record.get("stored_filename", "Unknown"))
    created_at = record.get("created_at")
    detections = record.get("detections") or []
    error_msg = record.get("error")
    safety_assessment = record.get("safety_assessment")
    annotated_filename = record.get("annotated_filename")

    now_utc_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # ==========================================
    # 1. REPORT COVER & SUMMARY HEADER
    # ==========================================
    # Brand Bar
    brand_table_data = [
        [
            Paragraph("<b>VIGILANTAI</b> <font color='#64748b'>| WORKPLACE SAFETY SYSTEM</font>", ParagraphStyle(
                "Brand", fontName="Helvetica-Bold", fontSize=8.5, leading=10, textColor=colors.HexColor("#0891b2")
            )),
            Paragraph(f"Generated: <b>{now_utc_str}</b>", ParagraphStyle(
                "GenTime", fontName="Helvetica", fontSize=7.5, leading=10, textColor=colors.HexColor("#64748b"), alignment=2
            )),
        ]
    ]
    brand_table = Table(brand_table_data, colWidths=[CONTENT_WIDTH * 0.6, CONTENT_WIDTH * 0.4])
    brand_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(brand_table)
    story.append(Spacer(1, 4))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#0891b2"), spaceBefore=0, spaceAfter=8))

    story.append(Paragraph("PPE Detection & Safety Analysis Report", title_style))
    story.append(Paragraph("Official automated inspection report generated from recorded model inference and configured safety rules.", subtitle_style))

    # Status summary banner box
    is_completed = status == "completed"
    status_bg = colors.HexColor("#dcfce7") if is_completed else colors.HexColor("#fee2e2")
    status_border = colors.HexColor("#86efac") if is_completed else colors.HexColor("#fca5a5")
    status_text_color = "#166534" if is_completed else "#991b1b"
    status_display = "COMPLETED" if is_completed else status.upper()

    summary_banner_data = [
        [
            Paragraph(f"<b>Status:</b> <font color='{status_text_color}'><b>{status_display}</b></font>", body_style),
            Paragraph(f"<b>Analysis ID:</b> <font face='Courier' size='7.5'>{analysis_id}</font>", body_style),
            Paragraph(f"<b>Media:</b> {media_type.capitalize()}", body_style),
            Paragraph(f"<b>Total Detections:</b> <b>{len(detections)}</b>", body_style),
        ]
    ]
    summary_banner = Table(summary_banner_data, colWidths=[CONTENT_WIDTH * 0.22, CONTENT_WIDTH * 0.42, CONTENT_WIDTH * 0.16, CONTENT_WIDTH * 0.20])
    summary_banner.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), status_bg),
        ("BOX", (0, 0), (-1, -1), 1, status_border),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(summary_banner)
    assessment_outcome = record.get("outcome") or (safety_assessment or {}).get("outcome") or "needs_review"
    outcome_labels = {
        "confirmed_violation": "CONFIRMED VIOLATION",
        "no_violation": "NO VIOLATION · ALL REQUIRED PPE VERIFIED PRESENT",
        "needs_review": "NEEDS REVIEW · EVIDENCE INCOMPLETE OR AMBIGUOUS",
    }
    outcome_colors = {
        "confirmed_violation": "#a33040",
        "no_violation": "#167457",
        "needs_review": "#8a620d",
    }
    outcome_label = outcome_labels.get(assessment_outcome, outcome_labels["needs_review"])
    story.append(Paragraph(
        f"<b>Assessment outcome:</b> <font color='{outcome_colors.get(assessment_outcome, outcome_colors['needs_review'])}'><b>{outcome_label}</b></font>",
        body_style,
    ))
    review_history = record.get("review_history") or []
    final_timestamp = (
        review_history[-1].get("changed_at")
        if review_history and record.get("review_decision")
        else created_at
    )
    confirmed_items = []
    for violation in (safety_assessment or {}).get("violation_details") or []:
        item = str(violation.get("item") or "").strip().lower()
        if item and item not in confirmed_items:
            confirmed_items.append(item)
    category_labels = {
        "helmet": "Missing Helmet", "vest": "Missing Safety Vest", "gloves": "Missing Gloves",
        "boots": "Missing Boots", "goggles": "Missing Goggles",
    }
    missing_ppe_text = ", ".join(category_labels[item] for item in confirmed_items if item in category_labels)
    if assessment_outcome == "confirmed_violation" and not missing_ppe_text:
        missing_ppe_text = "Confirmed violation category recorded in the saved assessment."
    elif assessment_outcome == "no_violation":
        missing_ppe_text = "None · all required PPE verified present."
    elif assessment_outcome == "needs_review":
        missing_ppe_text = "No final decision recorded."
    decision_rows = [
        [Paragraph("<b>Final decision time</b>", table_cell_bold), Paragraph(_format_datetime(final_timestamp), table_cell_style)],
        [Paragraph("<b>Confirmed missing PPE</b>", table_cell_bold), Paragraph(missing_ppe_text, table_cell_style)],
    ]
    decision_table = Table(decision_rows, colWidths=[CONTENT_WIDTH * 0.24, CONTENT_WIDTH * 0.76])
    decision_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f2f7fc")),
        ("GRID", (0, 0), (-1, -1), .5, colors.HexColor("#dbe6f1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(decision_table)
    story.append(Spacer(1, 12))

    # ==========================================
    # 2. ANALYSIS DETAILS
    # ==========================================
    story.append(Paragraph("1. Analysis Details & Media Information", section_heading_style))

    model_name = "YOLOv8 PPE Checkpoint"
    model_classes_desc = "Standard PPE classes"
    if detector_info:
        if detector_info.get("classes"):
            model_classes_desc = ", ".join(detector_info["classes"])
        if detector_info.get("message"):
            model_name = f"YOLOv8 ({detector_info['message']})"

    meta_rows = [
        [
            Paragraph("<b>Original Filename:</b>", table_cell_bold),
            Paragraph(original_filename, table_cell_style),
            Paragraph("<b>Stored Filename:</b>", table_cell_bold),
            Paragraph(stored_filename, table_cell_style),
        ],
        [
            Paragraph("<b>Media Type:</b>", table_cell_bold),
            Paragraph(media_type.capitalize(), table_cell_style),
            Paragraph("<b>File Size:</b>", table_cell_bold),
            Paragraph(_format_size(record.get("size_bytes")), table_cell_style),
        ],
        [
            Paragraph("<b>Submitted Timestamp:</b>", table_cell_bold),
            Paragraph(_format_datetime(created_at), table_cell_style),
            Paragraph("<b>Processing Status:</b>", table_cell_bold),
            Paragraph(status.upper(), table_cell_style),
        ],
        [
            Paragraph("<b>Workplace Zone:</b>", table_cell_bold),
            Paragraph(escape(str(record.get("zone") or "Not provided")), table_cell_style),
            Paragraph("<b>Analysis ID:</b>", table_cell_bold),
            Paragraph(str(record.get("analysis_id") or ""), table_cell_style),
        ],
        [
            Paragraph("<b>Detection Model:</b>", table_cell_bold),
            Paragraph(model_name, table_cell_style),
            Paragraph("<b>Target Classes:</b>", table_cell_bold),
            Paragraph(model_classes_desc, table_cell_style),
        ],
    ]

    meta_table = Table(meta_rows, colWidths=[CONTENT_WIDTH * 0.20, CONTENT_WIDTH * 0.30, CONTENT_WIDTH * 0.20, CONTENT_WIDTH * 0.30])
    meta_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(meta_table)

    if error_msg:
        story.append(Spacer(1, 6))
        error_table = Table(
            [[Paragraph(f"<b>Processing Error:</b> {error_msg}", notice_text)]],
            colWidths=[CONTENT_WIDTH],
        )
        error_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fee2e2")),
            ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#fca5a5")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]))
        story.append(error_table)

    story.append(Spacer(1, 12))

    # ==========================================
    # 3. ANNOTATED MEDIA
    # ==========================================
    story.append(Paragraph("2. Original Image", section_heading_style))
    original_filename_for_path = str(record.get("stored_filename") or "")
    original_path = MEDIA_UPLOAD_DIR / Path(original_filename_for_path).name if original_filename_for_path else None
    original_embedded = False
    if original_path and original_path.is_file() and Path(original_filename_for_path).name == original_filename_for_path and media_type == "image":
        try:
            with PILImage.open(original_path) as img:
                original_width, original_height = img.size
            original_ratio = min(CONTENT_WIDTH / original_width, 240.0 / original_height)
            original_flowable = Image(str(original_path), width=original_width * original_ratio, height=original_height * original_ratio)
            original_flowable.hAlign = "CENTER"
            story.append(original_flowable)
            original_embedded = True
        except Exception as error:
            logger.warning("Could not embed original analysis image: %s", error)
    if not original_embedded:
        story.append(Paragraph("Original image is unavailable in saved media storage.", body_muted))
    story.append(Spacer(1, 8))
    story.append(Paragraph("3. Annotated Media Visualization", section_heading_style))

    annotated_image_embedded = False
    if annotated_filename and status == "completed":
        annotated_path = ANNOTATED_DIR / Path(annotated_filename).name
        if annotated_path.is_file():
            try:
                with PILImage.open(annotated_path) as img:
                    orig_w, orig_h = img.size

                # Fit into max bounds (CONTENT_WIDTH x 260 pt)
                max_w = CONTENT_WIDTH
                max_h = 240.0
                ratio = min(max_w / orig_w, max_h / orig_h)
                render_w = orig_w * ratio
                render_h = orig_h * ratio

                img_flowable = Image(str(annotated_path), width=render_w, height=render_h)
                img_flowable.hAlign = "CENTER"

                img_box = Table(
                    [
                        [img_flowable],
                        [Paragraph("<b>Figure 1:</b> Actual YOLOv8 PPE detection annotations saved for this analysis.", body_muted)]
                    ],
                    colWidths=[CONTENT_WIDTH],
                )
                img_box.setStyle(TableStyle([
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0f172a")),
                    ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#1e293b")),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ]))
                story.append(img_box)
                annotated_image_embedded = True
            except Exception as e:
                logger.warning("Could not embed annotated image: %s", e)

    if not annotated_image_embedded:
        if media_type == "video":
            video_note = (
                "<b>Video Media Analysis:</b> Detections were extracted across streaming video frames. "
                "Per system design, continuous video frames are not saved as static composite images on disk. "
                "Detection Details summarizes counts by class and observed frames; unique-worker tracking is reported only when available."
            )
            note_bg = colors.HexColor("#f8fafc")
            note_border = colors.HexColor("#cbd5e1")
        elif status == "failed":
            video_note = "<b>No Annotated Output:</b> Inference failed or did not complete. No annotated image was produced."
            note_bg = colors.HexColor("#fee2e2")
            note_border = colors.HexColor("#fca5a5")
        else:
            video_note = "<b>Annotated Media Unavailable:</b> The annotated image file is not available in server storage."
            note_bg = colors.HexColor("#f8fafc")
            note_border = colors.HexColor("#cbd5e1")

        box_table = Table([[Paragraph(video_note, body_style)]], colWidths=[CONTENT_WIDTH])
        box_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), note_bg),
            ("BOX", (0, 0), (-1, -1), 1, note_border),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ]))
        story.append(box_table)

    story.append(Spacer(1, 14))

    # ==========================================
    # 4. SUMMARY CHARTS
    # ==========================================
    story.append(Paragraph("4. Summary Charts", section_heading_style))

    chart_class_buf = _generate_class_chart(detections) if detections else None
    chart_conf_buf = _generate_confidence_chart(detections) if detections else None

    # Check for person safety scores chart
    people_assessments = (safety_assessment.get("person_assessments", []) if safety_assessment else [])
    chart_score_buf = _generate_person_score_chart(people_assessments) if people_assessments else None
    _log_report_memory("after_chart_generation")

    charts_row = []
    if chart_class_buf and chart_conf_buf:
        chart_w = (CONTENT_WIDTH - 12) / 2
        chart_h = chart_w * (2.3 / 4.2)
        charts_row.append([
            Image(chart_class_buf, width=chart_w, height=chart_h),
            Image(chart_conf_buf, width=chart_w, height=chart_h),
        ])
        charts_table = Table(charts_row, colWidths=[chart_w, chart_w])
        charts_table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        story.append(charts_table)
    elif chart_class_buf:
        chart_w = 320
        chart_h = chart_w * (2.3 / 4.2)
        story.append(Image(chart_class_buf, width=chart_w, height=chart_h))
    else:
        story.append(Paragraph("<i>No detection charts available (no detections were saved or inference did not complete).</i>", body_muted))

    if chart_score_buf:
        story.append(Spacer(1, 8))
        score_chart_w = 320
        score_chart_h = score_chart_w * (2.3 / 4.2)
        score_chart_flow = Image(chart_score_buf, width=score_chart_w, height=score_chart_h)
        score_chart_flow.hAlign = "CENTER"
        story.append(score_chart_flow)
    elif safety_assessment and safety_assessment.get("rules_configured"):
        story.append(Spacer(1, 4))
        story.append(Paragraph(
            "<i>Note on compliance charts: A safety score chart is omitted because no person assessment met complete unambiguous scoring criteria. VigilantAI does not invent scores or substitute confidence as compliance.</i>",
            body_muted
        ))

    story.append(Spacer(1, 14))

    # ==========================================
    # 5. DETECTION DETAILS TABLE
    # ==========================================
    story.append(Paragraph("5. Detection Details", section_heading_style))

    if not detections:
        empty_det_msg = (
            "No detections recorded. Inference either encountered an error or no target classes "
            "met the confidence threshold."
            if status == "failed"
            else "Inference completed successfully, but no target PPE or person classes were detected."
        )
        story.append(Paragraph(empty_det_msg, body_style))
    else:
        if media_type == "video":
            video_summary = (safety_assessment or {}).get("video_summary") or {}
            total_detections = len(detections)
            person_detections = sum(1 for det in detections if str(det.get("class_name", "")).casefold() == "person")
            missing_detections = sum(1 for det in detections if str(det.get("class_name", "")).casefold().startswith("no_"))
            ppe_detections = sum(1 for det in detections if str(det.get("class_name", "")).casefold() not in {"person", "none"})
            frames_processed = video_summary.get("frames_processed")
            unique_workers = video_summary.get("unique_worker_count")
            story.append(Paragraph(
                f"<b>Video processing summary:</b> {total_detections} object detections; "
                f"{person_detections} person detections; {ppe_detections} PPE detections; "
                f"{missing_detections} explicit model-indicated PPE exceptions. "
                f"Frames processed: {frames_processed if frames_processed is not None else 'not recorded for this analysis'}. "
                f"Unique tracked workers: {unique_workers if unique_workers is not None else 'unavailable; cross-frame tracking is not configured'}.",
                body_style,
            ))
            class_summary: dict[str, dict] = {}
            for detection in detections:
                label = str(detection.get("class_name") or "Unknown")
                aggregate = class_summary.setdefault(label, {"count": 0, "frames": set(), "confidence": []})
                aggregate["count"] += 1
                if detection.get("frame_index") is not None:
                    aggregate["frames"].add(detection["frame_index"])
                confidence = detection.get("confidence")
                if isinstance(confidence, (int, float)):
                    aggregate["confidence"].append(float(confidence))
            det_rows = [[
                Paragraph("<b>Class</b>", table_header_style),
                Paragraph("<b>Detection count</b>", table_header_style),
                Paragraph("<b>Frames observed</b>", table_header_style),
                Paragraph("<b>Mean confidence</b>", table_header_style),
            ]]
            for label, aggregate in sorted(class_summary.items()):
                confidences = aggregate["confidence"]
                mean_confidence = f"{sum(confidences) / len(confidences) * 100:.1f}%" if confidences else "N/A"
                det_rows.append([
                    Paragraph(label, table_cell_style),
                    Paragraph(str(aggregate["count"]), table_cell_style),
                    Paragraph(str(len(aggregate["frames"])) if aggregate["frames"] else "not recorded", table_cell_style),
                    Paragraph(mean_confidence, table_cell_style),
                ])
            det_table = Table(det_rows, colWidths=[CONTENT_WIDTH * 0.34, CONTENT_WIDTH * 0.20, CONTENT_WIDTH * 0.23, CONTENT_WIDTH * 0.23], repeatRows=1)
        else:
            association_map = {}
            if safety_assessment and "person_assessments" in safety_assessment:
                for person in safety_assessment["person_assessments"]:
                    person_id = person.get("person_id", "Person")
                    for item in person.get("all_supported_items") or person.get("assessed_items", []):
                        for evidence in item.get("positive_evidence", []) + item.get("negative_evidence", []):
                            association_map[tuple(evidence.get("bbox_xyxy", []))] = f"{person_id} ({item.get('item', 'PPE')})"
            det_rows = [[
                Paragraph("<b>#</b>", table_header_style),
                Paragraph("<b>Class</b>", table_header_style),
                Paragraph("<b>Confidence</b>", table_header_style),
                Paragraph("<b>Bounding Box</b>", table_header_style),
                Paragraph("<b>Rule Association</b>", table_header_style),
            ]]
            for idx, det in enumerate(detections, start=1):
                class_name = str(det.get("class_name", "Unknown"))
                conf = det.get("confidence")
                conf_str = f"{float(conf) * 100:.1f}%" if isinstance(conf, (int, float)) else "N/A"
                bbox = det.get("bbox_xyxy")
                bbox_str = f"[{bbox[0]:.1f}, {bbox[1]:.1f}, {bbox[2]:.1f}, {bbox[3]:.1f}]" if isinstance(bbox, (list, tuple)) and len(bbox) == 4 else "Unavailable"
                box_key = tuple(bbox) if isinstance(bbox, (list, tuple)) and len(bbox) == 4 else ()
                det_rows.append([
                    Paragraph(str(idx), table_cell_style),
                    Paragraph(f"<b>{class_name}</b>", table_cell_style),
                    Paragraph(conf_str, table_cell_style),
                    Paragraph(f"<font face='Courier' size='7'>{bbox_str}</font>", table_cell_style),
                    Paragraph(association_map.get(box_key, "—"), table_cell_style),
                ])
            col_widths = [24, 95, 75, 200, 138]
            det_table = Table(det_rows, colWidths=col_widths, repeatRows=1)

        det_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(det_table)

    story.append(Spacer(1, 14))

    # ==========================================
    # 6. SAFETY ASSESSMENT
    # ==========================================
    story.append(Paragraph("6. Safety Assessment & Rule Evaluation", section_heading_style))

    if not safety_assessment:
        story.append(Paragraph(
            "<b>No Safety-Rule Evaluation Saved:</b> Safety rules were either not configured when this "
            "analysis ran or this record predates safety-rule persistence. In accordance with system policy, "
            "analyses are not retroactively scored with synthetic data.",
            body_style,
        ))
    elif not safety_assessment.get("rules_configured", True) or safety_assessment.get("status") == "failed":
        story.append(Paragraph(
            f"<b>Rule Evaluation Inactive/Failed:</b> {safety_assessment.get('message', 'Rule evaluation could not complete.')}",
            body_style,
        ))
    else:
        req_items = safety_assessment.get("required_items") or []
        req_str = ", ".join(req_items) if req_items else "None specified"
        weights = safety_assessment.get("weights") or {}
        weights_str = ", ".join(f"{k}: {v}" for k, v in weights.items()) or "None"
        ppe_thresh = safety_assessment.get("ppe_confidence_threshold", "N/A")
        person_thresh = safety_assessment.get("person_confidence_threshold", "N/A")

        rule_summary_rows = [
            [
                Paragraph("<b>Required PPE:</b>", table_cell_bold),
                Paragraph(req_str, table_cell_style),
                Paragraph("<b>Item Weights:</b>", table_cell_bold),
                Paragraph(weights_str, table_cell_style),
            ],
            [
                Paragraph("<b>PPE Confidence Thresh:</b>", table_cell_bold),
                Paragraph(str(ppe_thresh), table_cell_style),
                Paragraph("<b>Person Confidence Thresh:</b>", table_cell_bold),
                Paragraph(str(person_thresh), table_cell_style),
            ],
        ]
        rule_summary_table = Table(rule_summary_rows, colWidths=[CONTENT_WIDTH * 0.22, CONTENT_WIDTH * 0.28, CONTENT_WIDTH * 0.22, CONTENT_WIDTH * 0.28])
        rule_summary_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(rule_summary_table)
        story.append(Spacer(1, 6))

        formula_text = safety_assessment.get("score_formula")
        if formula_text:
            story.append(Paragraph(f"<b>Scoring Formula:</b> <i>{formula_text}</i>", body_muted))
            story.append(Spacer(1, 6))

        people = safety_assessment.get("person_assessments") or []
        if not people:
            msg = safety_assessment.get("message") or "No person detection met the configured confidence threshold with a valid bounding box."
            story.append(Paragraph(f"<b>Person Assessment Summary:</b> {msg}", body_style))
        else:
            story.append(Paragraph("<b>Evaluated Workers / Person Detections:</b>", section_subheading_style))
            person_headers = [
                Paragraph("<b>Person ID</b>", table_header_style),
                Paragraph("<b>Confidence</b>", table_header_style),
                Paragraph("<b>Bounding Box</b>", table_header_style),
                Paragraph("<b>Status</b>", table_header_style),
                Paragraph("<b>Safety Score</b>", table_header_style),
                Paragraph("<b>Risk Level</b>", table_header_style),
            ]
            person_rows = [person_headers]
            for p in people:
                p_id = p.get("person_id", "Person")
                p_conf = p.get("person_confidence")
                p_conf_str = f"{float(p_conf)*100:.1f}%" if isinstance(p_conf, (int, float)) else "N/A"
                p_box = p.get("person_bbox_xyxy")
                p_box_str = f"[{p_box[0]:.1f}, {p_box[1]:.1f}, {p_box[2]:.1f}, {p_box[3]:.1f}]" if isinstance(p_box, (list, tuple)) and len(p_box) == 4 else "N/A"
                # Keep the report display aligned with person/item classifications.
                raw_status = p.get("status", "unknown")
                if isinstance(raw_status, str) and raw_status.upper() in {"INSUFFICIENT_DATA", "INSUFFICIENT_EVIDENCE"}:
                    p_status = "INCONCLUSIVE"
                else:
                    p_status = str(raw_status).replace("_", " ").capitalize()
                raw_score = p.get("safety_score")
                # Show user-friendly label when score is unavailable
                if isinstance(raw_score, (int, float)):
                    score_str = f"{raw_score:.1f} / 100"
                else:
                    score_str = "Not assessed"
                # Do not expose internal uncertainty state names in the report.
                raw_risk = p.get("risk_level", "unknown")
                if isinstance(raw_risk, str) and raw_risk.upper() in {"INSUFFICIENT_DATA", "INSUFFICIENT_EVIDENCE"}:
                    risk_lvl = "INCONCLUSIVE"
                else:
                    risk_lvl = str(raw_risk).upper()

                person_rows.append([
                    Paragraph(f"<b>{p_id}</b>", table_cell_style),
                    Paragraph(p_conf_str, table_cell_style),
                    Paragraph(f"<font face='Courier' size='7'>{p_box_str}</font>", table_cell_style),
                    Paragraph(p_status, table_cell_style),
                    Paragraph(score_str, table_cell_style),
                    Paragraph(risk_lvl, table_cell_style),
                ])

            person_table = Table(person_rows, colWidths=[CONTENT_WIDTH * 0.16, CONTENT_WIDTH * 0.14, CONTENT_WIDTH * 0.28, CONTENT_WIDTH * 0.16, CONTENT_WIDTH * 0.14, CONTENT_WIDTH * 0.12], repeatRows=1)
            person_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]))
            story.append(person_table)

            # Assessed items breakdown
            story.append(Spacer(1, 6))
            story.append(Paragraph("<b>Item Evidence Breakdown by Worker:</b>", section_subheading_style))
            item_headers = [
                Paragraph("<b>Person</b>", table_header_style),
                Paragraph("<b>Item</b>", table_header_style),
                Paragraph("<b>Status</b>", table_header_style),
                Paragraph("<b>Weight</b>", table_header_style),
                Paragraph("<b>Evaluation Reason / Evidence</b>", table_header_style),
            ]
            item_rows = [item_headers]
            for p in people:
                p_id = p.get("person_id", "Person")
                for item in p.get("all_supported_items") or p.get("assessed_items", []):
                    item_name = item.get("item", "—")
                    raw_item_status = str(item.get("status", "unknown")).casefold()
                    item_st = "SAFE – PPE detected" if raw_item_status == "present" else (
                        "VIOLATION – PPE missing" if raw_item_status in {"missing", "explicitly_missing"}
                        else "INCONCLUSIVE – insufficient evidence"
                    )
                    w = item.get("weight", 1.0)
                    reason = item.get("reason", "Insufficient visual evidence to classify this item.")
                    pos_ev = item.get("positive_evidence", [])
                    neg_ev = item.get("negative_evidence", [])
                    ev_notes = []
                    if pos_ev:
                        ev_notes.append(f"Positive: {len(pos_ev)} detection(s)")
                    if neg_ev:
                        ev_notes.append(f"Missing evidence: {len(neg_ev)} detection(s)")
                    full_reason = reason + (f" ({'; '.join(ev_notes)})" if ev_notes else "")

                    item_rows.append([
                        Paragraph(p_id, table_cell_style),
                        Paragraph(f"<b>{item_name}</b>", table_cell_style),
                        Paragraph(item_st, table_cell_style),
                        Paragraph(str(w), table_cell_style),
                        Paragraph(full_reason, table_cell_style),
                    ])

            item_table = Table(item_rows, colWidths=[CONTENT_WIDTH * 0.15, CONTENT_WIDTH * 0.15, CONTENT_WIDTH * 0.18, CONTENT_WIDTH * 0.10, CONTENT_WIDTH * 0.42], repeatRows=1)
            item_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]))
            story.append(item_table)

        violations = safety_assessment.get("violation_details") or []
        story.append(Spacer(1, 6))
        if violations:
            story.append(Paragraph("<b>Identified Violations (Explicit Missing-PPE Classes):</b>", section_subheading_style))
            v_headers = [
                Paragraph("<b>Person ID</b>", table_header_style),
                Paragraph("<b>Item</b>", table_header_style),
                Paragraph("<b>Detected Class</b>", table_header_style),
                Paragraph("<b>Confidence</b>", table_header_style),
                Paragraph("<b>Coordinates</b>", table_header_style),
            ]
            v_rows = [v_headers]
            for v in violations:
                v_conf = v.get("confidence")
                v_conf_str = f"{float(v_conf)*100:.1f}%" if isinstance(v_conf, (int, float)) else "N/A"
                v_box = v.get("bbox_xyxy")
                v_box_str = f"[{v_box[0]:.1f}, {v_box[1]:.1f}, {v_box[2]:.1f}, {v_box[3]:.1f}]" if isinstance(v_box, (list, tuple)) and len(v_box) == 4 else "N/A"
                v_rows.append([
                    Paragraph(str(v.get("person_id", "—")), table_cell_style),
                    Paragraph(str(v.get("item", "—")), table_cell_style),
                    Paragraph(f"<b>{v.get('class_name', '—')}</b>", table_cell_style),
                    Paragraph(v_conf_str, table_cell_style),
                    Paragraph(f"<font face='Courier' size='7'>{v_box_str}</font>", table_cell_style),
                ])
            v_table = Table(v_rows, colWidths=[CONTENT_WIDTH * 0.18, CONTENT_WIDTH * 0.18, CONTENT_WIDTH * 0.24, CONTENT_WIDTH * 0.16, CONTENT_WIDTH * 0.24])
            v_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#991b1b")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#fca5a5")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fff1f2")]),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]))
            story.append(v_table)
        else:
            story.append(Paragraph("<i>No explicit missing-PPE violations were logged for this analysis.</i>", body_muted))

    story.append(Spacer(1, 14))

    # ==========================================
    # 7. CONCLUSION & LIMITATIONS
    # ==========================================
    story.append(KeepTogether([
        Paragraph("7. Summary Findings & Technical Limitations", section_heading_style),
        Paragraph(
            f"<b>Summary:</b> Analysis <code>{analysis_id}</code> was processed with status <b>{status.upper()}</b>. "
            f"The YOLOv8 model registered <b>{len(detections)}</b> total detection(s). " +
            (
                f"Rule evaluation evaluated {len(safety_assessment.get('person_assessments', []))} person(s). "
                if safety_assessment and safety_assessment.get('rules_configured')
                else "No safety scores were calculated. "
            ) +
            "All statistics reflect genuine recorded values stored in the system database.",
            body_style,
        ),
        Spacer(1, 8),
        Paragraph("<b>Technical Scope & Disclaimers:</b>", section_subheading_style),
        Paragraph(
            "1. <b>Model Uncertainty:</b> Detection bounding boxes and confidence scores reflect statistical inference "
            "from the YOLOv8 neural network. High confidence does not constitute an absolute legal or safety certification.<br/>"
            "2. <b>Absence Policy:</b> In compliance with VigilantAI rules, the absence of a PPE detection is treated as "
            "an unconfirmed status rather than an assumed violation. Only explicit negative classifications (e.g., 'no helmet') "
            "or unambiguous non-compliance under valid person bounding boxes trigger violations.<br/>"
            "3. <b>Spatial Association:</b> Person-level association utilizes 2D spatial intersection heuristics on the given "
            "frame. It does not perform biometric identification, multi-camera tracking, or cross-frame identity persistence.<br/>"
            "4. <b>Environmental Factors:</b> Lighting, distance, occlusions, camera angle, and lens distortion can impact "
            "detection accuracy. This report is designed as an inspection aid for human safety managers.",
            disclaimer_style,
        ),
    ]))

    doc.build(story, canvasmaker=NumberedCanvas)
    pdf_bytes = buffer.getvalue()
    _log_report_memory("after_pdf_generation")
    return pdf_bytes
