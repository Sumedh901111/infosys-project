from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape
import zipfile

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

NAVY = colors.HexColor("#18395f")
BLUE = colors.HexColor("#1f64a3")
PALE_BLUE = colors.HexColor("#edf4fa")
PALE_GRAY = colors.HexColor("#f8fafc")
TEXT = colors.HexColor("#1d2b40")
MUTED = colors.HexColor("#65758b")
GRID = colors.HexColor("#dce4ed")
GREEN = colors.HexColor("#238269")
AMBER = colors.HexColor("#a96812")
RED = colors.HexColor("#b83e46")

CATEGORY_LABELS = {
    "helmet": "Missing Helmet",
    "vest": "Missing Safety Vest",
    "gloves": "Missing Gloves",
    "goggles": "Missing Goggles",
    "boots": "Missing Boots",
}


def _format_item_name(item: str | None) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", str(item or "").casefold()).strip()
    return CATEGORY_LABELS.get(norm, f"Missing {norm.title()}" if norm else "PPE Violation")


class NumberedCanvas(canvas.Canvas):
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
            self.draw_page_number(num_pages)
            super().showPage()
        super().save()

    def draw_page_number(self, page_count: int):
        self.saveState()
        self.setFont("Helvetica", 7.5)
        self.setFillColor(MUTED)
        self.setStrokeColor(GRID)
        self.setLineWidth(0.5)
        self.line(40, 30, letter[0] - 40, 30)
        self.drawString(40, 20, "VigilantAI Workplace Safety · PPE Violation Monitoring & Resolution Report · Confidential")
        self.drawRightString(letter[0] - 40, 20, f"Page {self._pageNumber} of {page_count}")
        self.restoreState()


def _get_styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "VTitle", parent=base["Title"], fontName="Helvetica-Bold",
            fontSize=18, leading=22, textColor=NAVY, alignment=TA_LEFT,
            spaceAfter=3,
        ),
        "kicker": ParagraphStyle(
            "VKicker", parent=base["Normal"], fontName="Helvetica-Bold",
            fontSize=8, leading=10, textColor=BLUE, alignment=TA_LEFT,
            spaceAfter=2,
        ),
        "subtitle": ParagraphStyle(
            "VSubtitle", parent=base["Normal"], fontName="Helvetica",
            fontSize=8.5, leading=12, textColor=MUTED, alignment=TA_LEFT,
            spaceAfter=10,
        ),
        "section": ParagraphStyle(
            "VSection", parent=base["Heading2"], fontName="Helvetica-Bold",
            fontSize=11, leading=14, textColor=NAVY, spaceBefore=8,
            spaceAfter=4, keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "VBody", parent=base["BodyText"], fontName="Helvetica",
            fontSize=8, leading=11, textColor=TEXT, spaceAfter=4,
        ),
        "cell": ParagraphStyle(
            "VCell", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7.5, leading=10, textColor=TEXT,
        ),
        "cell_bold": ParagraphStyle(
            "VCellBold", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=7.5, leading=10, textColor=NAVY,
        ),
        "cell_muted": ParagraphStyle(
            "VCellMuted", parent=base["BodyText"], fontName="Helvetica",
            fontSize=7, leading=9, textColor=MUTED,
        ),
        "header": ParagraphStyle(
            "VHeader", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=7.5, leading=10, textColor=colors.white,
        ),
        "kpi_value": ParagraphStyle(
            "VKpiValue", parent=base["Normal"], fontName="Helvetica-Bold",
            fontSize=14, leading=17, textColor=NAVY, alignment=TA_CENTER,
        ),
        "kpi_label": ParagraphStyle(
            "VKpiLabel", parent=base["Normal"], fontName="Helvetica",
            fontSize=7.5, leading=9, textColor=MUTED, alignment=TA_CENTER,
        ),
    }


