from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, select
from sqlalchemy.exc import OperationalError

from . import contracts as c, wispr
from .db import (
    Member, Project, ProjectDocument, Report, Session, ShiftLocation, StaffingCall, StaffingInterest,
    User, UserDetails, WorkerListing, create_user, now, token_digest,
)
from .operations import (
    LOCATION_TTL, SITE_ZONE, SKILLS, active_shift, authorize, events, execute, fail, serialize, spent,
    visible_event, project_status, open_lunch, spending_breakdown,
)
from .voice import (
    AUDIO_TYPES, LANGUAGE_NAMES, PRESENT_PHRASES, choose_question_route, emergency_voice, interpret, local_question,
    microphone_provider,
    normalized_phrase, report_diary, screens, spoken_rupees, synthesize, transcribe, voice_text, wispr_report_intent,
)
from .question_answers import money_for_answer, reply as question_reply
from .report_pdf import ReportFontUnavailable, render_summary
from .voice_routing import equipment_schedule_review, semantic_question
from .voice_knowledge import match_question, normalize_question, question_allowed
from .workforce import meal_preference, meal_status, overtime_status
from .equipment import equipment_state, site_day
from .first_aid import PHOTO_LIMIT, PHOTO_TYPES, photo_prompt, photo_provider
from .pricing import active_rates, meal_commitment
from .scheduling import active_allocations, activity_readiness, inventory, qualification_index, recommend, roster, verified_activities

app = FastAPI(title="SonicAI", version="0.1.0")
bearer = HTTPBearer(auto_error=False)
app.mount("/app", StaticFiles(directory=Path(__file__).resolve().parent.parent / "frontend", html=True,
                              check_dir=False), name="workspace")


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/app/")


def database():
    with Session() as db:
        yield db


DB = Annotated[Session.class_, Depends(database)]


def lock_sqlite_writer(db: DB):
    if db.get_bind().dialect.name != "sqlite":
        return
    # Route dependencies run before authentication reads. SQLite needs a write
    # transaction before reading state that the command will validate and update.
    try:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    except OperationalError as exc:
        code = getattr(exc.orig, "sqlite_errorcode", 0)
        if code & 0xff in {SQLITE_BUSY, SQLITE_LOCKED}:
            raise HTTPException(503, "The workspace is busy. Retry this action.",
                                headers={"Retry-After": "1"}) from exc
        raise


