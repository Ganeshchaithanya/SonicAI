from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from . import contracts as c
from .db import Event, Member, Project, Report, ReportInput, ShiftLocation, User
from .equipment import EQUIPMENT_COMMANDS, check_equipment, equipment_state, normalized, persist_equipment
from .scheduling import (
    SCHEDULING_COMMANDS, active_allocations, approved_activities, check_schedule, persist_schedule,
    recommend, rental_commitments, verified_activities,
)
from .workforce import MEAL_ACTIONS, OVERTIME_ACTIONS, check_meal, check_overtime
from .pricing import active_rates, meal_commitment, meal_price, purchase_price

SITE_ZONE = ZoneInfo("Asia/Kolkata")
LOCATION_TTL = timedelta(minutes=15)


@dataclass(frozen=True)
class Skill:
    role: str
    schema: type
    screen: str


SKILLS = {
    "draft_plan": Skill("contractor", c.Plan, "plans"),
    "sign_off_plan": Skill("engineer", c.Decision, "plans"),
    "decide_plan": Skill("contractor", c.Decision, "plans"),
    "assign_work": Skill("contractor", c.Assignment, "plans"),
    "check_in": Skill("worker", c.Empty, "today"),
    "check_out": Skill("worker", c.Empty, "today"),
    "start_lunch": Skill("worker", c.Empty, "today"),
    "end_lunch": Skill("worker", c.Empty, "today"),
    "decide_attendance": Skill("contractor", c.Decision, "attendance"),
    "select_meal": Skill("worker", c.Meal, "food"),
    "decline_meal": Skill("worker", c.ServiceDay, "food"),
    "decide_meal": Skill("contractor", c.Decision, "food"),
    "approve_meal_batch": Skill("contractor", c.MealBatch, "food"),
    "update_meal_batch": Skill("contractor", c.MealFulfillment, "food"),
    "request_overtime": Skill("worker", c.ServiceDay, "overtime"),
    "decide_overtime_request": Skill("contractor", c.Decision, "overtime"),
    "offer_overtime": Skill("contractor", c.Overtime, "overtime"),
    "respond_overtime": Skill("worker", c.OvertimeConsent, "overtime"),
    "update_equipment": Skill("contractor", c.Equipment, "equipment"),
    "register_equipment": Skill("contractor", c.EquipmentRegistration, "equipment"),
    "attach_equipment": Skill("contractor", c.EquipmentReference, "equipment"),
    "set_equipment_status": Skill("contractor", c.EquipmentStatus, "equipment"),
    "configure_equipment_operator": Skill("contractor", c.EquipmentOperatorRequirement, "equipment"),
    "report_equipment_fault": Skill("worker", c.EquipmentFault, "equipment"),
    "inspect_equipment": Skill("contractor", c.EquipmentInspection, "equipment"),
    "record_equipment_usage": Skill("contractor", c.EquipmentUsage, "equipment"),
    "book_equipment": Skill("contractor", c.EquipmentReservation, "equipment"),
    "cancel_equipment_booking": Skill("contractor", c.Reference, "equipment"),
    "verify_operator": Skill("contractor", c.WorkerQualification, "equipment"),
    "set_worker_availability": Skill("contractor", c.WorkerAvailability, "attendance"),
    "record_material": Skill("contractor", c.MaterialMovement, "purchases"),
    "add_activity": Skill("contractor", c.Activity, "plans"),
    "allocate_activity": Skill("contractor", c.ActivityAllocation, "plans"),
    "cancel_allocation": Skill("contractor", c.Reference, "plans"),
    "verify_activity": Skill("contractor", c.ActivityVerification, "reports"),
    "draft_purchase": Skill("contractor", c.Purchase, "purchases"),
    "record_provider_rate": Skill("contractor", c.ProviderRate, "purchases"),
    "decide_purchase": Skill("contractor", c.Decision, "purchases"),
    "record_arrival": Skill("contractor", c.Arrival, "purchases"),
    "record_payment": Skill("contractor", c.Payment, "salary"),
    "record_site_expense": Skill("contractor", c.SiteExpense, "budget"),
    "verify_work": Skill("contractor", c.Work, "reports"),
    "request_report": Skill("contractor", c.ReportRequest, "reports"),
    "request_engineering_roadmap": Skill("contractor", c.DesignRequest, "roadmap"),
    "submit_engineering_roadmap": Skill("engineer", c.EngineeringRoadmap, "roadmap"),
    "suspend_project": Skill("contractor", c.ProjectTransition, "plans"),
    "resume_project": Skill("contractor", c.ProjectTransition, "plans"),
    "close_project": Skill("contractor", c.ProjectClosure, "plans"),
}

