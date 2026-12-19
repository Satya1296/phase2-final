import io
from typing import Any, Dict, List

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# CodeRecall AI PDF Palette
INDIGO = colors.HexColor("#4F46E5")
INDIGO_DARK = colors.HexColor("#1E1B4B")
SLATE_DARK = colors.HexColor("#0F172A")
SLATE_MED = colors.HexColor("#334155")
SLATE_MUTED = colors.HexColor("#64748B")
BORDER = colors.HexColor("#CBD5E1")
BG_LIGHT = colors.HexColor("#F8FAFC")
BG_INDIGO = colors.HexColor("#EEF2FF")
BG_EMERALD = colors.HexColor("#ECFDF5")
BG_AMBER = colors.HexColor("#FFFBEB")
BG_ROSE = colors.HexColor("#FFF1F2")
EMERALD = colors.HexColor("#10B981")
CYAN = colors.HexColor("#06B6D4")
AMBER = colors.HexColor("#F59E0B")
ROSE = colors.HexColor("#EF4444")
PURPLE = colors.HexColor("#8B5CF6")
BLUE = colors.HexColor("#3B82F6")

CHART_COLORS = [EMERALD, ROSE, AMBER, PURPLE, CYAN, BLUE, SLATE_MUTED]


class _NumberedCanvas(canvas.Canvas):
    """Custom canvas stamping consistent CodeRecall AI header/footer and Page X of Y."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states: List[Dict[str, Any]] = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(num_pages)
            super().showPage()
        super().save()

    def _draw_chrome(self, total_pages: int):
        width, height = A4
        page_num = self._pageNumber
        self.saveState()

        # Subtle running header on pages 2+
        if page_num > 1:
            self.setStrokeColor(BORDER)
            self.setLineWidth(0.5)
            self.line(0.6 * inch, height - 0.55 * inch, width - 0.6 * inch, height - 0.55 * inch)
            self.setFont("Helvetica-Bold", 8)
            self.setFillColor(INDIGO)
            self.drawString(0.6 * inch, height - 0.45 * inch, "CodeRecall AI")
            self.setFont("Helvetica", 8)
            self.setFillColor(SLATE_MUTED)
            self.drawRightString(
                width - 0.6 * inch,
                height - 0.45 * inch,
                "Personal Coding Performance Report",
            )

        # Running footer on every page
        self.setStrokeColor(BORDER)
        self.setLineWidth(0.5)
        self.line(0.6 * inch, 0.55 * inch, width - 0.6 * inch, 0.55 * inch)
        self.setFont("Helvetica", 7.5)
        self.setFillColor(SLATE_MUTED)
        self.drawString(
            0.6 * inch,
            0.36 * inch,
            "Generated dynamically from authenticated user submissions | CodeRecall AI",
        )
        self.drawRightString(
            width - 0.6 * inch,
            0.36 * inch,
            f"Page {page_num} of {total_pages}",
        )
        self.restoreState()


def _safe_text(val: Any) -> str:
    if val is None:
        return "N/A"
    return (
        str(val)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _make_styles():
    base = getSampleStyleSheet()
    return {
        "brand_title": ParagraphStyle(
            "BrandTitle",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=19,
            leading=23,
            textColor=colors.white,
            alignment=0,
            spaceAfter=4,
        ),
        "brand_sub": ParagraphStyle(
            "BrandSub",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9.5,
            leading=13,
            textColor=colors.HexColor("#E0E7FF"),
        ),
        "section": ParagraphStyle(
            "SectionHeading",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=12.5,
            leading=16,
            textColor=INDIGO_DARK,
            spaceBefore=12,
            spaceAfter=5,
        ),
        "body": ParagraphStyle(
            "BodyText",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.8,
            leading=12.5,
            textColor=SLATE_MED,
        ),
        "note": ParagraphStyle(
            "NoteText",
            parent=base["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=7.8,
            leading=11,
            textColor=SLATE_MUTED,
            spaceBefore=3,
            spaceAfter=5,
        ),
        "kpi_val": ParagraphStyle(
            "KPIVal",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=17,
            textColor=INDIGO_DARK,
            alignment=1,
        ),
        "kpi_label": ParagraphStyle(
            "KPILabel",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.2,
            leading=9.5,
            textColor=SLATE_MUTED,
            alignment=1,
        ),
        "cell": ParagraphStyle(
            "TableCell",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=SLATE_DARK,
        ),
        "cell_bold": ParagraphStyle(
            "TableCellBold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10.5,
            textColor=SLATE_DARK,
        ),
    }


def _build_platform_bar_chart(platforms: List[Dict[str, Any]]) -> Drawing:
    d = Drawing(490, 145)
    d.add(Rect(0, 0, 490, 145, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.5, rx=4, ry=4))
    d.add(String(12, 128, "Unique Problems Solved by Platform", fontName="Helvetica-Bold", fontSize=9, fillColor=INDIGO_DARK))

    labels = [p["display_name"] for p in platforms]
    values = [p["unique_problems_solved"] for p in platforms]
    max_val = max(values) if values else 1
    if max_val == 0:
        d.add(String(170, 68, "No solved problems yet", fontName="Helvetica", fontSize=9, fillColor=SLATE_MUTED))
        return d

    chart = VerticalBarChart()
    chart.x = 48
    chart.y = 26
    chart.width = 415
    chart.height = 90
    chart.data = [values]
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontName = "Helvetica"
    chart.categoryAxis.labels.fontSize = 8
    chart.valueAxis.valueMin = 0
    chart.valueAxis.valueMax = max(1, int(max_val * 1.2) + 1)
    chart.valueAxis.labels.fontName = "Helvetica"
    chart.valueAxis.labels.fontSize = 7.5
    chart.barLabelFormat = "%d"
    chart.barLabels.nudge = 6
    chart.barLabels.fontName = "Helvetica-Bold"
    chart.barLabels.fontSize = 7.5
    chart.bars[0].fillColor = INDIGO
    chart.bars[0].strokeColor = INDIGO
    d.add(chart)
    return d


def _build_topics_hbar_chart(topics: List[Dict[str, Any]]) -> Drawing:
    top_items = [t for t in topics if t["topic"] != "Unclassified"][:10]
    height = max(150, 32 + len(top_items) * 18)
    d = Drawing(490, height)
    d.add(Rect(0, 0, 490, height, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.5, rx=4, ry=4))
    d.add(String(12, height - 16, "Top Algorithms / Topics by Unique Problems Solved", fontName="Helvetica-Bold", fontSize=9, fillColor=INDIGO_DARK))

    if not top_items:
        d.add(String(130, height / 2 - 4, "No classified topic metadata available yet", fontName="Helvetica", fontSize=9, fillColor=SLATE_MUTED))
        return d

    # Reverse so highest topic appears at top
    top_rev = list(reversed(top_items))
    labels = [t["topic"][:22] for t in top_rev]
    values = [t["unique_problems_solved"] for t in top_rev]
    max_val = max(values) if values else 1

    chart = HorizontalBarChart()
    chart.x = 128
    chart.y = 20
    chart.width = 335
    chart.height = height - 48
    chart.data = [values]
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontName = "Helvetica"
    chart.categoryAxis.labels.fontSize = 7.5
    chart.valueAxis.valueMin = 0
    chart.valueAxis.valueMax = max(1, int(max_val * 1.2) + 1)
    chart.valueAxis.labels.fontName = "Helvetica"
    chart.valueAxis.labels.fontSize = 7.5
    chart.barLabelFormat = "%d"
    chart.barLabels.nudge = 8
    chart.barLabels.fontName = "Helvetica-Bold"
    chart.barLabels.fontSize = 7
    chart.bars[0].fillColor = CYAN
    chart.bars[0].strokeColor = CYAN
    d.add(chart)
    return d


def _build_difficulty_bar_chart(bands: List[Dict[str, Any]]) -> Drawing:
    d = Drawing(490, 150)
    d.add(Rect(0, 0, 490, 150, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.5, rx=4, ry=4))
    d.add(String(12, 132, "Codeforces Difficulty Distribution (Unique Solved Problems)", fontName="Helvetica-Bold", fontSize=9, fillColor=INDIGO_DARK))

    labels = [b["band"].replace(" and above", "+").replace("Below ", "<") for b in bands]
    values = [b["unique_problems_solved"] for b in bands]
    max_val = max(values) if values else 0
    if max_val == 0:
        d.add(String(145, 70, "No rated Codeforces solved problems yet", fontName="Helvetica", fontSize=9, fillColor=SLATE_MUTED))
        return d

    chart = VerticalBarChart()
    chart.x = 42
    chart.y = 28
    chart.width = 430
    chart.height = 90
    chart.data = [values]
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontName = "Helvetica"
    chart.categoryAxis.labels.fontSize = 7.2
    chart.valueAxis.valueMin = 0
    chart.valueAxis.valueMax = max(1, int(max_val * 1.25) + 1)
    chart.valueAxis.labels.fontName = "Helvetica"
    chart.valueAxis.labels.fontSize = 7.5
    chart.barLabelFormat = "%d"
    chart.barLabels.nudge = 6
    chart.barLabels.fontName = "Helvetica-Bold"
    chart.barLabels.fontSize = 7.2
    chart.bars[0].fillColor = PURPLE
    chart.bars[0].strokeColor = PURPLE
    d.add(chart)
    return d


def _build_verdict_pie_chart(verdict_dist: List[Dict[str, Any]]) -> Drawing:
    d = Drawing(490, 150)
    d.add(Rect(0, 0, 490, 150, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.5, rx=4, ry=4))
    d.add(String(12, 132, "Submission Verdict Distribution", fontName="Helvetica-Bold", fontSize=9, fillColor=INDIGO_DARK))

    if not verdict_dist:
        d.add(String(175, 70, "No submissions recorded yet", fontName="Helvetica", fontSize=9, fillColor=SLATE_MUTED))
        return d

    pie = Pie()
    pie.x = 55
    pie.y = 18
    pie.width = 105
    pie.height = 105
    pie.data = [v["count"] for v in verdict_dist]
    pie.labels = None
    pie.sideLabels = False
    for idx, _ in enumerate(verdict_dist):
        pie.slices[idx].fillColor = CHART_COLORS[idx % len(CHART_COLORS)]
        pie.slices[idx].strokeColor = colors.white
        pie.slices[idx].strokeWidth = 0.8
    d.add(pie)

    # Clean legend on the right
    y_pos = 108
    for idx, v in enumerate(verdict_dist[:7]):
        col = CHART_COLORS[idx % len(CHART_COLORS)]
        d.add(Rect(205, y_pos, 9, 9, fillColor=col, strokeColor=col))
        d.add(
            String(
                220,
                y_pos + 1,
                f"{v['label']}: {v['count']} ({v['percentage']}%)",
                fontName="Helvetica",
                fontSize=8.2,
                fillColor=SLATE_DARK,
            )
        )
        y_pos -= 16
    return d


def _build_monthly_trend_chart(monthly: List[Dict[str, Any]]) -> Drawing:
    d = Drawing(490, 155)
    d.add(Rect(0, 0, 490, 155, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.5, rx=4, ry=4))
    d.add(String(12, 137, "Monthly Submission Activity Trend (Total vs Accepted)", fontName="Helvetica-Bold", fontSize=9, fillColor=INDIGO_DARK))

    if not monthly:
        d.add(String(160, 72, "No timestamped monthly activity yet", fontName="Helvetica", fontSize=9, fillColor=SLATE_MUTED))
        return d

    if len(monthly) == 1:
        chart = VerticalBarChart()
        chart.x = 120
        chart.y = 30
        chart.width = 250
        chart.height = 90
        chart.data = [[monthly[0]["total"]], [monthly[0]["accepted"]]]
        chart.categoryAxis.categoryNames = [monthly[0]["label"]]
        chart.valueAxis.valueMin = 0
        chart.valueAxis.valueMax = max(1, int(monthly[0]["total"] * 1.25) + 1)
        chart.bars[0].fillColor = INDIGO
        chart.bars[1].fillColor = EMERALD
        d.add(chart)
        return d

    tot_pts = [(i, m["total"]) for i, m in enumerate(monthly)]
    acc_pts = [(i, m["accepted"]) for i, m in enumerate(monthly)]
    max_y = max(m["total"] for m in monthly)

    lp = LinePlot()
    lp.x = 45
    lp.y = 30
    lp.width = 415
    lp.height = 88
    lp.data = [tot_pts, acc_pts]
    lp.lines[0].strokeColor = INDIGO
    lp.lines[0].strokeWidth = 2
    lp.lines[1].strokeColor = EMERALD
    lp.lines[1].strokeWidth = 2
    lp.xValueAxis.valueMin = 0
    lp.xValueAxis.valueMax = len(monthly) - 1
    lp.xValueAxis.valueSteps = list(range(len(monthly)))
    lp.xValueAxis.labelTextFormat = lambda x: (
        monthly[int(round(x))]["label"] if 0 <= int(round(x)) < len(monthly) else ""
    )
    lp.xValueAxis.labels.fontName = "Helvetica"
    lp.xValueAxis.labels.fontSize = 6.8
    lp.yValueAxis.valueMin = 0
    lp.yValueAxis.valueMax = max(1, int(max_y * 1.2) + 1)
    lp.yValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.labels.fontSize = 7.5
    d.add(lp)

    # Legend
    d.add(Rect(330, 136, 10, 4, fillColor=INDIGO, strokeColor=INDIGO))
    d.add(String(344, 135, "Total", fontName="Helvetica", fontSize=7.5, fillColor=SLATE_MED))
    d.add(Rect(385, 136, 10, 4, fillColor=EMERALD, strokeColor=EMERALD))
    d.add(String(399, 135, "Accepted", fontName="Helvetica", fontSize=7.5, fillColor=SLATE_MED))
    return d


def _std_table_style() -> TableStyle:
    return TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 8),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
            ("TOPPADDING", (0, 0), (-1, 0), 6),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, BG_LIGHT]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 1), (-1, -1), 4.5),
            ("BOTTOMPADDING", (0, 1), (-1, -1), 4.5),
        ]
    )


def generate_performance_report_pdf(report: Dict[str, Any]) -> bytes:
    """
    Generate a polished, multi-page PDF report dynamically from compute_full_analytics().
    Returns raw PDF bytes ready to stream as an HTTP download.
    """
    buffer = io.BytesIO()
    styles = _make_styles()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.72 * inch,
        bottomMargin=0.72 * inch,
        title="CodeRecall AI - Personal Coding Performance Report",
        author="CodeRecall AI",
    )

    story: List[Any] = []
    ov = report["overview"]
    plats = report["platforms"]
    topics = report["topics"]
    diff = report["difficulty"]
    act = report["activity"]
    ins = report["insights"]

    content_width = A4[0] - 1.2 * inch

    # 1. Cover / Header Banner
    connected_summary = (
        ", ".join(f"{PLATFORM_LABEL.get(p['platform'], p['platform'])} ({p['handle']})" for p in ov["connected_platforms"])
        if ov["connected_platforms"]
        else "None connected yet"
    )
    banner_table = Table(
        [
            [
                Paragraph("CodeRecall AI – Personal Coding Performance Report", styles["brand_title"]),
            ],
            [
                Paragraph(
                    f"<b>Developer:</b> {_safe_text(ov['username'])} &nbsp;&nbsp;|&nbsp;&nbsp; "
                    f"<b>Generated:</b> {_safe_text(report['generated_at'])}<br/>"
                    f"<b>Connected Platforms:</b> {_safe_text(connected_summary)}",
                    styles["brand_sub"],
                )
            ],
        ],
        colWidths=[content_width],
    )
    banner_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), SLATE_DARK),
                ("LEFTPADDING", (0, 0), (-1, -1), 16),
                ("RIGHTPADDING", (0, 0), (-1, -1), 16),
                ("TOPPADDING", (0, 0), (0, 0), 16),
                ("BOTTOMPADDING", (0, 0), (0, 0), 2),
                ("TOPPADDING", (0, 1), (0, 1), 2),
                ("BOTTOMPADDING", (0, 1), (0, 1), 14),
                ("LINEBELOW", (0, -1), (-1, -1), 3, INDIGO),
            ]
        )
    )
    story.append(banner_table)
    story.append(Spacer(1, 12))

    # Empty user fallback banner
    if not ov["has_data"]:
        story.append(Paragraph("No Synced Submissions Found", styles["section"]))
        story.append(
            Paragraph(
                "This report was generated for an account with zero synced submissions. "
                "Connect your Codeforces, LeetCode, or CodeChef profile in CodeRecall AI and sync "
                "your submission history to populate charts, statistics, and personalized insights.",
                styles["body"],
            )
        )
        doc.build(story, canvasmaker=_NumberedCanvas)
        return buffer.getvalue()

    # 2. Overall Coding Statistics (KPI Grid: 2 rows x 5 columns)
    story.append(Paragraph("1. Overall Coding Statistics", styles["section"]))
    cf_rating_str = f"{ov['codeforces_rating']}" if ov["codeforces_rating"] is not None else "N/A"
    kpi_items = [
        ("Total Submissions", str(ov["total_submissions"])),
        ("Unique Attempted", str(ov["unique_problems_attempted"])),
        ("Unique Solved", str(ov["unique_problems_solved"])),
        ("Accepted Submissions", str(ov["accepted_submissions"])),
        ("Acceptance Rate", f"{ov['acceptance_rate']}%"),
        ("Wrong Answers", str(ov["wrong_answers"])),
        ("Time Limit Exceeded", str(ov["time_limit_exceeded"])),
        ("Runtime Errors", str(ov["runtime_errors"])),
        ("Connected Platforms", str(ov["connected_platforms_count"])),
        ("CF Current Rating", cf_rating_str),
    ]
    kpi_rows = []
    for start in (0, 5):
        row = []
        for label, val in kpi_items[start : start + 5]:
            cell = [
                Paragraph(_safe_text(val), styles["kpi_val"]),
                Paragraph(_safe_text(label), styles["kpi_label"]),
            ]
            row.append(cell)
        kpi_rows.append(row)

    kpi_table = Table(kpi_rows, colWidths=[content_width / 5.0] * 5, rowHeights=[46, 46])
    kpi_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), BG_INDIGO),
                ("GRID", (0, 0), (-1, -1), 1.5, colors.white),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(kpi_table)
    story.append(
        Paragraph(
            "Unique solved problems are counted strictly per (platform, problem ID) with at least one ACCEPTED verdict. "
            "Acceptance Rate = (Accepted Submissions / Total Submissions) × 100.",
            styles["note"],
        )
    )

    # 3. Platform-wise Statistics Table + Chart
    story.append(Paragraph("2. Platform-wise Comparison", styles["section"]))
    plat_rows = [["Platform", "Handle", "Total Subs", "Attempted", "Solved", "Accepted", "Acc. Rate", "Latest Sub", "Rating"]]
    for p in plats["platforms"]:
        plat_rows.append(
            [
                p["display_name"],
                p["handle"] or "Not connected",
                str(p["total_submissions"]),
                str(p["unique_problems_attempted"]),
                str(p["unique_problems_solved"]),
                str(p["accepted_submissions"]),
                f"{p['acceptance_rate']}%",
                p["most_recent_submission_date"] or "—",
                p["platform_rating_value"] or "N/A",
            ]
        )
    plat_table = Table(
        plat_rows,
        colWidths=[70, 78, 48, 48, 40, 46, 46, 58, 66],
        repeatRows=1,
    )
    plat_table.setStyle(_std_table_style())
    story.append(plat_table)
    story.append(Paragraph(_safe_text(plats["comparison_note"]), styles["note"]))
    story.append(_build_platform_bar_chart(plats["platforms"]))
    story.append(Spacer(1, 8))

    # 4. Algorithm / Topic-wise Statistics Table + Chart
    story.append(Paragraph("3. Algorithm & Topic-wise Solved Problems", styles["section"]))
    story.append(_build_topics_hbar_chart(topics["topics"]))
    story.append(Spacer(1, 6))

    topic_rows = [["Algorithm / Topic", "Solved (Unique)", "Attempted (Unique)", "Accepted", "Total Subs", "Failed", "Acc. Rate"]]
    for t in topics["topics"]:
        topic_rows.append(
            [
                t["topic"],
                str(t["unique_problems_solved"]),
                str(t["unique_problems_attempted"]),
                str(t["accepted_submissions"]),
                str(t["total_submissions"]),
                str(t["failed_submissions"]),
                f"{t['acceptance_rate']}%",
            ]
        )
    topic_table = Table(
        topic_rows,
        colWidths=[148, 64, 72, 54, 54, 48, 60],
        repeatRows=1,
    )
    topic_table.setStyle(_std_table_style())
    story.append(topic_table)
    story.append(Paragraph(_safe_text(topics["overlap_note"]), styles["note"]))

    # 5. Difficulty-wise Analysis
    story.append(KeepTogether([
        Paragraph("4. Difficulty-wise Analysis (Codeforces)", styles["section"]),
        Paragraph(
            f"<b>Highest Solved Rating:</b> {diff['codeforces_highest_rating_solved'] or 'N/A'} &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Average Solved Rating:</b> {diff['codeforces_average_rating_solved'] or 'N/A'} &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Rated Solved:</b> {diff['codeforces_rated_solved_count']} &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Unrated Solved:</b> {diff['codeforces_unrated_solved_count']}",
            styles["body"],
        ),
        Spacer(1, 5),
        _build_difficulty_bar_chart(diff["codeforces_bands"]),
        Spacer(1, 6),
    ]))

    diff_rows = [["Codeforces Rating Band", "Unique Problems Solved", "Unique Problems Attempted"]]
    for b in diff["codeforces_bands"]:
        diff_rows.append(
            [
                b["band"],
                str(b["unique_problems_solved"]),
                str(b["unique_problems_attempted"]),
            ]
        )
    diff_table = Table(diff_rows, colWidths=[220, 140, 140], repeatRows=1)
    diff_table.setStyle(_std_table_style())
    story.append(diff_table)
    for op in diff["other_platforms"]:
        story.append(Paragraph(f"• <b>{_safe_text(op['display_name'])}:</b> {_safe_text(op['note'])}", styles["note"]))
    story.append(Paragraph(_safe_text(diff["rating_separation_note"]), styles["note"]))

    # 6. Submission Verdict Distribution & Activity Trends
    story.append(Paragraph("5. Submission Performance & Activity Trends", styles["section"]))
    story.append(_build_verdict_pie_chart(act["verdict_distribution"]))
    story.append(Spacer(1, 6))

    verdict_rows = [["Verdict", "Submissions", "Percentage"]]
    for v in act["verdict_distribution"]:
        verdict_rows.append([v["label"], str(v["count"]), f"{v['percentage']}%"])
    v_table = Table(verdict_rows, colWidths=[240, 130, 130], repeatRows=1)
    v_table.setStyle(_std_table_style())
    story.append(v_table)
    story.append(Spacer(1, 8))

    most_active_str = (
        f"{act['most_active_day']['date']} ({act['most_active_day']['weekday']}, {act['most_active_day']['count']} subs)"
        if act["most_active_day"]
        else "N/A"
    )
    story.append(
        Paragraph(
            f"<b>Active Coding Days:</b> {act['active_days_count']} &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Current Submission Streak:</b> {act['current_streak']}d &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Longest Streak:</b> {act['longest_streak']}d<br/>"
            f"<b>Most Active Day:</b> {_safe_text(most_active_str)}",
            styles["body"],
        )
    )
    story.append(Spacer(1, 6))
    story.append(_build_monthly_trend_chart(act["monthly_activity"]))
    story.append(Spacer(1, 6))

    if act["monthly_activity"]:
        m_rows = [["Month", "Total Submissions", "Accepted", "Unique Solved", "Acceptance Rate"]]
        for m in act["monthly_activity"]:
            m_rows.append(
                [
                    m["label"],
                    str(m["total"]),
                    str(m["accepted"]),
                    str(m["unique_solved"]),
                    f"{m['acceptance_rate']}%",
                ]
            )
        m_table = Table(m_rows, colWidths=[120, 100, 90, 95, 95], repeatRows=1)
        m_table.setStyle(_std_table_style())
        story.append(m_table)
        story.append(Spacer(1, 8))

    # 7. Strongest Topics & Topics Requiring Improvement
    story.append(Paragraph("6. Strongest Topics vs. Topics Requiring Improvement", styles["section"]))
    strong_txt = (
        "<br/>".join(
            f"• <b>{_safe_text(t['topic'])}</b> — {t['unique_problems_solved']} solved ({t['acceptance_rate']}% acc)"
            for t in topics["strongest_topics"]
        )
        if topics["strongest_topics"]
        else "Insufficient topic metadata available."
    )
    weak_txt = (
        "<br/>".join(
            f"• <b>{_safe_text(t['topic'])}</b> — {t['unique_problems_solved']}/{t['unique_problems_attempted']} solved ({t['failed_submissions']} failed, {t['acceptance_rate']}% acc)"
            for t in topics["improvement_topics"]
        )
        if topics["improvement_topics"]
        else "No clear weak topics identified from available tagged submissions."
    )
    sw_table = Table(
        [
            [
                Paragraph("<b>Strongest Topics</b>", styles["cell_bold"]),
                Paragraph("<b>Topics Requiring Improvement</b>", styles["cell_bold"]),
            ],
            [Paragraph(strong_txt, styles["cell"]), Paragraph(weak_txt, styles["cell"])],
        ],
        colWidths=[content_width / 2.0, content_width / 2.0],
    )
    sw_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, 0), EMERALD),
                ("BACKGROUND", (1, 0), (1, 0), AMBER),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("BACKGROUND", (0, 1), (0, 1), BG_EMERALD),
                ("BACKGROUND", (1, 1), (1, 1), BG_AMBER),
                ("GRID", (0, 0), (-1, -1), 0.6, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(sw_table)
    story.append(Spacer(1, 8))

    # 8. Personalized Performance Insights
    story.append(Paragraph("7. Personalized Performance Insights", styles["section"]))
    if ins["insights"]:
        for item in ins["insights"]:
            story.append(
                Paragraph(
                    f"<b>[{_safe_text(item['category'])}] {_safe_text(item['title'])}:</b> {_safe_text(item['detail'])}",
                    styles["body"],
                )
            )
            story.append(Spacer(1, 3))
    else:
        story.append(Paragraph(_safe_text(ins.get("insufficient_data_message") or "Insufficient data."), styles["body"]))

    # 9. Summary & Improvement Suggestions
    story.append(Paragraph("8. Summary & Improvement Suggestions", styles["section"]))
    story.append(HRFlowable(width="100%", thickness=0.6, color=BORDER, spaceAfter=6))
    for sug in ins["suggestions"]:
        story.append(Paragraph(f"→ {_safe_text(sug)}", styles["body"]))
        story.append(Spacer(1, 3))

    # 10. Personalized Algorithm Approach Analysis (if available)
    approaches_data = report.get("approaches")
    if approaches_data:
        story.append(Spacer(1, 8))
        story.append(Paragraph("9. Personalized Algorithm Approach Analysis", styles["section"]))
        story.append(HRFlowable(width="100%", thickness=0.6, color=BORDER, spaceAfter=5))
        story.append(
            Paragraph(
                f"<b>Source Code Coverage:</b> {approaches_data.get('total_solved_with_source_code', 0)} of "
                f"{approaches_data.get('total_unique_solved', 0)} unique solved problems had genuine submitted source code "
                f"available for structural analysis.",
                styles["body"],
            )
        )
        story.append(Paragraph(_safe_text(approaches_data.get("notice", "")), styles["note"]))

        habits = approaches_data.get("coding_habits") or []
        if habits:
            story.append(Paragraph("<b>Observed Coding Habits</b>", styles["cell_bold"]))
            story.append(Spacer(1, 2))
            for h in habits[:6]:
                story.append(
                    Paragraph(
                        f"• {_safe_text(h['observation'])} <i>({_safe_text(h['evidence'])})</i>",
                        styles["body"],
                    )
                )
            story.append(Spacer(1, 6))

        algos = [a for a in (approaches_data.get("algorithms") or []) if a.get("analysed_problems_count", 0) > 0]
        if algos:
            app_rows = [["Algorithm", "Most-Used Approach", "Freq / %", "Confidence", "Other Detected", "Next Technique"]]
            for a in algos:
                others = ", ".join(a.get("other_approaches") or []) or "None"
                app_rows.append(
                    [
                        Paragraph(_safe_text(a["algorithm"]), styles["cell_bold"]),
                        Paragraph(_safe_text(a["most_used_approach"] or "—"), styles["cell"]),
                        Paragraph(
                            f"{a['most_used_count']}/{a['analysed_problems_count']} ({a['most_used_percentage']}%)",
                            styles["cell"],
                        ),
                        Paragraph(_safe_text(str(a["confidence_level"]).upper()), styles["cell"]),
                        Paragraph(_safe_text(others), styles["cell"]),
                        Paragraph(_safe_text(a["suggestion"]), styles["cell"]),
                    ]
                )
            app_table = Table(
                app_rows,
                colWidths=[68, 86, 56, 52, 92, 146],
                repeatRows=1,
            )
            app_table.setStyle(_std_table_style())
            story.append(app_table)
            story.append(Spacer(1, 6))

            # Detailed per-algorithm explanation & clickable example links
            for a in algos[:10]:
                ex_links = []
                for ex in (a.get("example_submissions") or [])[:3]:
                    safe_title = _safe_text(f"{ex['problem_title']} ({ex['problem_id']})")
                    safe_url = _safe_text(ex.get("submission_url") or ex.get("problem_url") or "")
                    if safe_url.startswith("http"):
                        ex_links.append(f'<a href="{safe_url}" color="#4F46E5">{safe_title}</a> [{_safe_text(ex["confidence"])}]')
                    else:
                        ex_links.append(f"{safe_title} [{_safe_text(ex['confidence'])}]")
                examples_html = ", ".join(ex_links) if ex_links else "No linked examples"
                steps_list = a.get("typical_pattern_steps") or []
                steps_html = (
                    " &nbsp;→&nbsp; ".join(_safe_text(st) for st in steps_list[:4])
                    if steps_list
                    else ""
                )
                block = (
                    f"<b>{_safe_text(a['algorithm'])}</b> — <i>{_safe_text(a['explanation'])}</i><br/>"
                    + (f"<b>Typical pattern:</b> {steps_html}<br/>" if steps_html else "")
                    + f"<b>Examples:</b> {examples_html}"
                )
                story.append(Paragraph(block, styles["body"]))
                story.append(Spacer(1, 4))
        else:
            story.append(
                Paragraph(
                    "No accepted submissions with genuine source code are currently available for "
                    "per-algorithm structural approach detection. Attach or sync source code to populate this section.",
                    styles["body"],
                )
            )

        insuff = approaches_data.get("insufficient_evidence_algorithms") or []
        if insuff:
            story.append(Spacer(1, 3))
            story.append(
                Paragraph(
                    f"<b>Algorithms with insufficient source-code evidence:</b> {_safe_text(', '.join(insuff[:12]))}.",
                    styles["note"],
                )
            )

    # 11. R2 Topic Mastery Breakdown (4-factor weighted model)
    tm_data = report.get("topic_mastery")
    if tm_data and tm_data.get("topics"):
        story.append(Spacer(1, 8))
        story.append(Paragraph("10. Topic Mastery Breakdown (R2)", styles["section"]))
        story.append(HRFlowable(width="100%", thickness=0.6, color=BORDER, spaceAfter=5))
        story.append(
            Paragraph(
                f"<b>Formula ({_safe_text(tm_data.get('formula_version', 'r2-v1.0'))}):</b> "
                f"{_safe_text(tm_data.get('formula_description', ''))}",
                styles["note"],
            )
        )
        tm_rows = [["Tag / Topic", "Mastery", "Level", "Acc (35%)", "Eff (25%)", "Diff (20%)", "Rec (20%)", "Solved/Tot", "Conf."]]
        for t in tm_data["topics"][:25]:
            diff_str = f"{t['difficulty_score']}" + ("" if t.get("difficulty_available") else "*")
            tm_rows.append(
                [
                    Paragraph(_safe_text(t["display_name"]), styles["cell_bold"]),
                    f"{t['mastery_score']}",
                    t["mastery_level"],
                    f"{t['acceptance_score']}",
                    f"{t['attempts_efficiency_score']}",
                    diff_str,
                    f"{t['recency_score']}",
                    f"{t['accepted_problems']}/{t['unique_problems']}",
                    t["confidence_level"],
                ]
            )
        tm_table = Table(
            tm_rows,
            colWidths=[106, 46, 56, 48, 46, 48, 48, 54, 48],
            repeatRows=1,
        )
        tm_table.setStyle(_std_table_style())
        story.append(tm_table)
        story.append(
            Paragraph(
                "* Fallback neutral difficulty score (50.0) used where difficulty metadata was unavailable.",
                styles["note"],
            )
        )

    doc.build(story, canvasmaker=_NumberedCanvas)
    return buffer.getvalue()


PLATFORM_LABEL = {
    "codeforces": "Codeforces",
    "leetcode": "LeetCode",
    "codechef": "CodeChef",
}
