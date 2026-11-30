import os
from io import BytesIO
from itertools import groupby
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle

TEAL = HexColor("#1A4243")
INK = HexColor("#1D2F33")
MUTED = HexColor("#4D6163")
PAPER = HexColor("#F1F5F4")
LINE = HexColor("#C6D3D1")
APRICOT = HexColor("#E3A075")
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
    return f"INR {paise // 100:,}.{paise % 100:02d}"


def clock(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def human(text):
    return text.replace("_", " ")


def render_summary(snapshot):
    fonts = report_fonts()
    font = fonts[0]
    output = BytesIO()
    styles = {
        "title": ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=24, leading=30, textColor=TEAL),
        "label": ParagraphStyle("label", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=MUTED),
        "heading": ParagraphStyle("heading", fontName="Helvetica-Bold", fontSize=12, leading=15,
                                  textColor=TEAL, spaceBefore=11, spaceAfter=5, keepWithNext=True),
        "body": ParagraphStyle("body", fontName=font, fontSize=9.6, leading=13, textColor=INK,
                               shaping=font != "Helvetica"),
        "header": ParagraphStyle("header", fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=white),
    }

    def paragraph(value, style="body"):
        text = str(value) if value is not None else "Not recorded"
        markup = body_markup(text, fonts) if style == "body" else escape(text)
        return Paragraph(markup.replace("\n", "<br/>"), styles[style])

    def table(headers, rows, widths, empty="No records for this report."):
        if not rows:
            return paragraph(empty)
        cells = [[paragraph(header, "header") for header in headers]]
        cells += [[paragraph(value) for value in row] for row in rows]
        return LongTable(cells, colWidths=widths, repeatRows=1, style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), TEAL),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [white, PAPER]),
            ("LINEBELOW", (0, 1), (-1, -1), 0.35, LINE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))

    def section(title, block):
        story.extend([paragraph(title, "heading"), block])

    project = snapshot.get("project", {})
    day = snapshot["day"]
    report_id = snapshot.get("report_id", "")
    diary = snapshot.get("site_diary", {})
    crew = snapshot.get("worker_attendance", {})
    fleet = snapshot.get("equipment", [])
    finance = snapshot.get("financials", {})
    materials = snapshot.get("materials", {})
    project_status = snapshot.get("project_status")
    story = [
        paragraph("DAILY CONSTRUCTION RECORD", "label"), Spacer(1, 5),
        paragraph("Daily site report", "title"), Spacer(1, 7),
        table(["PROJECT", "SITE", "REPORT DATE", "REPORT REF."],
              [(project.get("name"), project.get("site"), day, report_id[:8] or None)],
              [150, 137, 104, 108]),
        Spacer(1, 7),
        table(["AM WEATHER", "PM WEATHER", "WORKERS CHECKED IN", "APPROVED LABOR HOURS"],
              [(diary.get("weather_am"), diary.get("weather_pm"), crew.get("workers_checked_in"),
                f"{crew['approved_shift_minutes']/60:.2f}" if crew else None)], [119, 119, 125, 136]),
    ]
    if project_status and project_status != "active":
        story.extend([Spacer(1, 5), paragraph(f"Project status at confirmation: {human(project_status)}")])
    notes = []
    if diary.get("executive_summary"):
        notes.append(("Summary", diary["executive_summary"]))
    for label, key in (("Work done", "work_performed"), ("Items used", "resources_used"),
                       ("Observation", "observations"), ("Delay", "delays"), ("Safety", "safety_observations"),
                       ("Change", "change_notes")):
        notes.extend((label, note) for note in diary.get(key, []))
    section("Contractor diary", table(["TYPE", "DICTATED OBSERVATION"], notes, [78, 421],
                                     "See additional site notes below." if diary.get("dictated_notes")
                                     else "No dictated notes were included."))
    if diary.get("dictated_notes"):
        section("Additional site notes", paragraph(diary["dictated_notes"]))
    section("Verified work and quantities", table(["ACTIVITY", "QUANTITY", "UNIT", "EVIDENCE"],
            [(work.get("work", "Verified work"), f"{work['quantity']:g}", work["unit"], work["evidence"])
             for work in snapshot["verified_work"]], [191, 68, 61, 179]))
    machines = []
    for asset in fleet:
        status = human(asset["availability"]).capitalize()
        restrictions = [reason for reason in asset["readiness_blocks"] if reason.casefold() != status.casefold()]
        if restrictions:
            status += "\n" + "; ".join(restrictions)
        if asset["expected_restoration"]:
            status += f"\nExpected restoration {asset['expected_restoration']} (estimate)"
        inspection = asset["inspection"]
        verification = (f"Last: {inspection['result']} / {inspection['certificate']}"
                        if inspection else "No inspection")
        if asset["open_faults"]:
            verification += "\nPending faults: " + str(len(asset["open_faults"]))
        machines.append((f"{asset['name']} ({asset['tag']})", status,
                         f"{asset['operating_minutes']/60:.1f} / {asset['downtime_minutes']/60:.1f}", verification))
    machines.extend((name, human(status) + " (legacy record)", "Not recorded", "No registered asset")
                    for name, status in snapshot.get("equipment_at_report_request", {}).items())
    section("Equipment availability and readiness", table(["ASSET", "STATUS / RESTRICTIONS", "RUN / DOWN (H)", "INSPECTION"],
            machines, [127, 183, 83, 106]))

    movement = [(r["sku"].upper(), f"{r['direction'].title()} {r['quantity']}", r["evidence"])
                for r in materials.get("movement", [])]
    movement.extend((sku.upper(), f"Consumed {qty}", row["work"])
                    for row in materials.get("consumed_by_verified_activities", []) for sku, qty in row["materials"].items())
    movement.extend((row["item"], f"Arrival recorded; order: {row['ordered_quantity']} {row['unit']}", row["evidence"])
                    for row in materials.get("arrivals", []))
    section("Materials and deliveries", table(["MATERIAL / SPECIFICATION", "MOVEMENT", "EVIDENCE"],
                                               movement, [160, 150, 189]))
    section("Financial position", table(["PROJECT BUDGET", "RECORDED AND COMMITTED", "EQUIPMENT OPERATING COST"],
            [(money(project.get("budget_paise")), money(snapshot.get("committed_paise_at_report_request")),
              money(finance.get("equipment_operating_paise_for_day")))], [146, 176, 177]))
    if adaptive := snapshot.get("adaptive"):
        forecast = adaptive["forecast"]
        story.extend([PageBreak(), paragraph("SHIFT PLANNING", "label"),
                      paragraph("Equipment and schedule outlook", "title"),
                      paragraph(f"Planning date {adaptive['day']}. Confirm any proposed allocation in SonicAI.")])
        section("Proposed work", table(["ACTIVITY", "START", "END"],
                [(task["title"], clock(task["start_minute"]), clock(task["end_minute"]))
                 for task in adaptive["proposed"]], [327, 86, 86], "No new allocation proposed for this shift."))

        def blockers(task):
            blocks = task["blocks"]
            result = [reason for reasons in blocks["equipment"].values() for reason in reasons]
            if blocks["qualified_operator_required"]:
                result.append("Qualified operator required")
            if blocks["workers_unavailable"]:
                result.append("Assigned crew is unavailable")
            if blocks["predecessors_unverified"]:
                result.append("Predecessor work awaits verification")
            result.extend(f"{sku.upper()} short by {qty}" for sku, qty in blocks["material_shortfall"].items())
            return "; ".join(dict.fromkeys(result)) or "Allocation date or recorded operator needs review"

        exceptions = [(task["title"], blockers(task)) for task in adaptive["blocked"]]
        exceptions += [(task["title"], task["reason"]) for task in adaptive["deferred"]]
        exceptions += [(task["title"], "Existing allocation: " + blockers(task)) for task in adaptive["committed"]
                       if task["requires_review"]]
        section("Blocked work and exceptions", table(["ACTIVITY", "REVIEW REASON"], exceptions, [200, 299]))
        section("Shift forecast and estimated rental", table(["SCHEDULE RISK", "SHIFT CAPACITY", "PROPOSED RENTAL"],
                [(human(forecast["schedule_risk"]).title(), forecast["shift_capacity_estimate"],
                  money(adaptive["proposed_equipment_rental_paise"]))], [179, 151, 169]))
        story.append(Spacer(1, 6))
        story.append(paragraph(f"Conditional completion date {forecast['completion_date']}." if forecast["completion_date"]
                               else "A completion date could not be estimated from the assessed shift."))
        critical = forecast.get("critical_path_minimum_work_minutes")
        if critical:
            story.append(paragraph(f"Longest remaining dependency chain: {critical} activity minutes before resource delays."))
        shifts = adaptive.get("material_demand_delayed_by_equipment", {})
        section("Material demand tied to equipment delays", table(["MATERIAL / SPECIFICATION", "DEFERRED DEMAND"],
                [(material.upper(), quantity) for material, quantity in sorted(shifts.items())],
                [339, 160], "No material demand linked to equipment-blocked activities in this scenario."))
    story.append(KeepTogether([
        paragraph("Contractor confirmation", "heading"),
        paragraph(f"Recorded {snapshot.get('confirmed_at') or 'at report submission'}"),
        paragraph(f"Authenticated account reference {snapshot.get('confirmed_by', 'unavailable')}"),
    ]))
    doc = SimpleDocTemplate(output, pagesize=A4, topMargin=47, bottomMargin=51, leftMargin=42, rightMargin=42,
                            title="SonicAI Daily Site Report", author="SonicAI")

    def page_furniture(canvas, document):
        width, height = A4
        canvas.setFillColor(TEAL)
        canvas.rect(0, height - 10, width, 10, fill=1, stroke=0)
        canvas.setFillColor(APRICOT)
        canvas.rect(42, height - 10, 104, 10, fill=1, stroke=0)
        canvas.setFont("Helvetica-Bold", 9)
        canvas.setFillColor(TEAL)
        canvas.drawString(42, height - 29, "SonicAI")
        canvas.setStrokeColor(LINE)
        canvas.line(42, 38, width - 42, 38)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(42, 23, f"Daily site report  /  {day}")
        canvas.drawRightString(width - 42, 23, f"Page {document.page}")

    with FONT_LOCK:
        doc.build(story, onFirstPage=page_furniture, onLaterPages=page_furniture)
    return output.getvalue()
