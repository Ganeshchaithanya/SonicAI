"""Start the local SonicAI preview with an isolated sample project."""
import argparse
import os
from datetime import datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Event as StopSignal, Lock, Thread
from uuid import uuid4


def serve(port, folder, host="127.0.0.1"):
    os.environ["DATABASE_URL"] = "sqlite:///" + (Path(folder) / "preview.db").as_posix()
    os.environ["SONIC_PREVIEW_LIMITS"] = "1"
    import uvicorn
    from fastapi import HTTPException, Request, Response

    from .api import app
    from .db import Base, Session, UserDetails, WorkerListing, create_user, engine
    from .worker import process_one

    Base.metadata.create_all(engine)
    with Session.begin() as db:
        candidate, _ = create_user(db, "Lakshmi Shetty", "worker", "en-IN")
        db.add_all([
            UserDetails(user=candidate.id, trade="Mason", region="Mysuru"),
            WorkerListing(user=candidate.id),
        ])

    sessions = {}
    sessions_lock = Lock()

    @app.post("/preview/session/{role}", include_in_schema=False)
    def preview_login(role: str, request: Request, response: Response):
        if role not in {"contractor", "worker", "engineer"}:
            raise HTTPException(404, "Unknown preview role")
        cookie = "sonic_demo_session"
        key = request.cookies.get(cookie)
        with sessions_lock:
            tokens = sessions.get(key)
            if tokens is None:
                key = token_urlsafe(32)
                tokens = seed_project()
                sessions[key] = tokens
                response.set_cookie(cookie, key, httponly=True, secure=request.url.scheme == "https",
                                    samesite="lax")
        response.headers["Cache-Control"] = "no-store"
        return {"token": tokens[role]}

    @app.get("/preview", include_in_schema=False)
    def preview_status():
        return {"enabled": True}

    stop = StopSignal()

    def run_reports():
        while not stop.wait(1):
            process_one()

    thread = Thread(target=run_reports, daemon=True)
    thread.start()
    try:
        uvicorn.run(app, host=host, port=port, access_log=False)
    finally:
        stop.set()
        thread.join()
        engine.dispose()


