from collections import Counter, defaultdict
from datetime import datetime

from ortools.sat.python import cp_model
from sqlalchemy import delete

from .db import EquipmentBooking
from .equipment import add_booking, equipment_state, normalized, reject, site_day

SHIFT_START = 480
SHIFT_END = 1020
SCHEDULING_COMMANDS = {
    "add_activity", "allocate_activity", "cancel_allocation", "cancel_equipment_booking",
    "verify_activity", "record_material", "verify_operator", "set_worker_availability",
}


def active_allocations(records):
    cancelled = {e.data["target"] for e in records if e.kind == "cancel_allocation"}
    return {e.data["target"]: e for e in records if e.kind == "allocate_activity" and e.id not in cancelled}


def verified_activities(records):
    return {e.data["activity"]: e for e in records if e.kind == "verify_activity"}


def rental_quote(asset, duration):
    rental = asset["rental"]
    if not rental:
        return None
    rate = rental["rate_paise"]
    return {"asset": asset["id"], "unit": rental["unit"],
            "paise": (rate * duration + 59) // 60 if rental["unit"] == "hour" else rate}


def rental_commitments(records):
    daily = {}
    hourly = 0
    for allocation in active_allocations(records).values():
        for quote in allocation.data.get("rental", []):
            if quote["unit"] == "day":
                daily[(allocation.data["day"], quote["asset"])] = quote["paise"]
            else:
                hourly += quote["paise"]
    return hourly + sum(daily.values()), set(daily)


def inventory(records, skip_activity=None):
    stock, reserved = Counter(), Counter()
    verified = verified_activities(records)
    for row in records:
        if row.kind == "record_material":
            delta = row.data["quantity"] if row.data["direction"] == "received" else -row.data["quantity"]
            stock[row.data["sku"]] += delta
        elif row.kind == "verify_activity":
            stock.subtract(row.data["materials"])
    for activity, allocation in active_allocations(records).items():
        if activity not in verified and activity != skip_activity:
            reserved.update(allocation.data["materials"])
    return stock, reserved


def roster(records, day, zone):
    available = {}
    for row in records:
        if row.kind == "check_in" and site_day(row.created, zone) == day:
            available[row.actor] = True
        elif row.kind == "check_out" and site_day(row.created, zone) == day:
            available[row.actor] = False
        elif row.kind == "set_worker_availability" and row.data["day"] == day:
            available[row.data["worker"]] = row.data["available"]
    # A return to an already checked-out shift requires a fresh roster entry or check-in.
    return {worker for worker, value in available.items() if value}


def qualification_index(records, day):
    credentials = {}
    for row in records:
        if row.kind == "verify_operator":
            credentials[(row.data["worker"], normalized(row.data["qualification"]))] = row.data["valid_through"]
    return {key for key, valid_through in credentials.items() if valid_through >= day}


def select_operators(activity, assets, qualified):
    candidates = {}
    for asset in activity.data["equipment"]:
        if asset in assets and (qualification := assets[asset]["required_qualification"]):
            candidates[asset] = [worker for worker in activity.data["workers"]
                                 if (worker, normalized(qualification)) in qualified]
    matched = {}

    def match(asset, visited):
        for worker in candidates[asset]:
            if worker in visited:
                continue
            visited.add(worker)
            if worker not in matched or match(matched[worker], visited):
                matched[worker] = asset
                return True
        return False

    unstaffed = [asset for asset in candidates if not match(asset, set())]
    return {asset: worker for worker, asset in matched.items()}, unstaffed


def activity_readiness(activity, assets, completed, crew, qualifications, stock, reserved):
    data = activity.data
    equipment_blocks = {asset: assets[asset]["readiness_blocks"] if asset in assets else ["asset unavailable"]
                        for asset in data["equipment"] if asset not in assets or assets[asset]["readiness_blocks"]}
    operators, unstaffed = select_operators(activity, assets, qualifications)
    material_shortfall = {sku: quantity - max(0, stock[sku] - reserved[sku])
                          for sku, quantity in data["materials"].items() if stock[sku] - reserved[sku] < quantity}
    blocks = {
        "equipment": equipment_blocks,
        "qualified_operator_required": unstaffed,
        "workers_unavailable": [worker for worker in data["workers"] if worker not in crew],
        "predecessors_unverified": [task for task in data["predecessors"] if task not in completed],
        "material_shortfall": material_shortfall,
    }
    return blocks, operators


def approved_activities(records):
    approved = {e.data["target"] for e in records if e.kind == "decide_plan" and e.data["accept"]}
    return [e for e in records if e.kind == "add_activity" and e.data["plan"] in approved]


def describe(activity):
    return {"activity": activity.id, "title": activity.data["title"], "planned_day": activity.data["planned_day"]}


def recommend(db, project, records, day, zone, committed_paise):
    assets, bookings = equipment_state(db, project, day)
    crew = roster(records, day, zone)
    credentials = qualification_index(records, day)
    completed = verified_activities(records)
    allocations = active_allocations(records)
    stock, reserved = inventory(records)
    _, paid_days = rental_commitments(records)
    local_now = datetime.now(zone)
    first_start = SHIFT_START
    if day == local_now.date().isoformat():
        first_start = max(SHIFT_START, local_now.hour * 60 + local_now.minute + 1)
    equipment_calendar = defaultdict(list)
    worker_calendar = defaultdict(list)
    for booking in bookings:
        equipment_calendar[booking.equipment].append((booking.start, booking.end))
    for allocation in allocations.values():
        if allocation.data["day"] == day:
            for worker in allocation.data["workers"]:
                worker_calendar[worker].append((allocation.data["start_minute"], allocation.data["end_minute"]))

    blocked, candidates, committed, deferred = [], [], [], []
    pending = [activity for activity in approved_activities(records) if activity.id not in completed]
    for activity in pending:
        if activity.id in allocations:
            booking = allocations[activity.id]
            if booking.data["day"] <= day:
                own_stock, other_reserved = inventory(records, skip_activity=activity.id)
                blocks, operators = activity_readiness(
                    activity, assets, completed, crew, credentials, own_stock, other_reserved
                )
                committed.append({**describe(activity), "allocation": booking.id, "day": booking.data["day"],
                                  "start_minute": booking.data["start_minute"], "end_minute": booking.data["end_minute"],
                                  "requires_review": any(blocks.values()) or operators != booking.data["operators"]
                                  or booking.data["day"] < day, "blocks": blocks})
            continue
        if activity.data["planned_day"] > day:
            continue
        blocks, operators = activity_readiness(activity, assets, completed, crew, credentials, stock, reserved)
        if any(blocks.values()):
            blocked.append({**describe(activity), "blocks": blocks})
        elif first_start + activity.data["duration_minutes"] > SHIFT_END:
            deferred.append({**describe(activity), "reason": "insufficient time remaining in the planning shift"})
        else:
            candidates.append((activity, operators))

    model = cp_model.CpModel()
    equipment_intervals = defaultdict(list)
    worker_intervals = defaultdict(list)
    material_demand = defaultdict(list)
    daily_rent = defaultdict(list)
    rental_cost = []
    decisions = []
    for index, (activity, operators) in enumerate(candidates):
        data = activity.data
        duration = data["duration_minutes"]
        selected = model.new_bool_var(f"selected_{index}")
        start = model.new_int_var(first_start, SHIFT_END - duration, f"start_{index}")
        interval = model.new_optional_fixed_size_interval_var(start, duration, selected, f"activity_{index}")
        decisions.append((activity, operators, selected, start))
        for asset_id in data["equipment"]:
            equipment_intervals[asset_id].append(interval)
            quote = rental_quote(assets[asset_id], duration)
            if quote and quote["unit"] == "hour":
                rental_cost.append(quote["paise"] * selected)
            elif quote and (day, asset_id) not in paid_days:
                daily_rent[(asset_id, quote["paise"])].append(selected)
        for worker in data["workers"]:
            worker_intervals[worker].append(interval)
        for sku, quantity in data["materials"].items():
            material_demand[sku].append(quantity * selected)

    # Merge existing busy windows before adding them to no-overlap. This also handles
    # overlapping historical inputs without making every new recommendation infeasible.
    for calendar, intervals in ((equipment_calendar, equipment_intervals), (worker_calendar, worker_intervals)):
        for resource, options in intervals.items():
            merged = []
            for start, end in sorted(calendar[resource]):
                if merged and start <= merged[-1][1]:
                    merged[-1][1] = max(end, merged[-1][1])
                else:
                    merged.append([start, end])
            busy = [model.new_fixed_size_interval_var(start, end - start, "committed") for start, end in merged]
            model.add_no_overlap(options + busy)
    for sku, quantities in material_demand.items():
        model.add(sum(quantities) <= max(stock[sku] - reserved[sku], 0))
    for (asset_id, rate), selected in daily_rent.items():
        used = model.new_bool_var(f"rental_{asset_id}")
        model.add_max_equality(used, selected)
        rental_cost.append(rate * used)
    headroom = max(0, project.budget_paise - committed_paise)
    model.add(sum(rental_cost) <= headroom)

    # Priority takes precedence over start time. Earlier starts break ties.
    priority_weight = SHIFT_END * (len(decisions) + 1)
    model.maximize(sum(priority_weight * activity.data["priority"] * selected - start
                       for activity, _, selected, start in decisions))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 2
    solver.parameters.num_search_workers = 1
    result = solver.solve(model)
    scheduled = []
    solution = result in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    for activity, operators, selected, start in decisions:
        if not solution or not solver.boolean_value(selected):
            deferred.append({**describe(activity), "reason": "resource, stock, budget, or shift capacity"
                             if solution else "optimizer returned no feasible result"})
            continue
        minute = solver.value(start)
        scheduled.append({**describe(activity), "start_minute": minute,
                          "end_minute": minute + activity.data["duration_minutes"], "operators": operators})
    scheduled.sort(key=lambda entry: entry["start_minute"])
    equipment_blocked = [entry for entry in blocked
                         if entry["blocks"]["equipment"] or entry["blocks"]["qualified_operator_required"]]
    rooted = {entry["activity"] for entry in equipment_blocked}
    rooted.update(entry["activity"] for entry in committed if entry["blocks"]["equipment"]
                  or entry["blocks"]["qualified_operator_required"])
    impacted = set(rooted)
    # Plans only reference earlier activities, so one pass follows every dependency chain.
    for activity in pending:
        if impacted.intersection(activity.data["predecessors"]):
            impacted.add(activity.id)
    by_id = {activity.id: activity for activity in pending}
    delayed_materials = Counter()
    proposed_materials = Counter()
    for task_id in impacted:
        delayed_materials.update(by_id[task_id].data["materials"])
    for task in scheduled:
        proposed_materials.update(by_id[task["activity"]].data["materials"])
    shortfalls = Counter()
    for entry in blocked:
        if entry["blocks"]["material_shortfall"]:
            for sku, quantity in entry["blocks"]["material_shortfall"].items():
                shortfalls[sku] = max(shortfalls[sku], quantity)
    pending_risk = [entry for entry in committed if entry["requires_review"]]
    capacity = len(scheduled) + len(committed) - len(pending_risk)
    # Projection is only provided when all remaining activities can fit this shift.
    completion = day if solution and capacity == len(pending) and pending else None
    earliest_remaining = max((entry.data["planned_day"] for entry in pending), default=None)
    chain_minutes = {}
    for activity in pending:
        chain_minutes[activity.id] = activity.data["duration_minutes"] + max(
            (chain_minutes.get(dep, 0) for dep in activity.data["predecessors"]), default=0
        )
    return {
        "day": day,
        "solver": solver.status_name(result),
        "proposed": scheduled,
        "blocked": blocked,
        "deferred": deferred,
        "committed": committed,
        "equipment_blocked_activities": len(equipment_blocked),
        "equipment_dependency_exposure": [describe(activity) for activity in pending if activity.id in impacted],
        "material_demand_delayed_by_equipment": dict(delayed_materials),
        "material_demand_for_proposed_work": dict(proposed_materials),
        "material_shortfall_per_activity_max": dict(shortfalls),
        "proposed_equipment_rental_paise": int(solver.value(sum(rental_cost))) if solution and rental_cost else 0,
        "forecast": {
            "remaining_approved_activities": len(pending),
            "shift_capacity_estimate": capacity if solution else None,
            "completion_date": completion,
            "not_before_date": earliest_remaining,
            "critical_path_minimum_work_minutes": max(chain_minutes.values(), default=0),
            "schedule_risk": "at_risk" if blocked or deferred or pending_risk
            else "future_work_unassessed" if capacity < len(pending) else "no_blocks_identified",
            "method": "equipment_checked_one_shift_scenario",
        },
        "equipment": list(assets.values()),
        "verified_material_balance": dict(stock),
        "reserved_materials": dict(reserved),
    }


def check_schedule(db, project, records, kind, data, target, today, minute, zone, committed_paise):
    if kind == "verify_operator":
        if data["valid_through"] < today:
            reject(422, "Operator qualification has expired")
    if kind == "set_worker_availability" and data["day"] < today:
        reject(422, "Worker availability requires a current or future date")
    if kind == "record_material":
        stock, reserved = inventory(records)
        if data["direction"] == "consumed" and stock[data["sku"]] - reserved[data["sku"]] < data["quantity"]:
            reject(409, "Insufficient unreserved stock")
    if kind == "add_activity":
        plan = next((row for row in records if row.kind == "draft_plan" and row.id == data["plan"]), None)
        if not plan:
            reject(404, "Plan unavailable")
        siblings = [row for row in records if row.kind == "add_activity" and row.data["plan"] == plan.id]
        if len(siblings) >= 100:
            reject(409, "Plan activity limit reached")
        if any(row.kind == "decide_plan" and row.data["target"] == plan.id for row in records):
            reject(409, "Activities must be defined before the plan decision")
        if any(len(values) != len(set(values)) for values in
               (data["equipment"], data["workers"], data["predecessors"])):
            reject(422, "An activity cannot repeat equipment, workers, or predecessors")
        if not set(data["predecessors"]) <= {row.id for row in siblings}:
            reject(422, "Predecessors must be existing activities in this plan")
        assets, _ = equipment_state(db, project, data["planned_day"])
        if not set(data["equipment"]) <= assets.keys():
            reject(422, "Activity equipment must be registered and linked to this project")
    if kind == "allocate_activity":
        if data["day"] < max(today, target.data["planned_day"]):
            reject(422, "Use a current or future date on or after the planned day")
        if target.id not in {row.id for row in approved_activities(records)}:
            reject(409, "Activity requires an approved plan")
        allocations = active_allocations(records)
        completed = verified_activities(records)
        if target.id in allocations or target.id in completed:
            reject(409, "Activity is already allocated or verified")
        day = data["day"]
        assets, bookings = equipment_state(db, project, day, lock=True)
        stock, reserved = inventory(records)
        blocks, operators = activity_readiness(target, assets, completed, roster(records, day, zone),
                                               qualification_index(records, day), stock, reserved)
        if any(blocks.values()):
            reject(409, {"activity": target.id, "blocks": blocks})
        start, end = data["start_minute"], data["start_minute"] + target.data["duration_minutes"]
        if day == today and start < minute:
            reject(422, "Allocation must start in the future")
        if end > SHIFT_END:
            reject(422, "Allocation extends beyond the planning shift")
        if any(row.equipment in target.data["equipment"] and start < row.end and row.start < end
               for row in bookings):
            reject(409, "Equipment is already booked for part of this window")
        workers = set(target.data["workers"])
        if any(e.data["day"] == day and workers.intersection(e.data["workers"])
               and start < e.data["end_minute"] and e.data["start_minute"] < end for e in allocations.values()):
            reject(409, "A worker is already allocated for part of this window")
        rental = [quote for asset in target.data["equipment"]
                  if (quote := rental_quote(assets[asset], target.data["duration_minutes"]))]
        _, paid_days = rental_commitments(records)
        incremental = sum(q["paise"] for q in rental if q["unit"] == "hour" or (day, q["asset"]) not in paid_days)
        if committed_paise + incremental > project.budget_paise:
            reject(409, "Equipment rental estimate exceeds remaining budget")
        data.update(end_minute=end, workers=target.data["workers"], operators=operators,
                    equipment=target.data["equipment"], rental=rental, materials=target.data["materials"])
    if kind == "cancel_allocation" and target.data["target"] in verified_activities(records):
        reject(409, "Verified activity cannot be cancelled")
    if kind == "verify_activity":
        activity = target.data["target"]
        if (target.data["day"] > today or active_allocations(records).get(activity) != target
                or activity in verified_activities(records)):
            reject(409, "Verification requires a current or past active allocation")
        data.update(activity=activity, day=target.data["day"], materials=target.data["materials"])


def persist_schedule(db, project, record):
    if record.kind == "allocate_activity":
        for asset in record.data["equipment"]:
            add_booking(db, record.id, asset, project.id, record.data)
    elif record.kind in {"cancel_allocation", "cancel_equipment_booking"}:
        db.execute(delete(EquipmentBooking).where(EquipmentBooking.event == record.data["target"]))