def generate_violations_pdf_report(
    records: list[dict],
    metrics: dict,
    filters: dict | None = None,
) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=42,
    )
    styles = _get_styles()
    story = []

    # Title & Header
    story.append(Paragraph("VIGILANTAI WORKPLACE SAFETY", styles["kicker"]))
    story.append(Paragraph("PPE Violation Monitoring & Resolution Report", styles["title"]))
    
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    filter_parts = []
    if filters:
        if filters.get("status") and filters["status"] != "all":
            filter_parts.append(f"Status: {filters['status'].title()}")
        if filters.get("item") and filters["item"] != "all":
            filter_parts.append(f"PPE Type: {_format_item_name(filters['item'])}")
        if filters.get("location") and filters["location"] != "all":
            filter_parts.append(f"Location: {filters['location']}")
        if filters.get("department") and filters["department"] != "all":
            filter_parts.append(f"Department: {filters['department']}")
        if filters.get("start_date"):
            filter_parts.append(f"From: {filters['start_date']}")
        if filters.get("end_date"):
            filter_parts.append(f"To: {filters['end_date']}")
        if filters.get("search"):
            filter_parts.append(f"Search: '{filters['search']}'")

    filter_desc = " · ".join(filter_parts) if filter_parts else "All recorded violations"
    story.append(Paragraph(
        f"Generated: {generated_at} · Total matching records: {len(records)} · Filters: {escape(filter_desc)}",
        styles["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1, color=GRID, spaceAfter=8, spaceBefore=0))

    # KPI summary cards in table
    total_v = metrics.get("total_violations", len(records))
    pending_v = metrics.get("pending_violations", sum(1 for r in records if r.get("status") == "pending"))
    reviewed_v = metrics.get("reviewed_violations", sum(1 for r in records if r.get("status") == "reviewed"))
    resolved_v = metrics.get("resolved_violations", sum(1 for r in records if r.get("status") == "resolved"))
    res_rate = metrics.get("resolution_rate")
    if res_rate is None and total_v:
        res_rate = round(100.0 * resolved_v / total_v, 1)

    kpi_cells = [
        [
            Paragraph(str(total_v), styles["kpi_value"]),
            Paragraph(str(pending_v), styles["kpi_value"]),
            Paragraph(str(reviewed_v), styles["kpi_value"]),
            Paragraph(str(resolved_v), styles["kpi_value"]),
            Paragraph(f"{res_rate if res_rate is not None else 0}%", styles["kpi_value"]),
        ],
        [
            Paragraph("Total Violations", styles["kpi_label"]),
            Paragraph("Pending Review", styles["kpi_label"]),
            Paragraph("In Review", styles["kpi_label"]),
            Paragraph("Resolved", styles["kpi_label"]),
            Paragraph("Resolution Rate", styles["kpi_label"]),
        ],
    ]
    kpi_table = Table(kpi_cells, colWidths=[108] * 5)
    kpi_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE_BLUE),
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(kpi_table)
    story.append(Spacer(1, 10))

    # Violations Details Table
    story.append(Paragraph("Violation Records", styles["section"]))

    if not records:
        story.append(Paragraph("No violation records match the specified filters.", styles["body"]))
    else:
        table_rows = [
            [
                Paragraph("Date / Time", styles["header"]),
                Paragraph("Violation Type", styles["header"]),
                Paragraph("Worker", styles["header"]),
                Paragraph("Location / Dept", styles["header"]),
                Paragraph("Severity", styles["header"]),
                Paragraph("Status", styles["header"]),
                Paragraph("Corrective Action & Notes", styles["header"]),
            ]
        ]

        for r in records:
            dt_str = str(r.get("created_at") or "")[:19].replace("T", " ")
            item_name = _format_item_name(r.get("item"))
            worker = str(r.get("person_id") or "worker")
            loc = str(r.get("location") or "Not provided")
            dept = str(r.get("department") or "Not provided")
            loc_dept = f"<b>{escape(loc)}</b><br/><font color='#65758b'>{escape(dept)}</font>" if dept else escape(loc)
            sev = str(r.get("severity") or "High")
            status = str(r.get("status") or "pending").title()

            notes = []
            if r.get("corrective_action"):
                notes.append(f"<b>Action:</b> {escape(r['corrective_action'])}")
            if r.get("remarks"):
                notes.append(f"<b>Note:</b> {escape(r['remarks'])}")
            if r.get("resolved_at"):
                notes.append(f"<font color='#238269'>Resolved: {escape(str(r['resolved_at'])[:10])}</font>")
            notes_str = "<br/>".join(notes) if notes else "<font color='#94a3b8'>No notes</font>"

            table_rows.append([
                Paragraph(escape(dt_str), styles["cell"]),
                Paragraph(f"<b>{escape(item_name)}</b>", styles["cell"]),
                Paragraph(escape(worker), styles["cell_muted"]),
                Paragraph(loc_dept, styles["cell"]),
                Paragraph(escape(sev), styles["cell"]),
                Paragraph(f"<b>{escape(status)}</b>", styles["cell"]),
                Paragraph(notes_str, styles["cell"]),
            ])

        col_widths = [72, 88, 48, 96, 44, 52, 140]
        v_table = Table(table_rows, colWidths=col_widths, repeatRows=1)
        v_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE_GRAY]),
            ("GRID", (0, 0), (-1, -1), 0.4, GRID),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(v_table)

    doc.build(story, canvasmaker=NumberedCanvas)
    return buffer.getvalue()


