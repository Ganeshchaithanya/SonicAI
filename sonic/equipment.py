from datetime import date, timezone

from fastapi import HTTPException
from sqlalchemy import select

from .db import EquipmentAsset, EquipmentBooking, Event, ProjectEquipment, User

TIMELINE = {"set_equipment_status", "inspect_equipment", "report_equipment_fault", "record_equipment_usage",
            "configure_equipment_operator"}
EQUIPMENT_COMMANDS = TIMELINE | {"register_equipment", "attach_equipment", "book_equipment"}
OUTAGE = {"broken", "maintenance", "unavailable", "returned"}


def normalized(text):
    return " ".join(text.casefold().split())


def reject(code, detail):
    raise HTTPException(code, detail)


def linked_assets(db, project_id, lock=False):
    query = (select(EquipmentAsset).join(ProjectEquipment, ProjectEquipment.equipment == EquipmentAsset.id)
             .where(ProjectEquipment.project == project_id).order_by(EquipmentAsset.id))
    if lock:
        query = query.with_for_update(of=EquipmentAsset)
    return {asset.id: asset for asset in db.scalars(query)}


def equipment_state(db, project, day, *, lock=False):
    assets = linked_assets(db, project.id, lock)
    if not assets:
        return {}, []
    registrations = {e.id: e for e in db.scalars(select(Event).where(Event.id.in_(assets)))}
    rows = db.scalars(select(Event).where(
        Event.kind.in_(TIMELINE), Event.data["asset"].as_string().in_(assets)
    ).order_by(Event.number))
    history = {asset_id: [] for asset_id in assets}
    for row in rows:
        history[row.data["asset"]].append(row)
    bookings = list(db.scalars(select(EquipmentBooking).where(
        EquipmentBooking.equipment.in_(assets), EquipmentBooking.day == day
    ).order_by(EquipmentBooking.start, EquipmentBooking.event)))
    state = {}
    for asset_id, original in registrations.items():
        timeline = history[asset_id]
        updates = [row for row in timeline if row.kind == "set_equipment_status"]
        status = updates[-1] if updates else original
        outage = max((row.number for row in [original, *updates]
                      if row.data["availability"] in OUTAGE), default=0)
        inspections = [row for row in timeline if row.kind == "inspect_equipment"]
        inspection = inspections[-1] if inspections else None
        resolved = {fault for row in inspections if row.data["result"] == "passed"
                    for fault in row.data["resolves"]}
        faults = [row for row in timeline if row.kind == "report_equipment_fault" and row.id not in resolved]
        requirement = next((row for row in reversed(timeline) if row.kind == "configure_equipment_operator"), original)
        usage = [row for row in timeline if row.kind == "record_equipment_usage" and row.data["day"] == day]
        availability = status.data["availability"]
        location = status.data["location"]
        rental = original.data.get("rental")
        reason = []
        if availability != "available":
            reason.append(availability.replace("_", " "))
        if normalized(location) != normalized(project.site):
            reason.append("equipment is at another location")
        if rental and rental["return_by"] < day:
            reason.append("rental return date has passed")
        if any(row.data["safety_defect"] for row in faults):
            reason.append("unresolved safety defect")
        if not requirement.data.get("required_qualification") and not requirement.data.get("operator_not_required"):
            reason.append("operator requirements unassessed")
        if not inspection or inspection.data["result"] != "passed" or inspection.number <= outage:
            reason.append("passing inspection required")
        elif inspection.data["valid_through"] < day:
            reason.append("inspection expired")
        service = inspection.data.get("next_service") if inspection else None
        if service and service <= day:
            reason.append("service due")

        recovery, outage_started = [], None
        for event in [original, *updates]:
            if event.data["availability"] in OUTAGE:
                outage_started = outage_started or event
            elif event.data["availability"] == "available" and outage_started:
                clearance = any(i.data["result"] == "passed" and outage_started.number < i.number < event.number
                                for i in inspections)
                if clearance:
                    recovery.append(max(0, (event.created - outage_started.created).total_seconds() / 3600))
                outage_started = None
        state[asset_id] = {
            **original.data,
            "id": asset_id,
            "location": location,
            "availability": availability,
            "expected_restoration": status.data.get("expected_restoration"),
            "required_qualification": requirement.data.get("required_qualification"),
            "operator_not_required": requirement.data.get("operator_not_required", False),
            "status_verified_by": status.actor,
            "status_event": status.id,
            "status_evidence": status.data.get("evidence"),
            "inspection": ({"id": inspection.id, "verified_by": inspection.actor, **inspection.data}
                           if inspection else None),
            "open_faults": [{"id": row.id, "reported_by": row.actor,
                             "safety_defect": row.data["safety_defect"], "observation": row.data["observation"]}
                            for row in faults],
            "readiness_blocks": reason,
            "operating_minutes": sum(row.data["operating_minutes"] for row in usage),
            "downtime_minutes": sum(row.data["downtime_minutes"] for row in usage),
            "operating_cost_paise": sum(row.data["operating_cost_paise"] for row in usage if row.project == project.id),
            "verified_repair_cycles": len(recovery),
            "mean_recorded_recovery_hours": round(sum(recovery) / len(recovery), 2) if recovery else None,
            "inspection_age_days": (max(0, (date.fromisoformat(day) - inspection.created.date()).days)
                                    if inspection else None),
            "rental_days_remaining": ((date.fromisoformat(rental["return_by"]) - date.fromisoformat(day)).days
                                      if rental else None),
        }
    return state, bookings


