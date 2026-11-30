from datetime import datetime

from fastapi import HTTPException


MEAL_ACTIONS = {"select_meal", "decline_meal", "decide_meal", "approve_meal_batch", "update_meal_batch"}
OVERTIME_ACTIONS = {"request_overtime", "decide_overtime_request", "offer_overtime", "respond_overtime"}

FULFILLMENT = {
    "approved": {"hotel_accepted", "cancelled"},
    "hotel_accepted": {"preparing", "delivered", "cancelled"},
    "preparing": {"delivered", "cancelled"},
    "delivered": set(),
    "cancelled": set(),
}


def latest(records, kind, target):
    return next((e for e in reversed(records) if e.kind == kind and e.data.get("target") == target), None)


def conflict(detail):
    raise HTTPException(409, detail)


def meal_preference(records, worker, day):
    return next((e for e in reversed(records) if e.actor == worker and e.data.get("day") == day
                 and e.kind in {"select_meal", "decline_meal"}), None)


def check_meal(kind, data, records, actor, target, today):
    if kind in {"select_meal", "decline_meal"}:
        if data["day"] < today:
            conflict("Meal date has passed")
        prior = meal_preference(records, actor.id, data["day"])
        decision = latest(records, "decide_meal", prior.id) if prior else None
        if decision and decision.data["accept"]:
            conflict("Meal selection is already approved")
        if prior and prior.kind == kind and prior.data == data:
            conflict("Meal preference is already recorded")
    elif kind == "decide_meal":
        current = meal_preference(records, target.actor, target.data["day"])
        if current.id != target.id or target.data["day"] < today:
            conflict("Meal selection is no longer pending")
    elif kind == "approve_meal_batch":
        wanted = set(data["selections"])
        if len(wanted) != len(data["selections"]):
            conflict("Meal batch contains duplicate selections")
        if any(wanted.intersection(e.data["selections"]) for e in records if e.kind == kind):
            conflict("A meal selection is already assigned to a batch")
        selected = [e for e in records if e.id in wanted and e.kind == "select_meal"]
        decisions = [latest(records, "decide_meal", e.id) for e in selected]
        if len(selected) != len(wanted) or any(not d or not d.data["accept"] for d in decisions):
            conflict("Every batch selection must be approved")
        days = {e.data["day"] for e in selected}
        if len(days) != 1 or min(days) < today:
            conflict("A batch requires one current or future service date")
        data["day"] = days.pop()
    elif kind == "update_meal_batch":
        prior = latest(records, kind, target.id)
        current = prior.data["status"] if prior else "approved"
        if data["status"] not in FULFILLMENT[current]:
            conflict("Invalid meal fulfillment transition")
        if prior and prior.data["provider_reference"] != data["provider_reference"]:
            conflict("Provider reference does not match the batch")


def check_overtime(kind, data, records, actor, target, today):
    if kind in {"request_overtime", "offer_overtime"}:
        day = data["day"]
        worker = data.get("worker", actor.id)
        if day < today:
            conflict("Overtime date has passed")
        if any(e.kind == kind and e.data.get("worker", e.actor) == worker and e.data["day"] == day
               for e in records):
            conflict("Overtime record already exists for this worker and day")
    elif kind == "respond_overtime" and data["accept"] and target.data["day"] < today:
        conflict("Overtime offer has expired")


def meal_status(record, records):
    current = meal_preference(records, record.actor, record.data["day"])
    if current.id != record.id:
        return "superseded"
    if record.kind == "decline_meal":
        return "declined"
    decision = latest(records, "decide_meal", record.id)
    if decision is None:
        return "pending"
    if not decision.data["accept"]:
        return "rejected"
    batch = next((e for e in records if e.kind == "approve_meal_batch" and record.id in e.data["selections"]), None)
    update = latest(records, "update_meal_batch", batch.id) if batch else None
    return update.data["status"] if update else "approved"


def overtime_status(record, records, site_zone):
    decision_kind = "respond_overtime" if record.kind == "offer_overtime" else "decide_overtime_request"
    decision = latest(records, decision_kind, record.id)
    if decision:
        return "accepted" if decision.data["accept"] else "declined"
    if record.data["day"] < datetime.now(site_zone).date().isoformat():
        return "expired"
    return "pending"
