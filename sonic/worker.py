import logging
from datetime import timezone
from time import sleep

from sqlalchemy import delete, select

from .db import Event, Report, ReportInput, Session, ShiftLocation, now
from .equipment import OUTAGE, site_day
from .operations import LOCATION_TTL, SITE_ZONE, events, spent
from .scheduling import rental_commitments


def utc(timestamp):
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def build_snapshot(request, records, context=None):
    records = [e for e in records if e.number < request.number]
    context = context or {}
    day = request.data["day"]
    by_id = {e.id: e for e in records}
    activity = {e.id: e.data["title"] for e in records if e.kind == "add_activity"}
    legacy_equipment, counts, verified = {}, {}, []
    work_today = [e for e in records if site_day(e.created, SITE_ZONE) == day]
    for event in records:
        if event.kind == "update_equipment":
            legacy_equipment[event.data["equipment"]] = event.data["status"]
        if event.kind not in {"verify_work", "verify_activity"}:
            continue
        work_day = event.data["day"]
        counts[work_day] = counts.get(work_day, 0) + 1
        if work_day != day:
            continue
        assignment = by_id.get(event.data.get("assignment"))
        label = activity.get(event.data.get("activity"), assignment.data["task"] if assignment else "Verified work")
        verified.append({"id": event.id, "work": label, **event.data})

    checks = [e for e in records if e.kind == "check_in" and site_day(e.created, SITE_ZONE) == day]
    approved = {e.data["target"] for e in records if e.kind == "decide_attendance" and e.data["accept"]}
    checkouts = {e.data["target"]: e for e in records if e.kind == "check_out"}
    worked = sum(int((utc(checkouts[c.id].created) - utc(c.created)).total_seconds() // 60)
                 for c in checks if c.id in approved and c.id in checkouts)

    deliveries = []
    for event in work_today:
        if event.kind == "record_arrival" and (purchase := by_id.get(event.data["target"])):
            deliveries.append({"item": purchase.data["item"], "ordered_quantity": purchase.data["quantity"],
                               "unit": purchase.data["unit"], "evidence": event.data["evidence"]})

    equipment = context.get("equipment", [])
    equipment_cost = sum(e.data["operating_cost_paise"] for e in records
                         if e.kind == "record_equipment_usage" and e.data["day"] == day)
    last_day = max((key for key in counts if key <= day), default=None)
    return {
        "report_id": request.id,
        "confirmed_by": request.actor,
        "confirmed_by_name": context.get("confirmed_by_name"),
        "confirmed_at": utc(request.created).isoformat(),
        "day": day,
        "project": context.get("project", {}),
        "project_status": context.get("project_status"),
        "site_diary": {key: request.data[key] for key in
                       ("work_performed", "resources_used", "dictated_notes",
                        "executive_summary", "weather_am", "weather_pm", "observations", "delays",
                        "safety_observations", "change_notes") if request.data.get(key)},
        "verified_work": verified,
        "worker_attendance": {"workers_checked_in": len({check.actor for check in checks}),
                              "approved_shifts": sum(check.id in approved for check in checks),
                              "approved_shift_minutes": worked},
        "equipment_at_report_request": legacy_equipment,
        "equipment": equipment,
        "equipment_features": {
            "registered_assets": len(equipment),
            "unavailable_assets": sum(asset["availability"] in OUTAGE for asset in equipment),
            "assets_with_readiness_blocks": sum(bool(asset["readiness_blocks"]) for asset in equipment),
            "recorded_operating_minutes": sum(asset["operating_minutes"] for asset in equipment),
            "recorded_downtime_minutes": sum(asset["downtime_minutes"] for asset in equipment),
        },
        "materials": {
            "movement": [e.data for e in work_today if e.kind == "record_material"],
            "consumed_by_verified_activities": [
                {"work": row["work"], "materials": row["materials"]} for row in verified if row.get("materials")
            ],
            "arrivals": deliveries,
        },
        "financials": {
            "equipment_operating_paise_for_day": equipment_cost,
            "estimated_allocated_rental_paise": rental_commitments(records)[0],
            "recorded_worker_payments_paise_for_day": sum(e.data["amount_paise"] for e in work_today
                                                        if e.kind == "record_payment"),
        },
        "committed_paise_at_report_request": spent(records),
        "adaptive": context.get("adaptive"),
        "forecast": {
            "method": "last_observed_day",
            "metric": "verified_work_records_per_day",
            "baseline_day": last_day,
            "next_day_estimate": counts.get(last_day),
        },
    }


def process_one():
    with Session.begin() as db:
        db.execute(delete(ShiftLocation).where(ShiftLocation.updated <= now() - LOCATION_TTL))
        report = db.scalar(select(Report).where(Report.snapshot.is_(None))
                           .order_by(Report.event).limit(1).with_for_update(skip_locked=True))
        if not report:
            return False
        request = db.scalar(select(Event).where(Event.id == report.event))
        inputs = db.get(ReportInput, report.event)
        report.snapshot = build_snapshot(request, events(db, request.project), inputs.context if inputs else None)
        return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            if process_one():
                continue
        except Exception:
            logging.exception("Report worker failed")
        sleep(2)