def seed_project():
    from .contracts import Command
    from .db import Member, Project, Session, create_user
    from .operations import SITE_ZONE, execute

    profiles = {"contractor": "Ananya Rao", "worker": "Ravi Kumar", "engineer": "Meera Iyer"}
    tokens = {}
    today = datetime.now(SITE_ZONE).date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    later = (today + timedelta(days=45)).isoformat()
    with Session.begin() as db:
        people = {}
        for role, name in profiles.items():
            people[role], tokens[role] = create_user(db, name, role, "en-IN")
        helper, _ = create_user(db, "Kiran Patel", "worker", "en-IN")
        contractor, worker, engineer = (people[k] for k in profiles)
        project = Project(owner=contractor.id, name="Kaveri Residences", site="Mysuru, Karnataka",
                          budget_paise=250_000_000)
        db.add(project)
        db.flush()
        for person in (worker, engineer, helper):
            db.add(Member(project=project.id, user=person.id))
        db.flush()

        def record(kind, data, actor=contractor):
            return execute(db, project, actor, Command(kind=kind, data=data, request_id=uuid4(), confirmed=True)).id

        assets = {}
        for tag, name, category, capacity in (
            ("MX-01", "Concrete mixer", "Concrete plant", "350 L"),
            ("EX-02", "Excavator", "Earthmoving", "20 t"),
            ("HT-03", "Material hoist", "Lifting plant", "1,000 kg"),
        ):
            asset = record("register_equipment", {
                "tag": tag, "name": name, "category": category, "capacity": capacity,
                "ownership": "owned", "location": project.site, "availability": "available",
                "required_qualification": name + " operator",
            })
            assets[tag] = asset
            record("inspect_equipment", {"asset": asset, "result": "passed",
                                         "certificate": "INS-" + tag, "valid_through": later})
        record("set_equipment_status", {"asset": assets["HT-03"], "availability": "maintenance",
                                        "location": project.site, "evidence": "Routine service log"})
        record("report_equipment_fault", {"asset": assets["MX-01"],
                                          "observation": "Drive guard is loose", "safety_defect": True}, worker)
        record("verify_operator", {"worker": worker.id, "qualification": "Concrete mixer operator",
                                   "certificate": "OP-MX-19", "valid_through": later})

        foundation = record("draft_plan", {"title": "Site establishment", "scope": "Set out the access and staging area",
                                           "estimated_cost_paise": 3_500_000})
        record("sign_off_plan", {"target": foundation, "accept": True, "reason": "Drawings reviewed"}, engineer)
        record("decide_plan", {"target": foundation, "accept": True, "reason": "Released for site work"})
        assignment = record("assign_work", {"plan": foundation, "worker": worker.id,
                                             "day": today.isoformat(), "task": "Check masonry lines on level 01"})
        record("verify_work", {"assignment": assignment, "quantity": 18, "unit": "m²", "evidence": "SL-041"})

        plan = record("draft_plan", {"title": "Podium and ground floor", "scope": "Blockwork and north bay slab",
                                     "estimated_cost_paise": 23_500_000})
        for name, ids, mats, priority in (
            ("Continue east-wall blockwork", [], {"BLOCK-190MM": 60}, 2),
            ("Cast north bay slab", [assets["MX-01"]], {"CEMENT-OPC53-BAG": 25}, 3),
            ("Prepare door openings", [], {}, 1),
        ):
            record("add_activity", {"plan": plan, "title": name, "planned_day": tomorrow, "workers": [worker.id],
                                    "duration_minutes": 120, "equipment": ids, "materials": mats, "priority": priority})
        record("sign_off_plan", {"target": plan, "accept": True, "reason": "Scope reviewed"}, engineer)
        record("decide_plan", {"target": plan, "accept": True, "reason": "Approved site sequence"})
        record("set_worker_availability", {"worker": worker.id, "day": tomorrow, "available": True})
        for sku, quantity in (("BLOCK-190MM", 340), ("CEMENT-OPC53-BAG", 96)):
            record("record_material", {"sku": sku, "direction": "received", "quantity": quantity, "evidence": "GRN-038"})

        record("check_in", {}, helper)
        record("check_out", {}, helper)
        record("select_meal", {"day": today.isoformat(), "choice": "Vegetarian thali", "quantity": 1}, worker)
        record("record_provider_rate", {"category": "food", "provider": "Kaveri Kitchen",
                                         "item": "Vegetarian thali", "unit": "meal", "unit_paise": 8500,
                                         "quote_reference": "DEMO-FOOD-01", "valid_through": later})
        record("offer_overtime", {"worker": worker.id, "day": tomorrow, "minutes": 90})
        steel = record("record_provider_rate", {"category": "items", "provider": "Kaveri Steel",
                                                "item": "Reinforcement steel", "unit": "kg", "unit_paise": 6400,
                                                "quote_reference": "KS-106", "valid_through": later})
        record("draft_purchase", {"rate": steel, "quantity": 500})
        record("record_payment", {"worker": worker.id, "amount_paise": 85_000, "external_reference": "PAY-018"})
        record("record_site_expense", {"category": "lunch", "amount_paise": 16_000, "external_reference": "MEAL-014"})
        record("record_site_expense", {"category": "medical", "amount_paise": 7_500, "external_reference": "SITE-MED-02"})
        record("request_report", {"day": today.isoformat(), "weather_am": "Clear", "weather_pm": "Partly cloudy",
                                  "executive_summary": "Verified masonry checks. Concrete mixer held for inspection.",
                                  "delays": ["North bay casting awaits mixer clearance."]})
        proof = record("request_engineering_roadmap", {"title": "Ground floor roadmap",
                                                       "description": "Sequence the ground floor finishing works."})
        record("submit_engineering_roadmap", {
            "target": proof, "title": "Ground floor sequence",
            "required_items": ["Cement", "Formwork panels", "Safety barriers"],
            "milestones": [
                {"title": "Check site and tools", "starts_on": today.isoformat(), "ends_on": tomorrow},
                {"title": "Prepare door openings", "starts_on": tomorrow, "ends_on": (today+timedelta(days=3)).isoformat()},
                {"title": "Inspect finished blockwork", "starts_on": (today+timedelta(days=4)).isoformat(),
                 "ends_on": (today+timedelta(days=4)).isoformat()},
            ],
        }, engineer)
        record("request_engineering_roadmap", {"title": "North bay finishing roadmap",
                                                "description": "Provide a milestone sequence and required materials."})

    return tokens


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=os.getenv("PORT", "8765"))
    parser.add_argument("--host", default="127.0.0.1", help="Bind the isolated sample preview")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sonic-preview-") as folder:
        serve(args.port, folder, args.host)
