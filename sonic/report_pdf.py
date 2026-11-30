import os
from datetime import date, datetime
from io import BytesIO
from itertools import groupby
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import CondPageBreak, KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = HexColor("#2B211C")
MUTED = HexColor("#62554B")
PAPER = HexColor("#F7F3EC")
LINE = HexColor("#DDD2C5")
ACCENT = HexColor("#A23125")
HOLD = HexColor("#F8E8E3")
MARGIN = 39
CONTENT_WIDTH = A4[0] - 2 * (MARGIN + 6)
SITE_ZONE = ZoneInfo("Asia/Kolkata")
FONT_LOCK = Lock()
NOTO_DIR = Path("/usr/share/fonts/truetype/noto")
NOTO_FAMILY = ("NotoSans", "NotoSansDevanagari", "NotoSansKannada", "NotoSansTamil", "NotoSansTelugu")


class ReportFontUnavailable(Exception):
    pass


def report_fonts():
    configured = os.getenv("SONIC_REPORT_FONT")
    location = Path(configured) if configured else Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/Nirmala.ttc"
    with FONT_LOCK:
        if location.is_file():
            if "SonicBody" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("SonicBody", str(location), shapable=True))
            return ("SonicBody",)
        if not configured:
            fonts = []
            for name in NOTO_FAMILY:
                path = NOTO_DIR / f"{name}-Regular.ttf"
                if path.is_file():
                    if name not in pdfmetrics.getRegisteredFontNames():
                        pdfmetrics.registerFont(TTFont(name, str(path), shapable=True))
                    fonts.append(name)
            if fonts:
                return tuple(fonts)
    return ("Helvetica",)


def body_markup(text, fonts):
    if fonts == ("Helvetica",):
        if any(ord(letter) > 255 for letter in text):
            raise ReportFontUnavailable("Configure SONIC_REPORT_FONT for multilingual PDF text")
        return escape(text)

    available = [(name, pdfmetrics.getFont(name).face.charWidths) for name in fonts]
    current = fonts[0]
    styled = []
    for letter in text:
        if not letter.isspace() and letter not in "\u200c\u200d":
            current = next((name for name, glyphs in available if ord(letter) in glyphs), None)
            if current is None:
                raise ReportFontUnavailable("The report fonts do not cover all characters in the report")
        styled.append((current, letter))
    return "".join(f'<font name="{name}">{escape("".join(letter for _, letter in run))}</font>'
                   for name, run in groupby(styled, key=lambda item: item[0]))


def money(paise):
    if paise is None:
        return "Not recorded"
    rupees, cents = divmod(abs(paise), 100)
    digits = str(rupees)
    tail, head = digits[-3:], digits[:-3]
    while head:
        tail = f"{head[-2:]},{tail}"
        head = head[:-2]
    sign = "-" if paise < 0 else ""
    return f"INR {sign}{tail}.{cents:02d}"