def check_equipment(db, project, kind, data, today, minute, records):
    if kind == "register_equipment":
        # Serialize tag registration across projects controlled by this owner.
        db.scalar(select(User.id).where(User.id == project.owner).with_for_update())
        if db.scalar(select(EquipmentAsset.id).where(EquipmentAsset.owner == project.owner,
                                                     EquipmentAsset.tag == normalized(data["tag"]))):
            reject(409, "Equipment tag already registered by this contractor")
        if (data["ownership"] == "rented") != (data["rental"] is not None):
            reject(422, "Rental terms are required only for rented equipment")
        if data["required_qualification"] and data["operator_not_required"]:
            reject(422, "Choose a verified qualification requirement or declare that none is required")
        if data["rental"] and data["rental"]["return_by"] < today:
            reject(422, "Rental return date has passed")
        return
    asset = db.scalar(select(EquipmentAsset).where(EquipmentAsset.id == data["asset"],
                                                    EquipmentAsset.owner == project.owner).with_for_update())
    membership = db.get(ProjectEquipment, (project.id, asset.id)) if asset else None
    if not asset or (kind != "attach_equipment" and not membership):
        reject(404, "Equipment unavailable")
    if kind == "attach_equipment":
        if membership:
            reject(409, "Equipment already belongs to the project fleet")
        return
    day = data.get("day", today)
    state, bookings = equipment_state(db, project, day)
    current = state[asset.id]
    if kind == "configure_equipment_operator" and bool(data["required_qualification"]) == data["operator_not_required"]:
        reject(422, "Choose a qualification requirement or explicitly declare that none is required")
    if kind == "set_equipment_status":
        expected = data.get("expected_restoration")
        if expected and (data["availability"] not in OUTAGE or expected < today):
            reject(422, "Restoration date requires an outage and a current or future date")
        if normalized(current["location"]) != normalized(data["location"]):
            if data["availability"] == "available":
                reject(409, "Record the handover as unavailable and inspect equipment at the destination")
            if data["availability"] not in OUTAGE:
                reject(409, "Location changes require an unavailable equipment status")
    if kind == "inspect_equipment":
        if normalized(current["location"]) != normalized(project.site):
            reject(409, "Equipment inspection must be recorded at its current site")
        if data["valid_through"] < today or (data["next_service"] and data["next_service"] <= today):
            reject(422, "Inspection and service dates must be current")
        open_faults = {fault["id"] for fault in current["open_faults"]}
        if data["resolves"] and (data["result"] != "passed" or not set(data["resolves"]) <= open_faults):
            reject(422, "Only a passing inspection can resolve open faults")
    if kind == "record_equipment_usage":
        if day > today or data["operating_minutes"] + data["downtime_minutes"] > 1440:
            reject(422, "Usage requires an observed day and at most 24 combined hours")
        if any(e.kind == kind and e.data["asset"] == asset.id and e.data["day"] == day for e in records):
            reject(409, "A usage record already exists for this equipment, project, and day")
        if (current["operating_minutes"] + current["downtime_minutes"]
                + data["operating_minutes"] + data["downtime_minutes"] > 1440):
            reject(409, "Equipment usage across projects exceeds 24 hours")
    if kind == "book_equipment":
        start, end = data["start_minute"], data["end_minute"]
        if day < today or (day == today and start < minute) or end <= start:
            reject(422, "Enter a future or current day and a positive booking window")
        if current["readiness_blocks"]:
            reject(409, {"equipment": asset.id, "reason": current["readiness_blocks"]})
        if any(row.equipment == asset.id and start < row.end and row.start < end for row in bookings):
            reject(409, "Equipment already booked for part of this window")


def persist_equipment(db, project, record):
    data = record.data
    if record.kind == "register_equipment":
        db.add(EquipmentAsset(id=record.id, home=project.id, owner=project.owner, tag=normalized(data["tag"])))
        db.flush()
        db.add(ProjectEquipment(project=project.id, equipment=record.id))
    elif record.kind == "attach_equipment":
        db.add(ProjectEquipment(project=project.id, equipment=data["asset"]))
    elif record.kind == "book_equipment":
        add_booking(db, record.id, data["asset"], project.id, data)


def add_booking(db, event_id, asset, project, window):
    db.add(EquipmentBooking(event=event_id, equipment=asset, project=project, day=window["day"],
                            start=window["start_minute"], end=window["end_minute"]))


def site_day(timestamp, zone):
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(zone).date().isoformat()