SCREENS = {
    "worker": ("today", "food", "overtime", "help", "settings", "history", "equipment"),
    "contractor": ("attendance", "plans", "food", "purchases", "budget", "salary",
                   "equipment", "reports", "overtime", "history", "settings"),
    "engineer": ("plans", "budget", "reports", "equipment", "purchases", "history", "settings"),
}

TARGETS = {
    "sign_off_plan": "draft_plan",
    "decide_plan": "draft_plan",
    "decide_attendance": "check_in",
    "decide_meal": "select_meal",
    "update_meal_batch": "approve_meal_batch",
    "decide_overtime_request": "request_overtime",
    "respond_overtime": "offer_overtime",
    "decide_purchase": "draft_purchase",
    "record_arrival": "draft_purchase",
    "allocate_activity": "add_activity",
    "verify_activity": "allocate_activity",
    "cancel_allocation": "allocate_activity",
    "cancel_equipment_booking": "book_equipment",
    "submit_engineering_roadmap": "request_engineering_roadmap",
}


def fail(status, detail):
    raise HTTPException(status, detail)


def authorize(db, actor, project_id, lock=False):
    query = select(Project).where(Project.id == project_id)
    if lock:
        query = query.with_for_update()
    project = db.scalar(query)
    if not project or (actor.id != project.owner and not db.get(Member, (project_id, actor.id))):
        fail(404, "Project unavailable")
    return project


def events(db, project):
    return list(db.scalars(select(Event).where(Event.project == project).order_by(Event.number)))


def validate(kind, data):
    try:
        return SKILLS[kind].schema.model_validate(data).model_dump(mode="json")
    except ValidationError:
        fail(422, "Invalid skill fields")


def matching(records, kind, target):
    return next((e for e in reversed(records) if e.kind == kind and e.data.get("target") == target), None)


def spending_breakdown(records):
    approved = {e.data["target"] for e in records if e.kind == "decide_purchase" and e.data["accept"]}
    breakdown = {
        "materials": sum(e.data["cost_paise"] for e in records if e.id in approved),
        "regular_pay": 0,
        "overtime_pay": 0,
        "lunch": meal_commitment(records),
        "medical": 0,
        "equipment": rental_commitments(records)[0],
    }
    for entry in records:
        if entry.kind == "record_payment":
            category = "overtime_pay" if entry.data.get("pay_type") == "overtime" else "regular_pay"
            breakdown[category] += entry.data["amount_paise"]
        elif entry.kind == "record_site_expense":
            breakdown[entry.data["category"]] += entry.data["amount_paise"]
        elif entry.kind == "record_equipment_usage":
            breakdown["equipment"] += entry.data["operating_cost_paise"]
    return breakdown


def spent(records):
    return sum(spending_breakdown(records).values())


def active_shift(records, worker):
    last = next((e for e in reversed(records) if e.actor == worker and e.kind in
                 ("check_in", "check_out")), None)
    return last if last and last.kind == "check_in" else None


def open_lunch(records, shift):
    if not shift:
        return None
    last = next((e for e in reversed(records) if e.kind in {"start_lunch", "end_lunch"}
                 and e.data.get("target") == shift.id), None)
    return last if last and last.kind == "start_lunch" else None


PROJECT_TRANSITIONS = {"suspend_project", "resume_project", "close_project"}


def project_status(records):
    transition = next((row for row in reversed(records) if row.kind in PROJECT_TRANSITIONS), None)
    if transition is None or transition.kind == "resume_project":
        return "active"
    if transition.kind == "suspend_project":
        return "suspended"
    return transition.data["outcome"]


def check_project_transition(records, kind, data):
    status = project_status(records)
    if status in {"completed", "incomplete"} and kind != "request_report":
        fail(409, "Project is closed")
    if status == "suspended" and kind in {"allocate_activity", "book_equipment", "assign_work", "check_in"}:
        fail(409, "Project is suspended")
    if (kind == "resume_project" and status != "suspended"
            or kind == "suspend_project" and status != "active"):
        fail(409, "Invalid project transition")
    if kind == "close_project":
        completed = verified_activities(records)
        checked_in = {e.actor for e in records if e.kind == "check_in"}
        cancelled = {e.data["target"] for e in records if e.kind == "cancel_equipment_booking"}
        if any(active_shift(records, worker) for worker in checked_in):
            fail(409, "Close open shifts before project handover")
        if any(e.kind == "book_equipment" and e.id not in cancelled for e in records):
            fail(409, "Release manual equipment reservations before project handover")
        if any(activity not in completed for activity in active_allocations(records)):
            fail(409, "Verify or cancel active allocations before project handover")
        if data["outcome"] == "completed":
            verified_legacy = {e.data["assignment"] for e in records if e.kind == "verify_work"}
            if (any(e.id not in completed for e in approved_activities(records))
                    or any(e.kind == "assign_work" and e.id not in verified_legacy for e in records)):
                fail(409, "Complete verification or record an incomplete handover")