def clock(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def human(text):
    return text.replace("_", " ")


def render_summary(snapshot):
    fonts = report_fonts()
    font = fonts[0]
    output = BytesIO()
    styles = {
        "title": ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=29, leading=32, textColor=INK),
        "section": ParagraphStyle("section", fontName="Helvetica-Bold", fontSize=11, leading=14,
                                  textColor=INK, spaceBefore=9, spaceAfter=4, keepWithNext=True),
        "label": ParagraphStyle("label", fontName="Helvetica-Bold", fontSize=7.5, leading=10, textColor=MUTED),
        "header": ParagraphStyle("header", fontName="Helvetica-Bold", fontSize=7.5, leading=10, textColor=white),
        "body": ParagraphStyle("body", fontName=font, fontSize=9, leading=12, textColor=INK,
                               shaping=font != "Helvetica"),
        "muted": ParagraphStyle("muted", fontName=font, fontSize=8, leading=11, textColor=MUTED,
                                shaping=font != "Helvetica"),
        "hold": ParagraphStyle("hold", fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=ACCENT),
    }
    styles["caption"] = ParagraphStyle("caption", parent=styles["muted"], spaceAfter=4, keepWithNext=True)

    def paragraph(value, style="body"):
        text = str(value) if value is not None else "Not recorded"
        markup = body_markup(text, fonts) if style in ("body", "muted", "caption") else escape(text)
        return Paragraph(markup.replace("\n", "<br/>"), styles[style])

    def data_table(headers, rows, widths, empty="No entries recorded for this report."):
        if not rows:
            return paragraph(empty, "muted")
        cells = [[paragraph(header, "header") for header in headers]]
        cells.extend([paragraph(value) if not isinstance(value, list) else value
                      for value in row] for row in rows)
        return LongTable(cells, colWidths=widths, repeatRows=1, splitInRow=1, style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INK),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [white, PAPER]),
            ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))

    def fields(entries, widths):
        cells = [[(paragraph(label, "label"), Spacer(1, 3), paragraph(value)) for label, value in entries]]
        return Table(cells, colWidths=widths, style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), PAPER),
            ("BOX", (0, 0), (-1, 0), 0.5, LINE),
            ("INNERGRID", (0, 0), (-1, 0), 0.5, LINE),
            ("VALIGN", (0, 0), (-1, 0), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, 0), 9),
            ("RIGHTPADDING", (0, 0), (-1, 0), 9),
            ("TOPPADDING", (0, 0), (-1, 0), 7),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 7),
        ]))

    def section(title, block, caption=None):
        story.append(paragraph(title, "section"))
        if caption:
            story.append(paragraph(caption, "caption"))
        story.append(block)

    project = snapshot.get("project", {})
    day = date.fromisoformat(snapshot["day"])
    report_id = snapshot.get("report_id")
    reference = f"DSR-{day:%Y%m%d}-{report_id[:8].upper()}" if report_id else "Reference unavailable"
    diary = snapshot.get("site_diary", {})
    crew = snapshot.get("worker_attendance", {})
    finance = snapshot.get("financials", {})
    materials = snapshot.get("materials", {})
    project_status = snapshot.get("project_status")
    story = [
        paragraph("CONSTRUCTION FIELD RECORD", "label"), Spacer(1, 4),
        paragraph("Daily site report", "title"), Spacer(1, 9),
        fields([("PROJECT", project.get("name")), ("SITE / LOCATION", project.get("site")),
                ("REPORT DATE / IST", f"{day:%A, %d %b %Y}")], [168, 173, CONTENT_WIDTH - 341]),
        Spacer(1, 6),
        fields([("AM WEATHER", diary.get("weather_am")), ("PM WEATHER", diary.get("weather_pm")),
                ("CREW CHECKED IN", crew.get("workers_checked_in")), ("SHIFTS APPROVED", crew.get("approved_shifts")),
                ("APPROVED HRS", f"{crew['approved_shift_minutes'] / 60:.2f}" if crew else None)],
               [CONTENT_WIDTH / 5] * 5),
    ]
    if project_status and project_status != "active":
        story.extend([Spacer(1, 4), paragraph(f"Project status at confirmation: {human(project_status)}", "muted")])

    notes = []
    if diary.get("executive_summary"):
        notes.append(("Summary", diary["executive_summary"]))
    for label, key in (("Work performed", "work_performed"), ("Materials & tools", "resources_used"),
                       ("Site observation", "observations"), ("Delay / disruption", "delays"),
                       ("Safety", "safety_observations"), ("Change", "change_notes")):
        notes.extend((label, note) for note in diary.get(key, []))
    if diary.get("dictated_notes"):
        notes.append(("Additional notes", diary["dictated_notes"]))
    section("01   Contractor diary", data_table(
        ["ENTRY TYPE", "CONTRACTOR'S ACCOUNT"], notes, [112, CONTENT_WIDTH - 112],
        "No diary entries submitted."))

    section("02   Verified work and quantities", data_table(
        ["ACTIVITY / LOCATION", "QUANTITY", "UNIT", "EVIDENCE REFERENCE"],
        [(work.get("work", "Verified work"), f"{work['quantity']:g}", work["unit"], work["evidence"])
         for work in snapshot["verified_work"]], [221, 70, 56, CONTENT_WIDTH - 347]))

    machines, hold_rows = [], []
    for asset in sorted(snapshot.get("equipment", []), key=lambda item: (not item["readiness_blocks"], item["tag"])):
        availability = human(asset["availability"]).capitalize()
        restrictions = [reason for reason in asset["readiness_blocks"] if reason.casefold() != availability.casefold()]
        is_on_hold = any(fault["safety_defect"] for fault in asset["open_faults"])
        if is_on_hold:
            hold_rows.append(len(machines) + 1)
            state = [paragraph("Safety hold", "hold"), paragraph(f"Recorded status: {availability}", "muted")]
        else:
            state = [paragraph(availability)]
        state.extend(paragraph(reason.capitalize(), "muted") for reason in restrictions)
        if asset["expected_restoration"]:
            state.append(paragraph(f"Estimated return: {asset['expected_restoration']}", "muted"))
        inspection = asset["inspection"]
        verification = [paragraph(f"{inspection['certificate']} / {inspection['result'].title()}"
                                  if inspection else "No inspection recorded")]
        if asset["open_faults"]:
            verification.append(paragraph(f"Open faults: {len(asset['open_faults'])}", "muted"))
        if evidence := asset.get("status_evidence"):
            verification.append(paragraph(evidence, "muted"))
        description = [paragraph(f"{asset['tag']}  /  {asset['name']}")]
        asset_details = " / ".join(filter(None, (asset.get("capacity"), asset.get("ownership"))))
        if asset_details:
            description.append(paragraph(asset_details, "muted"))
        machines.append((description, state, f"{asset['operating_minutes'] / 60:.1f} / "
                         f"{asset['downtime_minutes'] / 60:.1f}", verification))
    machines.extend((name, human(status).capitalize() + " (legacy record)", "Not recorded", "No registered asset")
                    for name, status in snapshot.get("equipment_at_report_request", {}).items())
    plant_table = data_table(["ASSET", "AVAILABILITY & RESTRICTIONS", "RUN / DOWN (H)", "INSPECTION / RECORD"],
                             machines, [116, 170, 88, CONTENT_WIDTH - 374])
    for index in hold_rows:
        plant_table.setStyle(TableStyle([("BACKGROUND", (1, index), (1, index), HOLD)]))
    section("03   Plant and equipment log", plant_table,
            "Readiness reflects recorded site restrictions. Operator availability is checked when scheduling.")

    movement = [(row["sku"].upper(), human(row["direction"]).title(), row["quantity"], row["evidence"])
                for row in materials.get("movement", [])]
    movement.extend((sku.upper(), "Verified use", qty, row["work"])
                    for row in materials.get("consumed_by_verified_activities", []) for sku, qty in row["materials"].items())
    movement.extend((row["item"], "Arrival logged", f"{row['ordered_quantity']} {row['unit']} ordered", row["evidence"])
                    for row in materials.get("arrivals", []))
    section("04   Materials and deliveries", data_table(
        ["MATERIAL / SPECIFICATION", "MOVEMENT", "QUANTITY", "EVIDENCE REFERENCE"],
        movement, [157, 100, 100, CONTENT_WIDTH - 357]))

    section("05   Cost position", fields([
        ("PROJECT BUDGET", money(project.get("budget_paise"))),
        ("RECORDED & COMMITTED", money(snapshot.get("committed_paise_at_report_request"))),
        ("EQUIPMENT COST FOR DAY", money(finance.get("equipment_operating_paise_for_day"))),
    ], [CONTENT_WIDTH / 3] * 3))

    confirmation = snapshot.get("confirmed_at")
    recorded = datetime.fromisoformat(confirmation).astimezone(SITE_ZONE) if confirmation else None
    account = snapshot.get("confirmed_by")
    confirmer = snapshot.get("confirmed_by_name") or ("Contractor account" if account else "Not recorded")
    confirmation_line = f"{confirmer}   /   {recorded:%d %b %Y at %H:%M} IST" if recorded else confirmer
    story.append(KeepTogether([
        paragraph("06   Contractor confirmation", "section"),
        paragraph(confirmation_line),
        paragraph(f"Authenticated account ID: {account}" if account else "Account ID not recorded.", "muted"),
    ]))

    if adaptive := snapshot.get("adaptive"):
        forecast = adaptive["forecast"]
        planning_day = date.fromisoformat(adaptive["day"])
        story.extend([CondPageBreak(225), Spacer(1, 10), paragraph("PLANNING APPENDIX", "label"), Spacer(1, 4),
                      paragraph("Equipment and schedule outlook", "title"), Spacer(1, 7),
                      paragraph(f"Planning date: {planning_day:%A, %d %b %Y}. Confirm any proposed allocation in SonicAI.")])
        section("Proposed work sequence", data_table(
            ["ACTIVITY", "START / IST", "FINISH / IST"],
            [(task["title"], clock(task["start_minute"]), clock(task["end_minute"]))
             for task in adaptive["proposed"]], [CONTENT_WIDTH - 180, 90, 90],
            "No new allocation proposed for this shift."))

        def blockers(task):
            blocks = task["blocks"]
            result = [reason.capitalize() for reasons in blocks["equipment"].values() for reason in reasons]
            if blocks["qualified_operator_required"]:
                result.append("Qualified operator required")
            if blocks["workers_unavailable"]:
                result.append("Assigned crew is unavailable")
            if blocks["predecessors_unverified"]:
                result.append("Predecessor work awaits verification")
            result.extend(f"{sku.upper()} short by {qty}" for sku, qty in blocks["material_shortfall"].items())
            return "\n".join(dict.fromkeys(result)) or "Allocation date or recorded operator needs review"

        exceptions = [(task["title"], blockers(task)) for task in adaptive["blocked"]]
        exceptions.extend((task["title"], task["reason"]) for task in adaptive["deferred"])
        exceptions.extend((task["title"], "Existing allocation\n" + blockers(task)) for task in adaptive["committed"]
                          if task["requires_review"])
        section("Blocked work and exceptions", data_table(
            ["ACTIVITY", "REVIEW REASON"], exceptions, [202, CONTENT_WIDTH - 202]))
        section("Shift forecast", fields([
            ("SCHEDULE RISK", human(forecast["schedule_risk"]).title()),
            ("SHIFT CAPACITY / ACTIVITIES", forecast["shift_capacity_estimate"]),
            ("PROPOSED EQUIPMENT RENTAL", money(adaptive["proposed_equipment_rental_paise"])),
        ], [CONTENT_WIDTH / 3] * 3))
        story.append(Spacer(1, 6))
        completion = forecast["completion_date"]
        story.append(paragraph(f"Conditional completion date: {date.fromisoformat(completion):%d %b %Y}." if completion
                               else "A completion date could not be estimated from the assessed shift.", "muted"))
        if critical := forecast.get("critical_path_minimum_work_minutes"):
            story.append(paragraph(f"Longest remaining dependency chain: {critical} activity minutes before resource delays.",
                                   "muted"))
        shifts = adaptive.get("material_demand_delayed_by_equipment", {})
        section("Material demand deferred by equipment", data_table(
            ["MATERIAL / SPECIFICATION", "DEFERRED QUANTITY"],
            [(material.upper(), quantity) for material, quantity in sorted(shifts.items())],
            [CONTENT_WIDTH - 170, 170], "No demand deferred by equipment restrictions in this scenario."))

    doc = SimpleDocTemplate(output, pagesize=A4, topMargin=53, bottomMargin=47, leftMargin=MARGIN, rightMargin=MARGIN,
                            title=f"Daily Site Report | {reference}", author="SonicAI",
                            subject="Construction field record and shift outlook")

    def page_furniture(canvas, document):
        width, height = A4
        left = MARGIN + 6
        right = width - left
        canvas.setFillColor(ACCENT)
        canvas.roundRect(left, height - 36, 15, 15, 3, fill=1, stroke=0)
        canvas.setFillColor(white)
        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawCentredString(left + 7.5, height - 31.5, "S")
        canvas.setFillColor(INK)
        canvas.drawString(left + 22, height - 32, "SonicAI")
        canvas.setFont("Helvetica-Bold", 8)
        canvas.drawRightString(right, height - 32, reference)
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.line(left, height - 44, right, height - 44)
        canvas.line(left, 36, right, 36)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(left, 23, f"Daily site report  /  {day:%d %b %Y}")
        canvas.drawRightString(right, 23, f"Page {document.page}")

    with FONT_LOCK:
        doc.build(story, onFirstPage=page_furniture, onLaterPages=page_furniture)
    return output.getvalue()