def generate_violations_csv_report(records: list[dict]) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Violation ID",
        "Analysis ID",
        "Detection Date",
        "PPE Category",
        "Violation Type",
        "Person ID",
        "Location",
        "Department",
        "Severity",
        "Status",
        "Corrective Action",
        "Remarks",
        "Resolved At",
        "Resolved By",
        "Original Media",
    ])
    for r in records:
        writer.writerow([
            r.get("violation_id", ""),
            r.get("analysis_id", ""),
            r.get("created_at", ""),
            r.get("item", ""),
            _format_item_name(r.get("item")),
            r.get("person_id", ""),
            r.get("location") or "Not provided",
            r.get("department") or "Not provided",
            r.get("severity", ""),
            r.get("status", ""),
            r.get("corrective_action", ""),
            r.get("remarks", ""),
            r.get("resolved_at", ""),
            r.get("resolved_by", ""),
            r.get("original_filename", ""),
        ])
    return output.getvalue()


def _escape_xml(val: object) -> str:
    return escape(str(val if val is not None else ""))


def generate_violations_xlsx_report(
    records: list[dict],
    metrics: dict,
    filters: dict | None = None,
) -> bytes:
    """Generate a clean, fully-compliant OpenXML (.xlsx) workbook using zipfile."""
    buf = io.BytesIO()

    # Build sheet1 XML (Violations)
    headers = [
        "Violation ID",
        "Analysis ID",
        "Detection Date",
        "Violation Type",
        "PPE Item",
        "Person / Worker",
        "Location",
        "Department",
        "Severity",
        "Status",
        "Corrective Action",
        "Reviewer Remarks",
        "Resolved At",
        "Resolved By",
        "Original Media File",
    ]

    sheet1_rows = []
    # Row 1: Header row (style index 1 = header bold)
    row_xml = ['<row r="1">']
    for col_idx, h in enumerate(headers, start=1):
        col_letter = _excel_col_letter(col_idx)
        row_xml.append(f'<c r="{col_letter}1" t="inlineStr" s="1"><is><t>{_escape_xml(h)}</t></is></c>')
    row_xml.append('</row>')
    sheet1_rows.append("".join(row_xml))

    for row_idx, r in enumerate(records, start=2):
        row_cells = [
            r.get("violation_id", ""),
            r.get("analysis_id", ""),
            r.get("created_at", ""),
            _format_item_name(r.get("item")),
            r.get("item", ""),
            r.get("person_id", ""),
            r.get("location") or "Not provided",
            r.get("department") or "Not provided",
            r.get("severity", ""),
            str(r.get("status", "")).title(),
            r.get("corrective_action", ""),
            r.get("remarks", ""),
            r.get("resolved_at", ""),
            r.get("resolved_by", ""),
            r.get("original_filename", ""),
        ]
        row_xml = [f'<row r="{row_idx}">']
        for col_idx, cell_val in enumerate(row_cells, start=1):
            col_letter = _excel_col_letter(col_idx)
            row_xml.append(f'<c r="{col_letter}{row_idx}" t="inlineStr"><is><t>{_escape_xml(cell_val)}</t></is></c>')
        row_xml.append('</row>')
        sheet1_rows.append("".join(row_xml))

    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">\n'
        f'<sheetData>{"".join(sheet1_rows)}</sheetData>\n'
        '</worksheet>'
    )

    # Build sheet2 XML (Summary & KPIs)
    sheet2_rows = []
    kpis = [
        ("Metric", "Value"),
        ("Total Violations", str(metrics.get("total_violations", len(records)))),
        ("Pending Review", str(metrics.get("pending_violations", 0))),
        ("In Review / Reviewed", str(metrics.get("reviewed_violations", 0))),
        ("Resolved Violations", str(metrics.get("resolved_violations", 0))),
        ("Resolution Rate (%)", f"{metrics.get('resolution_rate', 0)}%"),
        ("Report Generated At", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")),
    ]
    for row_idx, (k, v) in enumerate(kpis, start=1):
        s_attr = ' s="1"' if row_idx == 1 else ""
        sheet2_rows.append(
            f'<row r="{row_idx}">'
            f'<c r="A{row_idx}" t="inlineStr"{s_attr}><is><t>{_escape_xml(k)}</t></is></c>'
            f'<c r="B{row_idx}" t="inlineStr"{s_attr}><is><t>{_escape_xml(v)}</t></is></c>'
            f'</row>'
        )

    # Breakdown by category
    cur_row = len(kpis) + 2
    sheet2_rows.append(f'<row r="{cur_row}"><c r="A{cur_row}" t="inlineStr" s="1"><is><t>Category Breakdown</t></is></c><c r="B{cur_row}" t="inlineStr" s="1"><is><t>Violations</t></is></c></row>')
    cur_row += 1
    for cat in metrics.get("by_category", []):
        sheet2_rows.append(f'<row r="{cur_row}"><c r="A{cur_row}" t="inlineStr"><is><t>{_escape_xml(cat.get("category", cat.get("item")))}</t></is></c><c r="B{cur_row}" t="inlineStr"><is><t>{cat.get("count", 0)}</t></is></c></row>')
        cur_row += 1

    # Breakdown by location
    cur_row += 1
    sheet2_rows.append(f'<row r="{cur_row}"><c r="A{cur_row}" t="inlineStr" s="1"><is><t>Location Breakdown</t></is></c><c r="B{cur_row}" t="inlineStr" s="1"><is><t>Violations</t></is></c></row>')
    cur_row += 1
    for loc in metrics.get("by_location", []):
        sheet2_rows.append(f'<row r="{cur_row}"><c r="A{cur_row}" t="inlineStr"><is><t>{_escape_xml(loc.get("location"))}</t></is></c><c r="B{cur_row}" t="inlineStr"><is><t>{loc.get("count", 0)}</t></is></c></row>')
        cur_row += 1

    sheet2_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">\n'
        f'<sheetData>{"".join(sheet2_rows)}</sheetData>\n'
        '</worksheet>'
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">\n'
        '  <fonts count="2">\n'
        '    <font><name val="Calibri"/><sz val="11"/></font>\n'
        '    <font><b/><name val="Calibri"/><sz val="11"/><color rgb="FF18395F"/></font>\n'
        '  </fonts>\n'
        '  <fills count="2">\n'
        '    <fill><patternFill patternType="none"/></fill>\n'
        '    <fill><patternFill patternType="gray125"/></fill>\n'
        '  </fills>\n'
        '  <borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>\n'
        '  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>\n'
        '  <cellXfs count="2">\n'
        '    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>\n'
        '    <xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>\n'
        '  </cellXfs>\n'
        '</styleSheet>'
    )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        '  <Default Extension="xml" ContentType="application/xml"/>\n'
        '  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>\n'
        '  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>\n'
        '  <Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>\n'
        '  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>\n'
        '</Types>'
    )

    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        '  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>\n'
        '</Relationships>'
    )

    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        '  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>\n'
        '  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>\n'
        '  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>\n'
        '</Relationships>'
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">\n'
        '  <sheets>\n'
        '    <sheet name="Violations" sheetId="1" r:id="rId1"/>\n'
        '    <sheet name="Summary &amp; KPIs" sheetId="2" r:id="rId2"/>\n'
        '  </sheets>\n'
        '</workbook>'
    )

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml)
        zf.writestr("xl/worksheets/sheet2.xml", sheet2_xml)

    return buf.getvalue()


def _excel_col_letter(col_idx: int) -> str:
    """1-based col index to Excel letter: 1->A, 26->Z, 27->AA."""
    result = []
    while col_idx > 0:
        col_idx, rem = divmod(col_idx - 1, 26)
        result.append(chr(65 + rem))
    return "".join(reversed(result))