def execute(db, project, actor, command):
    kind = command.kind
    skill = SKILLS.get(kind)
    if skill is None:
        fail(422, "Unknown skill")
    if skill.role != actor.role or (actor.role == "contractor" and project.owner != actor.id):
        fail(403, "Skill unavailable for role")
    data = validate(kind, command.data)
    if kind == "draft_purchase":
        data = {key: value for key, value in data.items() if value is not None}
    if kind == "record_payment" and data.get("pay_type") is None:
        data.pop("pay_type", None)
    if kind == "record_material":
        data["sku"] = normalized(data["sku"])
    if kind == "add_activity":
        materials = {normalized(sku): quantity for sku, quantity in data["materials"].items()}
        if len(materials) != len(data["materials"]):
            fail(422, "Repeated material identifier")
        data["materials"] = materials
    records = events(db, project.id)
    request_id = str(command.request_id)
    prior = next((e for e in records if e.actor == actor.id and e.request_id == request_id), None)
    if prior:
        if (prior.kind, {k: prior.data[k] for k in data if k in prior.data}) != (kind, data):
            fail(409, "Request ID already used")
        return prior
    check_project_transition(records, kind, data)

    if "worker" in data:
        worker = db.get(User, data["worker"])
        if not worker or worker.role != "worker" or not db.get(Member, (project.id, worker.id)):
            fail(422, "Worker is outside the project")
    if kind == "add_activity":
        for worker_id in data["workers"]:
            worker = db.get(User, worker_id)
            if not worker or worker.role != "worker" or not db.get(Member, (project.id, worker_id)):
                fail(422, "Activity workers must belong to this project")

    target = None
    if kind in TARGETS:
        target_id = data["target"]
        target = next((e for e in records if e.id == target_id and e.kind == TARGETS[kind]), None)
        if not target:
            fail(404, "Target record unavailable")
        if kind != "update_meal_batch" and matching(records, kind, target_id):
            fail(409, "Target already processed")
        if kind == "respond_overtime" and target.data["worker"] != actor.id:
            fail(403, "Overtime offer belongs to another worker")
        if kind == "decide_attendance" and not matching(records, "check_out", target_id):
            fail(409, "Shift is still open")
        if kind == "decide_plan" and data["accept"]:
            signoff = matching(records, "sign_off_plan", target_id)
            if target.data["requires_engineer_signoff"] and (not signoff or not signoff.data["accept"]):
                fail(409, "Engineer clearance is required")
            if target.data["estimated_cost_paise"] > project.budget_paise:
                fail(409, "Plan exceeds the project budget")
        if kind == "record_arrival":
            approval = matching(records, "decide_purchase", target_id)
            if not approval or not approval.data["accept"]:
                fail(409, "Purchase must be approved")
        if kind == "decide_purchase" and data["accept"] and spent(records) + target.data["cost_paise"] > project.budget_paise:
            fail(409, "Purchase exceeds remaining budget")

    local_now = datetime.now(SITE_ZONE)
    today = local_now.date().isoformat()
    if kind == "submit_engineering_roadmap" and any(
        item["starts_on"] > item["ends_on"] for item in data["milestones"]
    ):
        fail(422, "A milestone cannot end before it starts")
    if kind == "record_provider_rate":
        if data["valid_through"] < today:
            fail(422, "Provider rate is already expired")
        if data["category"] == "food" and normalized(data["unit"]) != "meal":
            fail(422, "Food rates must be priced per meal")
    if kind == "draft_purchase":
        purchase_price(data, records, today)
    if kind == "decide_purchase" and data["accept"] and target.data.get("rate"):
        if target.data["rate"] not in {quote.id for quote in active_rates(records, today)}:
            fail(409, "The draft quote has changed or expired. Create a new purchase draft.")
    minute = local_now.hour * 60 + local_now.minute + 1
    if kind == "update_equipment":
        assets, _ = equipment_state(db, project, today)
        label = normalized(data["equipment"])
        if any(label in {asset["id"], normalized(asset["tag"]), normalized(asset["name"])}
               for asset in assets.values()):
            fail(409, "Use the registered asset status workflow for this equipment")
    if kind in {"start_lunch", "end_lunch"}:
        shift = active_shift(records, actor.id)
        if not shift:
            fail(409, "Check in before recording a lunch break")
        if bool(open_lunch(records, shift)) == (kind == "start_lunch"):
            fail(409, "Lunch is already active" if kind == "start_lunch" else "No active lunch break")
        data["target"] = shift.id
    if kind in EQUIPMENT_COMMANDS:
        check_equipment(db, project, kind, data, today, minute, records)
    if kind in SCHEDULING_COMMANDS:
        check_schedule(db, project, records, kind, data, target, today, minute, SITE_ZONE, spent(records))
    if kind in MEAL_ACTIONS:
        check_meal(kind, data, records, actor, target, today)
    if kind == "approve_meal_batch":
        meal_price(data, records)
        if spent(records) + data.get("cost_paise", 0) > project.budget_paise:
            fail(409, "Meal batch exceeds remaining budget")
    if kind in OVERTIME_ACTIONS:
        check_overtime(kind, data, records, actor, target, today)

    if kind in ("check_in", "check_out"):
        shift = active_shift(records, actor.id)
        if kind == "check_in" and shift:
            fail(409, "Shift already open")
        if kind == "check_out":
            if not shift:
                fail(409, "No open shift")
            if open_lunch(records, shift):
                fail(409, "End your lunch break before checking out")
            data["target"] = shift.id
            location = db.get(ShiftLocation, (project.id, actor.id))
            if location:
                db.delete(location)

    if kind == "verify_work":
        assignment = next((e for e in records if e.id == data["assignment"] and e.kind == "assign_work"), None)
        if not assignment:
            fail(404, "Assignment unavailable")
        if assignment.data["day"] > today:
            fail(409, "Cannot verify future work")
        if any(e.kind == kind and e.data["assignment"] == assignment.id for e in records):
            fail(409, "Work already verified")
        data["day"] = assignment.data["day"]
    if kind == "assign_work":
        approval = matching(records, "decide_plan", data["plan"])
        if not approval or not approval.data["accept"]:
            fail(409, "Assignment requires an approved plan")
        if any(e.kind == "add_activity" and e.data["plan"] == data["plan"] for e in records):
            fail(409, "Use activity allocation for this resource-controlled plan")
    if kind == "request_report" and data["day"] > today:
        fail(422, "Cannot report on a future day")
    if kind in {"record_payment", "record_site_expense"}:
        if any(e.kind in {"record_payment", "record_site_expense"} and
               e.data["external_reference"] == data["external_reference"] for e in records):
            fail(409, "Payment reference already recorded")
        if spent(records) + data["amount_paise"] > project.budget_paise:
            fail(409, "Payment exceeds remaining budget")

    record = Event(project=project.id, actor=actor.id, request_id=request_id, kind=kind, data=data)
    db.add(record)
    db.flush()
    if kind in EQUIPMENT_COMMANDS:
        persist_equipment(db, project, record)
    if kind in SCHEDULING_COMMANDS:
        persist_schedule(db, project, record)
    if kind == "request_report":
        planning_day = max(today, (date.fromisoformat(data["day"]) + timedelta(days=1)).isoformat())
        fleet, _ = equipment_state(db, project, data["day"], lock=True)
        adaptive = None
        status = project_status(records)
        if status == "active":
            adaptive = recommend(db, project, records, planning_day, SITE_ZONE, spent(records))
            adaptive.pop("equipment")
            for entry in adaptive["proposed"]:
                entry.pop("operators")
            for entry in adaptive["blocked"] + adaptive["committed"]:
                entry["blocks"]["workers_unavailable"] = len(entry["blocks"]["workers_unavailable"])
        db.add(Report(event=record.id))
        db.add(ReportInput(event=record.id, context={
            "project": {"id": project.id, "name": project.name, "site": project.site, "budget_paise": project.budget_paise},
            "confirmed_by_name": actor.name,
            "equipment": list(fleet.values()),
            "adaptive": adaptive,
            "project_status": status,
        }))
    return record


def visible_event(actor, record, records):
    if actor.role == "engineer":
        return record.kind not in MEAL_ACTIONS | OVERTIME_ACTIONS | {
            "check_in", "check_out", "start_lunch", "end_lunch", "decide_attendance", "record_payment",
            "record_site_expense",
            "verify_operator", "set_worker_availability",
        }
    if actor.role == "contractor":
        return True
    if record.actor == actor.id or record.data.get("worker") == actor.id:
        return True
    if record.kind in {"add_activity", "allocate_activity"} and actor.id in record.data["workers"]:
        return True
    return record.kind in {"decide_meal", "decide_attendance", "decide_overtime_request"} and any(
        source.id == record.data["target"] and source.actor == actor.id for source in records
    )


def serialize(record):
    return {"id": record.id, "actor": record.actor, "kind": record.kind,
            "data": record.data, "created": record.created.replace(tzinfo=timezone.utc)
            if record.created.tzinfo is None else record.created.astimezone(timezone.utc)}
