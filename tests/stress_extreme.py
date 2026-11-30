"""Exercise high-contention and unfamiliar inputs on a disposable SonicAI database."""

import json
import os
import random
import sys
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.schema import CreateSchema, DropSchema

from sonic.api import app
from sonic.db import Event, Session, create_user
from sonic.evaluate import evaluate
from stress_unseen import StressRun


class ExtremeRun(StressRun):
    def make_test_engine(self):
        test_url = os.getenv("SONIC_STRESS_POSTGRES_URL")
        if not test_url:
            return super().make_test_engine()
        schema = "sonic_test_" + uuid4().hex
        engine = create_engine(test_url, connect_args={"options": f"-c search_path={schema}"})
        if engine.dialect.name != "postgresql":
            engine.dispose()
            raise ValueError("SONIC_STRESS_POSTGRES_URL must point to PostgreSQL.")
        with engine.begin() as db:
            db.execute(CreateSchema(schema))
        self.addCleanup(self.remove_test_schema, engine, schema)
        return engine

    @staticmethod
    def remove_test_schema(engine, schema):
        try:
            with engine.begin() as db:
                db.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()

    def crowded_shift(self):
        rng = random.Random(141067)
        root = self.project("Three plans, shared plant", budget=6200)
        adjacent = self.project("Other site", budget=6200)
        workers = [self.users["worker"][0]]
        with Session.begin() as db:
            for index in range(1, 18):
                worker, _ = create_user(db, f"Test crew {index}", "worker", "en-IN")
                workers.append(worker.id)
        for worker in workers:
            self.call("PUT", root + "/members/" + worker, "owner", 204)
            self.command(root, "owner", "set_worker_availability", {
                "worker": worker, "day": self.shift, "available": worker != workers[-1],
            })
        machines = []
        for index in range(6):
            rental = {"unit": "day" if index == 0 else "hour", "rate_paise": 1900,
                      "return_by": self.shift} if index < 2 else None
            asset = self.command(root, "owner", "register_equipment", {
                "tag": f"EXT-{index}", "name": f"Test plant {index}", "category": "Compactor", "capacity": "6 t",
                "ownership": "rented" if rental else "owned", "rental": rental, "operator_not_required": True,
                "availability": "available", "location": "Synthetic site",
            })["id"]
            machines.append(asset)
            self.command(root, "owner", "inspect_equipment", {
                "asset": asset, "result": "passed", "certificate": f"EXT-CERT-{index}",
                "valid_through": self.today.isoformat() if index == 5 else self.shift,
            })
        self.command(root, "worker", "report_equipment_fault", {
            "asset": machines[4], "observation": "Synthetic safety hold", "safety_defect": True,
        })
        booked = defaultdict(list)
        for index, start, end in ((0, 480, 690), (1, 645, 790), (2, 870, 1020)):
            asset = machines[index]
            self.command(adjacent, "owner", "attach_equipment", {"asset": asset})
            self.command(adjacent, "owner", "book_equipment", {
                "asset": asset, "day": self.shift, "start_minute": start, "end_minute": end,
                "purpose": "Parallel construction",
            })
            booked[asset].append((start, end))
        for sku, quantity in (("SAND", 150), ("CEMENT", 170)):
            self.command(root, "owner", "record_material", {
                "sku": sku, "direction": "received", "quantity": quantity, "evidence": "EXT-DELIVERY",
            })
        self.command(root, "owner", "record_site_expense", {
            "category": "lunch", "amount_paise": 3050, "external_reference": "EXT-EXPENSE",
        })
        activities = {}
        for plan_no in range(3):
            plan = self.command(root, "owner", "draft_plan", {
                "title": f"Test workstream {plan_no + 1}", "scope": "Concurrent workstreams",
                "estimated_cost_paise": 0, "requires_engineer_signoff": False,
            })["id"]
            last = None
            for number in range(100):
                index = plan_no * 100 + number
                task = {
                    "plan": plan, "title": f"Activity {index:03}", "planned_day": self.shift,
                    "duration_minutes": rng.randint(25, 150), "workers": rng.sample(workers, 2),
                    "equipment": [machines[index % 6]] if index % 4 else [],
                    "predecessors": [last] if last and number % 7 == 0 else [],
                    "materials": {sku: rng.randint(1, 20) for sku in ("sand", "cement")},
                    "priority": rng.randint(1, 10),
                }
                last = self.command(root, "owner", "add_activity", task)["id"]
                activities[last] = task
            self.command(root, "owner", "decide_plan", {"target": plan, "accept": True, "reason": "Stress review"})
        started = perf_counter()
        endpoint = root + "/recommendations?day=" + self.shift
        result = self.call("GET", endpoint, "owner").json()
        timing = round((perf_counter() - started) * 1000)
        proposed = result["proposed"]
        bucket_names = ("proposed", "blocked", "deferred")
        buckets = Counter(row["activity"] for key in bucket_names for row in result[key])
        self.check("300 activities are classified once",
                   buckets == Counter(activities.keys()),
                   {"solver": result["solver"], "elapsed_ms": timing,
                    **{key: len(result[key]) for key in bucket_names}})
        busy = defaultdict(list, booked)
        used = Counter()
        hourly = 0
        day_assets = set()
        violations = []
        for proposal in proposed:
            task = activities[proposal["activity"]]
            start, end = proposal["start_minute"], proposal["end_minute"]
            if task["predecessors"] or workers[-1] in task["workers"] or set(machines[4:]) & set(task["equipment"]):
                violations.append("unready activity")
            if not 480 <= start < end <= 1020 or end - start != task["duration_minutes"]:
                violations.append("outside shift")
            for resource in task["workers"] + task["equipment"]:
                if not all(end <= lo or hi <= start for lo, hi in busy[resource]):
                    violations.append("overlapping booking")
                busy[resource].append((start, end))
            used.update(task["materials"])
            for asset in task["equipment"]:
                if asset == machines[0]:
                    day_assets.add(asset)
                if asset == machines[1]:
                    hourly += (1900 * (end - start) + 59) // 60
        self.check("Every proposed activity passes an independent readiness and overlap check",
                   bool(proposed) and not violations, {"proposed": len(proposed), "violations": violations})
        self.check("Schedule stays below both material limits",
                   0 < used["sand"] <= 150 and 0 < used["cement"] <= 170, dict(used))
        quoted = result["proposed_equipment_rental_paise"]
        self.check("Hourly rental and daily rental reconcile within headroom",
                   quoted == hourly + len(day_assets) * 1900 and quoted <= 3150,
                   {"hourly_paise": hourly, "daily_paise": len(day_assets) * 1900, "proposed_paise": quoted})
        self.check("No completion date for crowded shift", result["forecast"]["completion_date"] is None,
                   result["forecast"]["completion_date"])
        targeted = next((item for item in proposed if activities[item["activity"]]["equipment"]), None)
        if targeted:
            asset = activities[targeted["activity"]]["equipment"][0]
            self.command(root, "worker", "report_equipment_fault", {
                "asset": asset, "observation": "A fault after showing the proposed plan", "safety_defect": True,
            })
            self.code("Fault after recommendation invalidates old allocation", self.receipt(root, "allocate_activity", {
                "target": targeted["activity"], "day": self.shift, "start_minute": targeted["start_minute"],
            }), 409)
        else:
            self.check("Fault after recommendation invalidates old allocation", False, "No equipment proposal to test")

    def bursts(self):
        count = 16
        token = self.users["owner"][1]

        def send_all(root, idempotent):
            gate = Barrier(count)
            shared_id = str(uuid4())

            def submit(index):
                body = {"kind": "record_site_expense", "confirmed": True,
                        "request_id": shared_id if idempotent else str(uuid4()),
                        "data": {"category": "lunch", "amount_paise": 1300,
                                 "external_reference": "EXT-DUP" if idempotent else f"EXT-P-{index}"}}
                with TestClient(app, raise_server_exceptions=False) as client:
                    gate.wait(timeout=15)
                    response = client.post(root + "/commands", json=body,
                                           headers={"Authorization": "Bearer " + token})
                    return response.status_code, response.json()["id"] if response.status_code == 200 else None

            with ThreadPoolExecutor(max_workers=count) as pool:
                responses = list(pool.map(submit, range(count)))
            counts = Counter(status for status, _ in responses)
            ids = {event_id for _, event_id in responses if event_id}
            ledger = self.call("GET", root + "/screens/budget", "owner").json()
            return counts, ids, ledger

        repeated = self.project("Retry burst", budget=1300)
        status, ids, ledger = send_all(repeated, idempotent=True)
        self.check("16 repeated command requests create one ledger event",
                   ledger["committed_paise"] == 1300 and len(ledger["records"]) == 1,
                   {"committed_paise": ledger["committed_paise"], "records": len(ledger["records"]), "http": dict(status)})
        self.check("All duplicate callers receive the same successful event", status == {200: count} and len(ids) == 1,
                   {"http": dict(status), "distinct_event_ids": len(ids)})
        competing = self.project("Competing budget writes", budget=1300)
        status, _, ledger = send_all(competing, idempotent=False)
        self.check("16 distinct commands cannot exceed the available budget",
                   ledger["committed_paise"] == 1300 and len(ledger["records"]) == 1,
                   {"committed_paise": ledger["committed_paise"], "records": len(ledger["records"]), "http": dict(status)})
        self.check("Competing callers get one success and 15 budget conflicts", status == {200: 1, 409: count - 1},
                   dict(status))

    def voice_edges(self):
        root = self.project("Unfamiliar transcripts", budget=908765)
        self.command(root, "owner", "record_site_expense", {
            "category": "medical", "amount_paise": 8765, "external_reference": "EXT-VOICE",
        })
        for label, phrase, role, target in (
            ("Multiple spaces and case", "  HEY, SONIC:   PRESENT!!!  ", "worker", "check_in"),
            ("Nonbreaking space", "I am\u00a0present", "worker", "check_in"),
            ("Speech transcription em dash", "Hey Sonic — present.", "worker", "check_in"),
            ("Fullwidth punctuation", "Present！", "worker", "check_in"),
            ("English budget rephrasing", "How much money do we still have in the budget?", "owner", "budget"),
            ("Hindi alternate wording", "बजट में कितना बचा है।", "owner", "budget"),
            ("Kannada alternate wording", "ಬಜೆಟ್‌ನಲ್ಲಿ ಎಷ್ಟು ಉಳಿದಿದೆ?", "owner", "budget"),
            ("Tamil decomposed Unicode", unicodedata.normalize("NFD", "பட்ஜெட்டில் எவ்வளவு மீதம்?"), "owner", "budget"),
            ("Telugu alternate wording", "బడ్జెట్‌లో ఎంత మిగిలింది?", "owner", "budget"),
        ):
            response = self.voice(root, role, phrase)
            data = response.json()
            intents = data.get("intents", [])
            if target == "check_in":
                valid = any(item["kind"] == target for item in intents)
            else:
                valid = "9 thousand rupees" in data.get("reply", "") and any(
                    item["kind"] == "navigate" and item["data"] == {"screen": "budget", "balance_paise": 900000}
                    for item in intents)
            self.check(f"Transcript: {label}", response.status_code == 200 and valid,
                       {"http": response.status_code, "detail": data.get("detail")})
        response = self.voice(root, "worker", "I am not present")
        self.check("Negated attendance never proposes check-in",
                   all(item["kind"] != "check_in" for item in response.json().get("intents", [])),
                   {"http": response.status_code})
        shift = self.call("GET", root + "/screens/today", "worker").json()
        self.check("No transcript can commit attendance by itself", not shift["checked_in"], shift["checked_in"])

        request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        valid_result = {"reply": "Opening overtime.", "intents": [
            {"kind": "navigate", "fields_json": json.dumps({"screen": "overtime"})},
        ]}
        for label, mock, code in (
            ("provider timeout", httpx.ReadTimeout("Synthetic timeout", request=request), 502),
            ("provider rate limit", httpx.Response(429, request=request), 502),
            ("provider output truncated", httpx.Response(200, request=request, json={"choices": [
                {"finish_reason": "length", "message": {"content": "{}"}},
            ]}), 502),
            ("provider recovery", httpx.Response(200, request=request, json={"choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(valid_result)}},
            ]}), 200),
        ):
            behavior = {"side_effect": mock} if isinstance(mock, Exception) else {"return_value": mock}
            with patch.dict(os.environ, {"SONIC_CONSTRUCTION_GROQ_API_KEY": "test-double"}):
                with patch("sonic.voice.httpx.post", **behavior):
                    response = self.voice(root, "worker", "Could you find the extra paid shift opportunities?")
            self.code(f"Semantic routing handles {label}", response, code)
            if code == 200:
                self.check("Recovered provider returns a validated overtime route",
                           response.json().get("intents") == [{"kind": "navigate", "data": {"screen": "overtime"}}],
                           response.json().get("intents"))

    def calendar_rollover(self):
        root = self.project("Month end night shift")
        owner, worker = "owner", "worker"
        events = []
        for _ in range(2):
            events.append(self.command(root, worker, "check_in", {})["id"])
            events.append(self.command(root, worker, "check_out", {})["id"])
        # 18:30 UTC is midnight in Asia/Kolkata and crosses a year boundary.
        midnight = datetime(2025, 12, 31, 18, 30, tzinfo=timezone.utc)
        with Session.begin() as db:
            for event_id, seconds in zip(events, (-1, 30, 3700, 7300), strict=True):
                event = db.scalar(select(Event).where(Event.id == event_id))
                event.created = midnight + timedelta(seconds=seconds)
        dec = self.call("GET", root + "/calendar?day=2025-12-31", owner).json()
        jan = self.call("GET", root + "/calendar?day=2026-01-01", owner).json()
        self.check("Year rollover assigns shifts by local check-in date",
                   [item["day"] for item in dec["shifts"]] == ["2025-12-31"] and
                   [item["day"] for item in jan["shifts"]] == ["2026-01-01"],
                   {"dec": dec["shifts"], "jan": jan["shifts"]})
        overnight_end = dec["shifts"][0]["end"] if len(dec["shifts"]) == 1 else None
        self.check("Prior-month overnight shift retains its checkout", overnight_end is not None, overnight_end)