def authenticated(db: DB, credential: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if credential:
        actor = db.scalar(select(User).where(User.token_hash == token_digest(credential.credentials)))
        if actor:
            return actor
    fail(401, "Valid bearer token required")


Actor = Annotated[User, Depends(authenticated)]


@app.get(wispr.API_PATH)
async def wispr_status(request: Request, response: Response, actor: Actor):
    response.headers.update(wispr.NO_STORE)
    _, session = wispr.own_session(request, actor.id)
    return {"enabled": bool(wispr.callback_url(request)), "connected": isinstance(session, wispr.Connection)}


@app.post(wispr.API_PATH + "/connect")
async def wispr_connect(request: Request, response: Response, actor: Actor):
    key, secure, url = await wispr.start(request, actor.id)
    response.headers.update(wispr.NO_STORE)
    response.set_cookie(wispr.COOKIE, key, max_age=wispr.SESSION_TTL, path=wispr.API_PATH,
                        secure=secure, httponly=True, samesite="lax")
    return {"authorization_url": url}


@app.get(wispr.CALLBACK_PATH, include_in_schema=False)
async def wispr_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    return await wispr.complete(request, state, code, error)


@app.post(wispr.API_PATH + "/meetings/search")
async def wispr_meeting_search(body: c.WisprMeetingSearch, request: Request, response: Response, actor: Actor):
    response.headers.update(wispr.NO_STORE)
    return await wispr.search(request, actor.id, body.query)


@app.post(wispr.API_PATH + "/projects/{project_id}/report-draft")
async def wispr_report_draft(project_id: UUID, body: c.WisprReportSource, request: Request,
                             response: Response, actor: Actor, db: DB):
    if actor.role != "contractor":
        fail(403, "Only contractors can draft reports from Wispr Flow.")
    authorize(db, actor, str(project_id))
    transcript, start = await wispr.read_transcript(request, actor.id, body.meeting_id)
    day = datetime.now(SITE_ZONE).date()
    if isinstance(start, str):
        try:
            timestamp = datetime.fromisoformat(start)
            if timestamp.tzinfo:
                day = timestamp.astimezone(SITE_ZONE).date()
        except ValueError:
            pass
    response.headers.update(wispr.NO_STORE)
    return {"draft": report_diary(transcript[:4000].strip(), day), "partial": len(transcript) > 4000}


@app.delete(wispr.API_PATH)
async def wispr_disconnect(request: Request, response: Response, actor: Actor):
    revoked = await wispr.disconnect(request, actor.id)
    response.headers.update(wispr.NO_STORE)
    response.delete_cookie(wispr.COOKIE, path=wispr.API_PATH)
    return {"revoked": revoked}


def profile(actor, db):
    details = db.get(UserDetails, actor.id)
    provider = microphone_provider()
    return {"id": actor.id, "name": actor.name, "role": actor.role, "language": actor.language,
            "trade": details.trade if details else None, "region": details.region if details else None,
            "directory_listed": db.get(WorkerListing, actor.id) is not None if actor.role == "worker" else False,
            "microphone_transcription": bool(provider), "microphone_provider": provider,
            "first_aid_photo_review": bool(photo_provider()),
            "screens": screens(actor.role, actor.language)}


def project_data(project):
    return {"id": project.id, "name": project.name, "site": project.site}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/languages")
def languages():
    return LANGUAGE_NAMES


@app.post("/onboarding/language")
def onboarding_language(transcript: c.Transcript):
    spoken = transcript.text.strip().casefold().rstrip(".!?।")
    names = ("english", "hindi", "kannada", "tamil", "telugu")
    for (language, label), name in zip(LANGUAGE_NAMES.items(), names, strict=True):
        if spoken in {label.casefold(), language.casefold(), name, f"use {name}"}:
            return {"language": language, "label": label}
    fail(422, "Choose a supported language")


@app.get("/me")
def me(actor: Actor, db: DB):
    return profile(actor, db)


@app.get("/commands")
def command_catalog(actor: Actor):
    return {kind: {"screen": skill.screen, "schema": skill.schema.model_json_schema()}
            for kind, skill in SKILLS.items() if skill.role == actor.role}


@app.patch("/me")
def change_profile(body: c.ProfileUpdate, actor: Actor, db: DB):
    values = body.model_dump(exclude_unset=True)
    for key in ("name", "language"):
        if values.get(key) is not None:
            setattr(actor, key, values[key])
    if {"trade", "region"} & values.keys():
        details = db.get(UserDetails, actor.id)
        if details is None:
            details = UserDetails(user=actor.id)
            db.add(details)
        for key in ("trade", "region"):
            if key in values:
                setattr(details, key, values[key])
    db.commit()
    return profile(actor, db)


@app.post("/onboarding/worker", status_code=201)
def register_worker(body: c.ProfileRegistration, db: DB):
    user, token = create_user(db, body.name, "worker", body.language)
    db.add(UserDetails(user=user.id, trade=body.trade, region=body.region))
    db.commit()
    return {"profile": profile(user, db), "token": token}


@app.post("/voice/interpret", response_model=c.VoiceResult)
def voice(body: c.Transcript, actor: Actor):
    return interpret(body.text, actor)


@app.post("/projects/{project_id}/voice/interpret", response_model=c.VoiceResult)
def project_voice(project_id: UUID, body: c.Transcript, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    records = events(db, project.id)
    normalized = normalized_phrase(body.text)
    emergency = emergency_voice(body.text)
    if emergency:
        return emergency
    if imported_report := wispr_report_intent(body.text, actor.role):
        return imported_report
    if actor.role in {"contractor", "engineer"} and equipment_schedule_review(normalized):
        return speak_work_recommendation(project, project_id, actor, db, records, body.text, conditional=True)
    query = local_question(body.text)
    question = match_question(voice_text(body.text), actor.role) if query is None else None
    query = query or (question.route if question else None)
    if query is None and question_allowed(body.text, normalize_question(normalized)):
        query = semantic_question(normalized, body.text, actor.role)
        if query is None and question and question.references:
            query = choose_question_route(body.text, question.references) or "unknown"
    present = normalized in PRESENT_PHRASES
    if actor.role == "worker" and (query == "attendance" or present and active_shift(records, actor.id)):
        return voice_answer("You are checked in." if active_shift(records, actor.id) else "You are not checked in.", "today")
    if actor.role == "worker" and query in {"break", "meal", "overtime"}:
        return worker_voice_answer(query, actor, records)
    if query == "work":
        return speak_work_recommendation(project, project_id, actor, db, records, body.text)
    if query == "budget" and actor.role != "worker":
        paise = project.budget_paise - spent(records)
        heading = "Over budget by" if paise < 0 else "Uncommitted budget"
        return voice_answer(f"{heading}: {spoken_rupees(abs(paise))}",
                            "budget" if actor.role == "contractor" else "overview", balance_paise=paise)
    if query:
        return project_question_answer(query, project, project_id, actor, db, records, body.text)
    if question_allowed(body.text, normalize_question(normalized)):
        return c.VoiceResult(reply=question_reply(actor.language, "unknown"), intents=[])
    context = []
    if actor.role == "contractor":
        for quote in active_rates(records, datetime.now(SITE_ZONE).date().isoformat())[-25:]:
            context.append({"id": quote.id, "kind": quote.kind, **quote.data})
    equipment, _ = equipment_state(db, project, datetime.now(SITE_ZONE).date().isoformat())
    for asset in list(equipment.values())[:30]:
        context.append({"id": asset["id"], "kind": "equipment_asset", "tag": asset["tag"],
                        "name": asset["name"], "location": asset["location"],
                        "status": asset["availability"], "readiness_blocks": asset["readiness_blocks"]})
    target_kinds = {"draft_plan", "check_in", "draft_purchase", "assign_work", "approve_meal_batch",
                    "select_meal", "decline_meal", "request_overtime", "offer_overtime"}
    if actor.role != "worker":
        target_kinds |= {"add_activity", "allocate_activity", "report_equipment_fault", "book_equipment"}
    context_limit = len(context) + 20
    for event in reversed(records):
        if event.kind not in target_kinds or not visible_event(actor, event, records):
            continue
        item = {"id": event.id, "kind": event.kind,
                **{key: event.data[key] for key in ("day", "minutes") if key in event.data}}
        if event.kind in {"select_meal", "decline_meal"}:
            item["status"] = meal_status(event, records)
        if event.kind in {"request_overtime", "offer_overtime"}:
            item["status"] = overtime_status(event, records, SITE_ZONE)
        context.append(item)
        if len(context) == context_limit:
            break
    return interpret(body.text, actor, context)


def voice_answer(reply, screen, day=None, *, balance_paise=None):
    data = {"screen": screen}
    if day is not None:
        data["day"] = day.isoformat()
    if balance_paise is not None:
        data["balance_paise"] = balance_paise
    return c.VoiceResult(reply=reply, intents=[c.Intent(kind="navigate", data=data)])


def project_question_answer(query, project, project_id, actor, db, records, transcript):
    today = datetime.now(SITE_ZONE).date().isoformat()

    def say(screen, key, *values):
        return voice_answer(question_reply(actor.language, key, *values)[:500], screen)

    if query in {"clarify", "unavailable", "unknown"}:
        return c.VoiceResult(reply=question_reply(actor.language, query), intents=[])
    if query in {"committed", "budget_total", "regular_pay", "overtime_pay", "lunch_cost", "medical_cost", "equipment_cost"}:
        item = {"lunch_cost": "lunch", "medical_cost": "medical", "equipment_cost": "equipment"}.get(query, query)
        if query == "budget_total":
            paise = project.budget_paise
        else:
            paise = spent(records) if query == "committed" else spending_breakdown(records)[item]
        return say("budget" if actor.role == "contractor" else "overview", query,
                   money_for_answer(paise, actor.language))
    if query in {"crew", "progress", "approvals"}:
        if query == "approvals" and actor.role == "engineer":
            signed = {row.data["target"] for row in records if row.kind == "sign_off_plan"}
            decided = {row.data["target"] for row in records if row.kind == "decide_plan"}
            return say("approvals", query, sum(row.id not in signed | decided for row in records
                       if row.kind == "draft_plan" and row.data.get("requires_engineer_signoff")))
        data = project_overview(project_id, actor, db)
        if query == "crew":
            return say("workers" if actor.role == "contractor" else "overview", query, data["crew_on_site"])
        if query == "approvals":
            return say("approvals", query, data["pending_reviews"])
        return say("roadmap", query, data["progress"]["verified"], data["progress"]["total"])
    if query in {"equipment_hold", "equipment_ready"}:
        assets, _ = equipment_state(db, project, today)
        mentions = " " + normalize_question(transcript) + " "
        named = [asset for asset in assets.values() if any(f" {normalize_question(asset[field])} " in mentions
                 for field in ("tag", "name"))]
        selected = [asset for asset in (named or list(assets.values()))
                    if bool(asset["readiness_blocks"]) == (query == "equipment_hold")]
        detail = ", ".join(f"{asset['name']} ({asset['tag']})" for asset in selected[:4])
        return say("equipment", query, detail) if detail else say("equipment", "equipment_none")
    if query in {"reports", "report_detail"}:
        event = next((row for row in reversed(records) if row.kind == "request_report"), None)
        report = db.get(Report, event.id) if event else None
        if query == "report_detail" and report and report.snapshot is not None:
            snapshot = report.snapshot
            work = snapshot.get("verified_work", [])
            diary = snapshot.get("site_diary", {})
            notes = diary.get("executive_summary") or next(iter(diary.get("work_performed", [])), "")
            details = []
            if notes:
                details.append(question_reply(actor.language, "report_account", notes[:165].rstrip(".")))
            if work:
                details.append(question_reply(actor.language, "report_latest_verified", work[-1]["work"][:125].rstrip(".")))
            return say("reports", query, snapshot.get("day", event.data["day"]), len(work), " ".join(details))
        return say("reports", "report_none" if not event else
                   "report_ready" if report and report.snapshot is not None else "report_pending")
    if query == "planning_detail":
        return speak_work_recommendation(project, project_id, actor, db, records, transcript, conditional=True)
    if query == "documents":
        documents = roadmap(project_id, actor, db)["documents"]
        summary = question_reply(actor.language, query, len(documents))
        names = ", ".join(document["name"] for document in documents[:3])
        return voice_answer(f"{summary} {names}".strip()[:500], "roadmap")
    if query in {"supplier_food", "supplier_items"}:
        category = "food" if query == "supplier_food" else "items"
        quotes = [row for row in active_rates(records, today) if row.data["category"] == category]
        summary = question_reply(actor.language, query, len(quotes))
        lines = ". ".join(f"{row.data['provider']}, {row.data['item']}, "
                          f"{money_for_answer(row.data['unit_paise'], actor.language)} / {row.data['unit']}"
                          for row in quotes[:3])
        return voice_answer(f"{summary} {lines}".strip()[:500], "food" if category == "food" else "purchases")
    if query == "deliveries":
        return say("purchases", query, sum(row.kind == "record_arrival" for row in records))
    if query == "materials":
        stock, reserved = inventory(records)
        return say("purchases", query, sum(quantity > reserved[sku] for sku, quantity in stock.items()))
    if query == "location":
        location = db.get(ShiftLocation, (project.id, actor.id))
        shared = (location and location.updated.replace(tzinfo=timezone.utc) > now() - LOCATION_TTL
                  and active_shift(records, actor.id))
        return say("today", "location_yes" if shared else "location_no")
    if query == "profile":
        return say("profile", query, LANGUAGE_NAMES[actor.language])
    if query == "history":
        return say("history" if actor.role != "engineer" else "overview", query,
                   sum(visible_event(actor, row, records) for row in records))
    if query == "staffing":
        return say("staffing", query, sum(row["project"] == project.id and row["open"]
                                         for row in staffing_calls(actor, db)))
    if query == "shift_time":
        event = next((row for row in reversed(records) if row.kind == "check_in" and row.actor == actor.id
                      and site_day(row.created, SITE_ZONE) == today), None)
        if event is None:
            return say("today", "shift_none")
        timestamp = event.created.replace(tzinfo=timezone.utc).astimezone(SITE_ZONE)
        return say("today", query, timestamp.strftime("%H:%M"))
    if query == "calendar":
        return say("calendar", query)
    if query == "project":
        return say("projects", query, project.name, project.site)
    return c.VoiceResult(reply=question_reply(actor.language, "unknown"), intents=[])


def worker_voice_answer(query, actor, records):
    if query == "break":
        lunch = open_lunch(records, active_shift(records, actor.id))
        return voice_answer("Your lunch break is active." if lunch else "No lunch break is active.", "today")
    day = datetime.now(SITE_ZONE).date().isoformat()
    if query == "meal":
        preference = meal_preference(records, actor.id, day)
        if preference:
            state = meal_status(preference, records)
            reply = {
                "pending": "Your meal is waiting for approval.",
                "rejected": "Your meal request was declined.",
                "declined": "You chose to skip the meal.",
                "cancelled": "Your meal order was cancelled.",
                "delivered": "Your meal was delivered.",
            }.get(state)
            if reply:
                return voice_answer(reply, "food")
            return voice_answer(("Your meal: " + preference.data["choice"])[:500], "food")
        choices = list(dict.fromkeys(quote.data["item"] for quote in active_rates(records, day)
                                     if quote.data["category"] == "food"))
        return voice_answer(("Meal choices: " + ", ".join(choices[:3]))[:500]
                            if choices else "No meals are listed today.", "food")
    offer = next((entry for entry in reversed(records) if entry.kind == "offer_overtime"
                  and entry.data["worker"] == actor.id and entry.data["day"] == day), None)
    if offer:
        state = overtime_status(offer, records, SITE_ZONE)
        if state == "pending":
            return voice_answer("Overtime offer in minutes: " + str(offer.data["minutes"]), "overtime")
        if state == "accepted":
            return voice_answer("You accepted overtime today.", "overtime")
    return voice_answer("You have no open overtime offer today.", "overtime")


def speak_work_recommendation(project, project_id, actor, db, records, transcript, *, conditional=False):
    if project_status(records) != "active":
        return voice_answer("This project is not active.", "today" if actor.role == "worker" else "overview")
    if actor.role == "worker":
        today = screen_data(project_id, "today", actor, db)
        if today["lunch_active"]:
            return voice_answer("Your lunch break is active.", "today")
        tasks = today["assignments"]
        legacy_completed = {row.data["assignment"] for row in records if row.kind == "verify_work"}
        ready = next((task for task in tasks if task["id"] not in legacy_completed
                      and task.get("status") not in {"on_hold", "verified"}), None)
        if ready:
            task = ready.get("title") or ready["data"].get("task", "")
            start = ready["data"].get("start_minute")
            if start is not None:
                task += f", {start // 60:02}:{start % 60:02}"
            return voice_answer(("Your next assignment: " + task)[:500], "today")
        if any(task.get("status") == "on_hold" for task in tasks):
            return voice_answer("Your assigned work is on hold. Check with your contractor.", "today")
        return voice_answer("No upcoming work is assigned.", "today")
    today = datetime.now(SITE_ZONE).date()
    phrase = normalized_phrase(transcript)
    planning_day = today if any(word in phrase for word in ("today", "आज", "ಇಂದು", "இன்று", "ఈ రోజు")) else today + timedelta(days=1)
    result = recommend(db, project, records, planning_day.isoformat(), SITE_ZONE, spent(records))
    if conditional:
        held = [task for task in result["blocked"] + result["committed"] if task["blocks"]["equipment"]]
        if held:
            restrictions = next((reason for reasons in held[0]["blocks"]["equipment"].values() for reason in reasons),
                                "equipment clearance is outstanding")
            reply = f"{held[0]['title']} is on hold because {restrictions}. Recheck after verified clearance."
        else:
            reply = "Review the current equipment and crew constraints before changing the schedule."
        if result["proposed"]:
            option = result["proposed"][0]
            start, finish = option["start_minute"], option["end_minute"]
            reply += f" Feasible alternative: {option['title']}, {start // 60:02}:{start % 60:02} to {finish // 60:02}:{finish % 60:02}."
        reply += " Review the proposal in the work plan."
    elif result["proposed"]:
        reply = "Recommended work: " + result["proposed"][0]["title"]
    elif result["blocked"]:
        reply = "Some work is on hold. Check the work plan for the reasons."
    else:
        reply = "No new work recommendation for this shift."
    return voice_answer(reply[:500], "plans" if actor.role == "contractor" else "overview", planning_day)


@app.post("/voice/speech")
def speech(body: c.Speech, response: Response, actor: Actor):
    response.headers["Cache-Control"] = "no-store"
    return {"audio_base64": synthesize(body.text, actor.language, allow_cloud=body.allow_cloud),
            "media_type": "audio/wav"}


@app.post("/voice/transcribe")
async def microphone_transcription(request: Request, response: Response, actor: Actor):
    from starlette.concurrency import run_in_threadpool

    mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if mime not in AUDIO_TYPES:
        fail(415, "Unsupported microphone recording format")
    provider = microphone_provider()
    if not provider:
        fail(503, "Microphone transcription is not configured")
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > 4 * 1024 * 1024:
            fail(413, "Microphone recording is too large")
        audio.extend(chunk)
    if not audio:
        fail(422, "Record a command first")
    text = await run_in_threadpool(transcribe, bytes(audio), mime, actor.language)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Sonic-Transcription-Provider"] = provider
    return {"text": text}


@app.post("/first-aid/photo-prompt")
async def first_aid_photo_prompt(request: Request, response: Response, actor: Actor):
    from starlette.concurrency import run_in_threadpool

    response.headers["Cache-Control"] = "no-store"
    if request.headers.get("x-sonic-photo-consent") != "yes":
        fail(422, "Confirm photo review before uploading.")
    mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if mime not in PHOTO_TYPES:
        fail(415, "Use a JPEG, PNG or WebP photo.")
    key = photo_provider()
    if not key:
        return {"prompt": "check_in_person"}
    image = bytearray()
    async for chunk in request.stream():
        if len(image) + len(chunk) > PHOTO_LIMIT:
            fail(413, "The photo is too large for review.")
        image.extend(chunk)
    return {"prompt": await run_in_threadpool(photo_prompt, bytes(image), mime, key)}


@app.get("/projects")
def list_projects(actor: Actor, db: DB):
    memberships = select(Member.project).where(Member.user == actor.id)
    return [project_data(p) for p in db.scalars(select(Project).where(
        or_(Project.owner == actor.id, Project.id.in_(memberships))
    ))]


@app.post("/projects", status_code=201)
def create_project(body: c.ProjectDraft, actor: Actor, db: DB):
    if actor.role != "contractor":
        fail(403, "Only contractors can create projects")
    project = Project(owner=actor.id, **body.model_dump())
    db.add(project)
    db.commit()
    return project_data(project)


@app.put("/projects/{project_id}/members/{user_id}", status_code=204, dependencies=[Depends(lock_sqlite_writer)])
def add_member(project_id: UUID, user_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id), lock=True)
    if actor.id != project.owner:
        fail(403, "Only project owners can add members")
    user = db.get(User, str(user_id))
    if not user or user.role == "contractor":
        fail(404, "Eligible member unavailable")
    if not db.get(Member, (project.id, user.id)):
        db.add(Member(project=project.id, user=user.id))
    db.commit()


@app.get("/projects/{project_id}/members")
def project_members(project_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.id != project.owner:
        fail(403, "Project roster is restricted to the contractor")
    query = select(User).join(Member, Member.user == User.id).where(Member.project == project.id).order_by(User.name)
    return [{"id": user.id, "name": user.name, "role": user.role} for user in db.scalars(query)]


@app.put("/me/directory", status_code=204, dependencies=[Depends(lock_sqlite_writer)])
def directory_preference(body: c.DirectoryPreference, actor: Actor, db: DB):
    if actor.role != "worker":
        fail(403, "Only workers can list a profile")
    db.scalar(select(User.id).where(User.id == actor.id).with_for_update())
    current = db.get(WorkerListing, actor.id)
    if body.listed and current is None:
        db.add(WorkerListing(user=actor.id))
    if not body.listed and current is not None:
        db.delete(current)
    db.commit()


def worker_card(user, details):
    return {"id": user.id, "name": user.name, "trade": details.trade if details else None,
            "region": details.region if details else None}


@app.get("/worker-directory")
def worker_directory(actor: Actor, db: DB):
    if actor.role != "contractor":
        fail(403, "The worker directory is limited to contractors")
    query = (select(User, UserDetails).join(WorkerListing, WorkerListing.user == User.id)
             .outerjoin(UserDetails, UserDetails.user == User.id).where(User.role == "worker")
             .order_by(User.name).limit(200))
    return [worker_card(user, details) for user, details in db.execute(query)]


@app.post("/projects/{project_id}/staffing", status_code=201, dependencies=[Depends(lock_sqlite_writer)])
def publish_staffing(project_id: UUID, body: c.StaffingRequest, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id), lock=True)
    if actor.id != project.owner:
        fail(403, "Only the contractor can publish a staffing call")
    if project_status(events(db, project.id)) != "active":
        fail(409, "The project must be active")
    if body.starts_on < datetime.now(SITE_ZONE).date():
        fail(422, "Select a current or future start date")
    call = StaffingCall(project=project.id, **body.model_dump(mode="json"))
    db.add(call)
    db.commit()
    return {"id": call.id}


@app.get("/staffing")
def staffing_calls(actor: Actor, db: DB):
    if actor.role == "engineer":
        fail(403, "Staffing calls are for workers and contractors")
    query = select(StaffingCall, Project).join(Project, Project.id == StaffingCall.project)
    if actor.role == "contractor":
        query = query.where(Project.owner == actor.id)
    else:
        query = query.where(StaffingCall.open.is_(True))
    result = []
    for call, project in db.execute(query.order_by(StaffingCall.starts_on, StaffingCall.id).limit(200)):
        if actor.role == "worker" and project_status(events(db, project.id)) != "active":
            continue
        row = {"id": call.id, "title": call.title, "trade": call.trade, "starts_on": call.starts_on,
               "openings": call.openings, "description": call.description, "open": call.open,
               "project": project.id, "project_name": project.name, "site": project.site}
        if actor.role == "worker":
            row["interested"] = db.get(StaffingInterest, (call.id, actor.id)) is not None
        else:
            applicants = (select(User, UserDetails).join(StaffingInterest, StaffingInterest.worker == User.id)
                          .outerjoin(UserDetails, UserDetails.user == User.id).where(StaffingInterest.call == call.id))
            row["applicants"] = [worker_card(user, details) for user, details in db.execute(applicants)]
        result.append(row)
    return result


@app.put("/staffing/{call_id}/interest", status_code=204, dependencies=[Depends(lock_sqlite_writer)])
def express_staffing_interest(call_id: UUID, actor: Actor, db: DB):
    if actor.role != "worker":
        fail(403, "Only a worker can express interest")
    call = db.scalar(select(StaffingCall).where(StaffingCall.id == str(call_id)).with_for_update())
    if not call or not call.open or project_status(events(db, call.project)) != "active":
        fail(404, "Staffing call unavailable")
    if db.get(StaffingInterest, (call.id, actor.id)) is None:
        db.add(StaffingInterest(call=call.id, worker=actor.id))
    db.commit()


@app.put("/staffing/{call_id}/close", status_code=204, dependencies=[Depends(lock_sqlite_writer)])
def close_staffing_call(call_id: UUID, actor: Actor, db: DB):
    call = db.scalar(select(StaffingCall).where(StaffingCall.id == str(call_id)).with_for_update())
    if not call or db.get(Project, call.project).owner != actor.id:
        fail(404, "Staffing call unavailable")
    call.open = False
    db.commit()


@app.get("/projects/{project_id}/roadmap")
def roadmap(project_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.role == "worker":
        fail(403, "The roadmap is limited to project contractors and engineers")
    records = events(db, project.id)
    approvals = {e.data["target"]: e.data["accept"] for e in records if e.kind == "decide_plan"}
    allocations = active_allocations(records)
    completed = verified_activities(records)
    plans, submitted = {}, []
    for event in records:
        if event.kind == "draft_plan":
            approval = approvals.get(event.id)
            plans[event.id] = {"id": event.id, "title": event.data["title"],
                               "status": "approved" if approval is True else "rejected" if approval is False else "draft",
                               "activities": []}
        elif event.kind == "add_activity":
            allocation = allocations.get(event.id)
            plans[event.data["plan"]]["activities"].append({
                "id": event.id, "title": event.data["title"],
                "day": allocation.data["day"] if allocation else event.data["planned_day"],
                "status": "verified" if event.id in completed else "allocated" if allocation else "planned",
                "predecessors": event.data["predecessors"],
            })
        elif event.kind in {"request_engineering_roadmap", "submit_engineering_roadmap"}:
            submitted.append(serialize(event))
    documents = db.scalars(select(ProjectDocument).where(ProjectDocument.project == project.id)
                           .order_by(ProjectDocument.created.desc(), ProjectDocument.id))
    return {"plans": list(plans.values()), "engineering": submitted,
            "documents": [{"id": d.id, "name": d.name, "size": d.size, "created": d.created} for d in documents]}


@app.post("/projects/{project_id}/documents", status_code=201)
async def upload_project_document(project_id: UUID, name: str, request: Request, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.id != project.owner:
        fail(403, "Only the contractor can upload project references")
    name = name.strip().replace("\\", "/").rsplit("/", 1)[-1]
    allowed = {".pdf", ".png", ".jpg", ".jpeg", ".docx", ".xlsx", ".csv", ".txt", ".dwg", ".dxf", ".ifc", ".zip"}
    if not name or len(name) > 200 or Path(name).suffix.lower() not in allowed:
        fail(422, "Choose a supported document or drawing")
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > 8 * 1024 * 1024:
            fail(413, "Each project document must be 8 MB or smaller")
        contents.extend(chunk)
    if not contents:
        fail(422, "The document is empty")
    document = ProjectDocument(project=project.id, uploaded_by=actor.id, name=name,
                               contents=bytes(contents), size=len(contents))
    db.add(document)
    db.commit()
    return {"id": document.id, "name": document.name, "size": document.size}


@app.get("/projects/{project_id}/documents/{document_id}")
def get_project_document(project_id: UUID, document_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.role == "worker":
        fail(403, "Design documents are limited to contractors and engineers")
    document = db.get(ProjectDocument, str(document_id))
    if not document or document.project != project.id:
        fail(404, "Project document unavailable")
    return Response(document.contents, media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(document.name, safe=""),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })


@app.get("/projects/{project_id}/calendar")
def attendance_calendar(project_id: UUID, day: date, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.role == "engineer":
        fail(403, "Attendance is limited to workers and the contractor")
    if actor.role == "worker":
        roster_data = [actor]
    else:
        roster_data = list(db.scalars(select(User).join(Member, Member.user == User.id)
                                      .where(Member.project == project.id, User.role == "worker")
                                      .order_by(User.name)))
    ids = {user.id for user in roster_data}
    records = events(db, project.id)
    shifts = {}
    month = day.isoformat()[:7]

    def timestamp(value):
        return value.replace(tzinfo=timezone.utc).isoformat() if value.tzinfo is None else value.isoformat()

    for event in records:
        if event.kind == "check_in" and event.actor in ids:
            shift_day = site_day(event.created, SITE_ZONE)
            if shift_day.startswith(month):
                shifts[event.id] = {"worker": event.actor, "day": shift_day, "start": timestamp(event.created),
                                    "end": None, "approval": None, "breaks": []}
        elif shift := shifts.get(event.data.get("target")):
            if event.kind == "check_out":
                shift["end"] = timestamp(event.created)
            elif event.kind == "decide_attendance":
                shift["approval"] = event.data["accept"]
            elif event.kind == "start_lunch":
                shift["breaks"].append({"start": timestamp(event.created), "end": None})
            elif event.kind == "end_lunch" and shift["breaks"]:
                shift["breaks"][-1]["end"] = timestamp(event.created)
    workers = []
    for user in roster_data:
        details = db.get(UserDetails, user.id)
        workers.append({"id": user.id, "name": user.name, "trade": details.trade if details else None,
                        "region": details.region if details else None})
    return {"month": month, "workers": workers, "shifts": list(shifts.values())}


@app.get("/projects/{project_id}/overview")
def project_overview(project_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.role == "worker":
        fail(403, "Project overview is restricted")
    today = datetime.now(SITE_ZONE).date().isoformat()
    rows = events(db, project.id)
    assets, _ = equipment_state(db, project, today)
    completion = verified_activities(rows)
    activities = [row for row in rows if row.kind == "add_activity"]
    roster_ids = {row.actor for row in rows if row.kind == "check_in"}
    review = {"draft_plan": "decide_plan", "check_in": "decide_attendance",
              "select_meal": "decide_meal", "request_overtime": "decide_overtime_request",
              "draft_purchase": "decide_purchase"}
    resolved = {(row.kind, row.data.get("target")) for row in rows if row.kind in review.values()}
    pending = sum((review[row.kind], row.id) not in resolved for row in rows if row.kind in review)
    return {
        "status": project_status(rows), "date": today,
        "budget_paise": project.budget_paise, "committed_paise": spent(rows),
        "crew_on_site": sum(active_shift(rows, user) is not None for user in roster_ids),
        "pending_reviews": pending if actor.role == "contractor" else None,
        "equipment": [{"id": asset["id"], "name": asset["name"], "tag": asset["tag"],
                       "category": asset["category"], "availability": asset["availability"],
                       "readiness_blocks": asset["readiness_blocks"]} for asset in assets.values()],
        "progress": {"total": len(activities), "verified": len(completion)},
        "recent": [{"id": row.id, "kind": row.kind, "created": row.created}
                   for row in [r for r in rows if visible_event(actor, r, rows)][-8:]][::-1],
    }


@app.post("/projects/{project_id}/commands", dependencies=[Depends(lock_sqlite_writer)])
def command(project_id: UUID, body: c.Command, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id), lock=True)
    result = serialize(execute(db, project, actor, body))
    db.commit()
    return result


@app.put("/projects/{project_id}/shift-location", status_code=204, dependencies=[Depends(lock_sqlite_writer)])
def share_location(project_id: UUID, body: c.LocationShare, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id), lock=True)
    if actor.role != "worker" or not active_shift(events(db, project.id), actor.id):
        fail(403, "Location sharing requires an open worker shift")
    db.merge(ShiftLocation(project=project.id, worker=actor.id, latitude=body.latitude,
                           longitude=body.longitude, updated=now()))
    db.commit()


@app.delete("/projects/{project_id}/shift-location", status_code=204, dependencies=[Depends(lock_sqlite_writer)])
def stop_sharing_location(project_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id), lock=True)
    location = db.get(ShiftLocation, (project.id, actor.id))
    if location:
        db.delete(location)
    db.commit()


@app.get("/projects/{project_id}/shift-location")
def current_locations(project_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.id != project.owner:
        fail(403, "Location access is limited to the project owner")
    locations = db.scalars(select(ShiftLocation).where(
        ShiftLocation.project == project.id, ShiftLocation.updated > now() - LOCATION_TTL))
    return [{"worker": loc.worker, "latitude": loc.latitude, "longitude": loc.longitude,
             "updated": loc.updated} for loc in locations]


@app.get("/projects/{project_id}/screens/{screen}")
def screen_data(project_id: UUID, screen: str, actor: Actor, db: DB, category: str | None = None):
    project = authorize(db, actor, str(project_id))
    allowed = screens(actor.role, actor.language)
    if screen not in allowed:
        fail(404, "Screen unavailable")
    if category is not None and (screen != "history" or category not in allowed or category == "history"):
        fail(422, "Select an available history category")
    records = events(db, project.id)
    scope = {
        "today": {"check_in", "check_out", "start_lunch", "end_lunch", "decide_attendance", "assign_work", "allocate_activity"},
        "attendance": {"check_in", "check_out", "start_lunch", "end_lunch", "decide_attendance", "set_worker_availability"},
    }.get(category or screen, {kind for kind, skill in SKILLS.items() if skill.screen == (category or screen)})
    visible = [e for e in records if visible_event(actor, e, records)
               and ((screen == "history" and category is None) or e.kind in scope)]
    screen_records = []
    for event in visible:
        row = serialize(event)
        if actor.role == "worker" and event.kind in {"allocate_activity", "add_activity"}:
            row["data"] = {key: value for key, value in row["data"].items()
                           if key not in {"workers", "operators", "rental"}}
        screen_records.append(row)
    response = {"screen": screen, "label": allowed[screen], "language": actor.language, "records": screen_records}
    if screen in {"today", "plans", "reports"}:
        response["project_status"] = project_status(records)
    if screen == "food" or category == "food":
        response["meal_statuses"] = {e.id: meal_status(e, records) for e in visible
                                     if e.kind in {"select_meal", "decline_meal"}}
    if screen == "overtime" or category == "overtime":
        response["overtime_statuses"] = {e.id: overtime_status(e, records, SITE_ZONE) for e in visible
                                         if e.kind in {"request_overtime", "offer_overtime"}}
    if screen == "budget":
        response.update(budget_paise=project.budget_paise, committed_paise=spent(records))
        if actor.role == "contractor":
            response["provider_meals_paise"] = meal_commitment(records)
            response["breakdown"] = spending_breakdown(records)
    if screen in {"food", "purchases"}:
        category = "food" if screen == "food" else "items"
        response["provider_rates"] = [
            {"id": quote.id, "kind": quote.kind,
             "data": {key: value for key, value in quote.data.items()
                      if actor.role != "worker" or key != "quote_reference"}}
            for quote in active_rates(records, datetime.now(SITE_ZONE).date().isoformat())
            if quote.data["category"] == category
        ]
    if screen == "equipment":
        day = datetime.now(SITE_ZONE).date().isoformat()
        equipment, _ = equipment_state(db, project, day)
        fields = ("id", "tag", "name", "category", "location", "availability", "readiness_blocks")
        response["equipment"] = (list(equipment.values()) if actor.role != "worker" else
                                 [{k: asset[k] for k in fields} for asset in equipment.values()])
    if screen == "today":
        now = datetime.now(SITE_ZONE)
        day = now.date().isoformat()
        shift = active_shift(records, actor.id)
        lunch = open_lunch(records, shift)
        response.update(site_time=now.isoformat(), day=now.date().isoformat(),
                        checked_in=shift is not None, clock_in=shift.created if shift else None,
                        lunch_active=lunch is not None, lunch_started=lunch.created if lunch else None)
        response["assignments"] = [
            item for item in response["records"] if item["kind"] == "assign_work" and item["data"]["day"] == day
        ]
        active = {allocation.id: allocation for allocation in active_allocations(records).values()
                  if actor.id in allocation.data["workers"] and allocation.data["day"] == day}
        if active:
            assets, _ = equipment_state(db, project, day)
            tasks = {event.id: event for event in records if event.kind == "add_activity"}
            crew = roster(records, day, SITE_ZONE)
            credentials = qualification_index(records, day)
            verified = verified_activities(records)
            for item in screen_records:
                if item["id"] not in active:
                    continue
                allocation = active[item["id"]]
                activity = tasks[allocation.data["target"]]
                stock, reserved = inventory(records, skip_activity=activity.id)
                blocks, operators = activity_readiness(activity, assets, verified, crew, credentials, stock, reserved)
                held = (response["project_status"] != "active" or any(blocks.values())
                        or operators != allocation.data["operators"])
                status = "verified" if activity.id in verified else "on_hold" if held else "allocated"
                response["assignments"].append({**item, "status": status, "title": activity.data["title"]})
    return response


@app.get("/projects/{project_id}/recommendations")
def recommendations(project_id: UUID, day: date, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.role == "worker":
        fail(403, "Project recommendations are limited to contractors and engineers")
    if day < datetime.now(SITE_ZONE).date():
        fail(422, "Recommendations require a current or future site date")
    records = events(db, project.id)
    if project_status(records) != "active":
        fail(409, "Project is not active")
    result = recommend(db, project, records, day.isoformat(), SITE_ZONE, spent(records))
    if actor.role == "engineer":
        for entry in result["proposed"]:
            entry.pop("operators")
        for entry in result["blocked"] + result["committed"]:
            entry["blocks"]["workers_unavailable"] = len(entry["blocks"]["workers_unavailable"])
    return result


@app.get("/projects/{project_id}/reports/{report_id}")
def get_report(project_id: UUID, report_id: UUID, actor: Actor, db: DB):
    project = authorize(db, actor, str(project_id))
    if actor.role == "worker":
        fail(403, "Report unavailable for role")
    if not any(e.id == str(report_id) and e.kind == "request_report" for e in events(db, project.id)):
        fail(404, "Report unavailable")
    report = db.get(Report, str(report_id))
    return {"status": "ready" if report.snapshot is not None else "pending", "report": report.snapshot}


@app.get("/projects/{project_id}/reports/{report_id}/pdf")
def report_pdf(project_id: UUID, report_id: UUID, actor: Actor, db: DB):
    result = get_report(project_id, report_id, actor, db)
    if result["status"] != "ready":
        fail(409, "Report is still processing")
    try:
        content = render_summary(result["report"])
    except ReportFontUnavailable as exc:
        fail(503, str(exc))
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="sonic-daily-report.pdf"'})