def forecasts():
    rng = random.Random(711932)
    length = 240
    series = {
        "weekly_cycle": [5 if i % 7 < 5 else 0 for i in range(length)],
        "isolated_spikes": [rng.choice((1, 1, 1, 1, 150)) for _ in range(length)],
        "permanent_ramp_down": [max(0, 220 - i) for i in range(length)],
        "regime_change": [1] * 187 + [150] * 53,
    }
    start = date(2024, 1, 1)
    return {name: evaluate([(start + timedelta(days=i), value) for i, value in enumerate(values)])
            for name, values in series.items()}


def main():
    run = ExtremeRun()
    run.setUp()
    try:
        with patch.dict(os.environ, {"SONIC_CONSTRUCTION_GROQ_API_KEY": "", "GROQ_API_KEY": "", "SARVAM_API_KEY": ""}):
            for scenario in (run.crowded_shift, run.bursts, run.voice_edges, run.calendar_rollover):
                try:
                    scenario()
                except Exception as exc:
                    run.check(scenario.__name__, False, f"{type(exc).__name__}: {exc}")
                print(f"{scenario.__name__} finished", file=sys.stderr, flush=True)
    finally:
        try:
            run.tearDown()
        finally:
            run.doCleanups()
    backend = run.engine.dialect.name
    results = {"passed": sum(row["pass"] for row in run.results), "total_checks": len(run.results),
               "database": backend, "checks": run.results, "synthetic_forecasts": forecasts()}
    Path("output").mkdir(exist_ok=True)
    suffix = "-postgresql" if backend == "postgresql" else ""
    Path(f"output/stress-extreme-results{suffix}.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"{results['passed']}/{results['total_checks']} checks passed")
    for row in results["checks"]:
        if not row["pass"]:
            print(row["case"], row["observed"])
    return int(results["passed"] != results["total_checks"])


if __name__ == "__main__":
    sys.exit(main())
