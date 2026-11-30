"""Run synthetic edge cases against an isolated SonicAI API and SQLite database."""

import json
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from sonic.db import Session, create_user
from sonic.evaluate import evaluate, load_counts
from sonic.operations import SITE_ZONE
from sonic.worker import process_one
from test_vertical import VerticalSlice


class StressRun(VerticalSlice):
    def __init__(self):
        super().__init__()
        self.results = []
        self.timings = []
        self.today = datetime.now(SITE_ZONE).date()
        self.shift = (self.today + timedelta(days=1)).isoformat()

    def check(self, name, passed, observed):
        self.results.append({"case": name, "pass": bool(passed), "observed": observed})

    def request(self, method, path, role, **kwargs):
        start = perf_counter()
        try:
            response = self.client.request(method, path, **kwargs, headers={
                "Authorization": "Bearer " + self.users[role][1],
            })
        finally:
            self.timings.append(round((perf_counter() - start) * 1000, 1))
        return response

    def call(self, method, path, role, status=200, body=None):
        response = self.request(method, path, role, json=body)
        self.assertEqual(response.status_code, status, response.text[:500])
        return response

    def project(self, name, budget=2_000_000_000):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": name, "site": "Synthetic site", "budget_paise": budget,
        }).json()["id"]
        for role in ("worker", "engineer"):
            self.call("PUT", root + "/members/" + self.users[role][0], "owner", 204)
        return root

    def receipt(self, root, kind, fields, role="owner", request_id=None, confirmed=True):
        return self.request("POST", root + "/commands", role, json={
            "kind": kind, "data": fields, "request_id": request_id or str(uuid4()), "confirmed": confirmed,
        })

    def code(self, name, response, expected):
        self.check(name, response.status_code == expected,
                   {"expected_http": expected, "actual_http": response.status_code})

    def voice(self, root, role, phrase):
        return self.request("POST", root + "/voice/interpret", role, json={"text": phrase})

    def voice_stress(self):
        root = self.project("Unseen voices", budget=712345)
        self.command(root, "owner", "record_site_expense", {
            "category": "lunch", "amount_paise": 9999, "external_reference": "VOICE-BALANCE",
        })
        for locale, present, work, budget in (
            ("en-IN", "  HEY, SONIC: Present!  ", "WHAT SHOULD I DO TODAY?", "How much budget is left?"),
            ("hi-IN", "मैं उपस्थित हूँ।", "आज मुझे क्या करना चाहिए?", "कितना बजट बाकी है?"),
            ("kn-IN", "ನಾನು ಹಾಜರಿದ್ದೇನೆ!", "ಇಂದು ನನ್ನ ಕೆಲಸ ಏನು?", "ಎಷ್ಟು ಬಜೆಟ್ ಉಳಿದಿದೆ?"),
            ("ta-IN", "நான் வந்துவிட்டேன்!", "இன்று என்ன வேலை?", "எவ்வளவு பட்ஜெட் மீதமுள்ளது?"),
            ("te-IN", "నేను వచ్చాను!", "ఈ రోజు నా పని ఏమిటి?", "ఎంత బడ్జెట్ మిగిలింది?"),
        ):
            for role in ("worker", "owner"):
                self.call("PATCH", "/me", role, body={"language": locale})
            for task, role, phrase, kind in (
                ("attendance", "worker", present, "check_in"),
                ("work query", "worker", work, "navigate"),
                ("budget query", "owner", budget, "navigate"),
            ):
                response = self.voice(root, role, phrase)
                result = response.json()
                kinds = [intent["kind"] for intent in result.get("intents", [])]
                exact_balance = None
                if task == "budget query":
                    exact_balance = ("7 thousand 23 rupees and 46 paise" in result.get("reply", "")
                                     and any(item["data"].get("balance_paise") == 702346
                                             for item in result.get("intents", [])))
                self.check(f"Voice {locale} {task}",
                           response.status_code == 200 and kinds == [kind] and exact_balance is not False,
                           {"http": response.status_code, "intents": kinds, "detail": result.get("detail"),
                            "exact_balance": exact_balance})
        for phrase in ("", "x" * 4001):
            self.code(f"Reject transcript length {len(phrase)}", self.voice(root, "worker", phrase), 422)
        self.code("Unseen mixed-language instructions fail gracefully without model",
                  self.voice(root, "worker", "मुझे overtime चाहिए after my shift"), 503)
        self.code("Outsider cannot interpret project voice", self.voice(root, "outsider", "Present"), 404)
        today = self.call("GET", root + "/screens/today", "worker").json()
        self.check("Voice proposals left attendance unrecorded", not today["checked_in"], today["checked_in"])
        self.code("Unconfirmed attendance rejected", self.receipt(root, "check_in", {}, "worker", confirmed=False), 422)
        replay = str(uuid4())
        a = self.receipt(root, "check_in", {}, "worker", request_id=replay)
        b = self.receipt(root, "check_in", {}, "worker", request_id=replay)
        self.check("Check-in retry uses one event", a.status_code == b.status_code == 200 and a.json() == b.json(),
                   {"first": a.status_code, "retry": b.status_code, "same_event": a.json() == b.json()})
        self.code("Second actual check-in rejected", self.receipt(root, "check_in", {}, "worker"), 409)

    def budget_stress(self):
        root = self.project("Unseen prices")
        rate = {"category": "items", "provider": "வளர்ச்சி Supplies", "item": "Field mesh", "unit": "roll",
                "unit_paise": 2_000_000_000, "quote_reference": "EDGE-1", "valid_through": self.today.isoformat()}
        for value in (-1, 2_000_000_001, 9.5, True, "50"):
            response = self.receipt(root, "record_provider_rate", {**rate, "unit_paise": value})
            self.code(f"Reject invalid unit rate {value!r}", response, 422)
        expired = {**rate, "valid_through": (self.today - timedelta(days=1)).isoformat()}
        self.code("Reject expired quote", self.receipt(root, "record_provider_rate", expired), 422)
        quote = self.command(root, "owner", "record_provider_rate", rate)["id"]
        fields = {"rate": quote, "quantity": 100_000}
        oversized = self.command(root, "owner", "draft_purchase", fields)
        cost = oversized["data"]["cost_paise"]
        self.check("Maximum quote times maximum quantity stays exact", cost == 200_000_000_000_000, cost)
        decision = {"target": oversized["id"], "accept": True, "reason": "Stress commitment"}
        self.code("Oversized draft is blocked at approval", self.receipt(root, "decide_purchase", decision), 409)
        self.code("No arrival before approval", self.receipt(root, "record_arrival", {
            "target": oversized["id"], "evidence": "GRN-test",
        }), 409)
        self.code("Draft rejects mismatched cost", self.receipt(root, "draft_purchase", {
            "rate": quote, "quantity": 1, "cost_paise": 1,
        }), 422)
        exact = self.command(root, "owner", "draft_purchase", {"rate": quote, "quantity": 1})
        self.command(root, "owner", "decide_purchase", {**decision, "target": exact["id"]})
        snapshot = self.call("GET", root + "/screens/budget", "owner").json()
        self.check("Exact budget exhaustion and ledger reconciliation",
                   snapshot["committed_paise"] == sum(snapshot["breakdown"].values()) == 2_000_000_000,
                   snapshot["breakdown"])
        self.code("One extra paise is blocked", self.receipt(root, "record_site_expense", {
            "category": "medical", "amount_paise": 1, "external_reference": "EDGE-2",
        }), 409)
        self.code("Budget screen is hidden from workers", self.request("GET", root + "/screens/budget", "worker"), 404)
        other = self.project("Independent quote list")
        self.code("Saved rate cannot cross projects", self.receipt(other, "draft_purchase", fields), 409)

    def scheduling_stress(self):
        rng = random.Random(982531)
        root = self.project("One hundred activities")
        other = self.project("Parallel works")
        workers = [self.users["worker"][0]]
        with Session.begin() as db:
            for index in range(1, 9):
                worker, _ = create_user(db, f"Synthetic worker {index}", "worker", "en-IN")
                workers.append(worker.id)
        for worker in workers:
            self.call("PUT", root + "/members/" + worker, "owner", 204)
            self.command(root, "owner", "set_worker_availability", {
                "worker": worker, "day": self.shift, "available": True,
            })
        assets = []
        for index in range(3):
            asset = self.command(root, "owner", "register_equipment", {
                "tag": f"ST-{index}", "name": f"Machine {index}", "category": "Compactor", "capacity": "4 t",
                "ownership": "owned", "location": "Synthetic site", "availability": "available",
                "operator_not_required": True,
            })["id"]
            assets.append(asset)
            self.command(root, "owner", "inspect_equipment", {
                "asset": asset, "result": "passed", "certificate": f"ST-INSP-{index}",
                "valid_through": self.shift if index < 2 else self.today.isoformat(),
            })
        self.command(other, "owner", "attach_equipment", {"asset": assets[0]})
        window = {"asset": assets[0], "day": self.shift, "start_minute": 480, "end_minute": 720,
                  "purpose": "Competing site reservation"}
        self.command(other, "owner", "book_equipment", window)
        self.code("Cross-project overlapping reservation rejected", self.receipt(root, "book_equipment", window), 409)
        self.code("Back-to-back equipment reservation allowed", self.receipt(root, "book_equipment", {
            **window, "start_minute": 720, "end_minute": 750,
        }), 200)
        self.command(root, "worker", "report_equipment_fault", {
            "asset": assets[1], "observation": "Synthetic brake inspection failure", "safety_defect": True,
        })
        plan = self.command(root, "owner", "draft_plan", {"title": "High-contention plan", "scope": "Synthetic",
                            "estimated_cost_paise": 0, "requires_engineer_signoff": False})["id"]
        activities = {}
        for index in range(100):
            equipment = [assets[index % 3]] if index % 4 else []
            task = {"plan": plan, "planned_day": self.shift, "title": f"Synthetic work {index:03}",
                    "duration_minutes": rng.randint(35, 170), "workers": rng.sample(workers, 2),
                    "equipment": equipment, "materials": {"test-stock": rng.randint(1, 30)},
                    "priority": rng.randint(1, 10)}
            item = self.command(root, "owner", "add_activity", task)
            activities[item["id"]] = task
        self.code("Reject activity 101 on a single plan", self.receipt(root, "add_activity", task), 409)
        self.command(root, "owner", "decide_plan", {"target": plan, "accept": True, "reason": "Synthetic review"})
        self.command(root, "owner", "record_material", {
            "sku": "test-stock", "direction": "received", "quantity": 140, "evidence": "TEST-STOCK",
        })
        endpoint = root + "/recommendations?day=" + self.shift
        start = perf_counter()
        result = self.call("GET", endpoint, "owner").json()
        timing = round((perf_counter() - start) * 1000)
        proposed = result["proposed"]
        buckets = Counter(row["activity"] for key in ("proposed", "blocked", "deferred") for row in result[key])
        self.check("Solver partitions every activity exactly once", buckets == Counter(activities.keys()) and bool(proposed),
                   {"solver": result["solver"], "elapsed_ms": timing,
                    **{key: len(result[key]) for key in ("proposed", "blocked", "deferred")}})
        busy = defaultdict(list, {assets[0]: [(480, 750)]})
        demand = 0
        valid = True
        for entry in proposed:
            task = activities[entry["activity"]]
            start, end = entry["start_minute"], entry["end_minute"]
            valid &= 480 <= start < end <= 1020 and end - start == task["duration_minutes"]
            valid &= not bool(set(task["equipment"]) & set(assets[1:]))
            for resource in task["workers"] + task["equipment"]:
                valid &= all(end <= lo or hi <= start for lo, hi in busy[resource])
                busy[resource].append((start, end))
            demand += task["materials"]["test-stock"]
        self.check("Proposals respect shifts, crews, equipment holds and bookings", valid and bool(proposed), valid)
        self.check("Scarce stock never overallocated", 0 < demand <= 140, {"used": demand, "available": 140})
        denied = [entry for entry in result["blocked"] if set(activities[entry["activity"]]["equipment"]) & set(assets[1:])]
        self.check("Every failed or expired inspection asset task is blocked",
                   len(denied) == sum(bool(set(t["equipment"]) & set(assets[1:])) for t in activities.values()),
                   len(denied))
        self.check("No completion date from a partial shift", result["forecast"]["completion_date"] is None,
                   result["forecast"]["completion_date"])
        self.code("Unaffiliated user cannot view recommendations", self.request("GET", endpoint, "outsider"), 404)

    def documents_and_reports(self):
        root = self.project("Maximum document size and mixed scripts")
        endpoint = root + "/documents?name=site-diary.txt"
        limit = 8 * 1024 * 1024
        contents = b"A" * limit
        self.code("Empty document rejected", self.request("POST", endpoint, "owner", content=b""), 422)
        self.code("8 MiB plus one byte rejected", self.request("POST", endpoint, "owner", content=contents+b"A"), 413)
        upload = self.request("POST", endpoint, "owner", content=contents)
        self.code("Exactly 8 MiB accepted", upload, 201)
        download_url = root + "/documents/" + upload.json()["id"]
        download = self.request("GET", download_url, "engineer")
        self.check("Engineer download is byte-identical", download.status_code == 200 and download.content == contents,
                   {"http": download.status_code, "bytes": len(download.content)})
        self.code("Worker cannot read drawings", self.request("GET", download_url, "worker"), 403)
        self.code("Outsider cannot read drawings", self.request("GET", download_url, "outsider"), 404)
        sections = ("observations", "delays", "safety_observations", "change_notes")
        notes = ["हिन्दी ", "ಕನ್ನಡ ", "தமிழ் ", "తెలుగు ", "English "]
        inputs = {"day": self.today.isoformat(), **{
            section: [(notes[i % 5] * 500)[:500] for i in range(15)] for section in sections
        }}
        report = self.command(root, "owner", "request_report", inputs)
        self.check("Report worker handles long multilingual diary", process_one(), "report job processed")
        report_url = root + "/reports/" + report["id"]
        diary = self.call("GET", report_url, "owner").json()["report"]["site_diary"]
        self.check("Report preserves all 60 multilingual entries",
                   all(diary[key] == [item.strip() for item in inputs[key]] for key in sections),
                   sum(len(diary[key]) for key in sections))
        pdf = self.request("GET", report_url + "/pdf", "owner")
        self.check("Long multilingual report renders a PDF",
                   pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and pdf.content.rstrip().endswith(b"%%EOF"),
                   {"http": pdf.status_code, "bytes": len(pdf.content)})

    def forecast_input(self):
        start = date(2024, 1, 1)
        path = Path(self.directory.name) / "synthetic.csv"
        for label, omitted, negative in (("complete leap year", None, None),
                                          ("missing day", 59, None), ("negative count", None, 59)):
            rows = [f"{start + timedelta(days=i)},{-1 if i == negative else i % 7}" for i in range(90) if i != omitted]
            path.write_text("day,verified_work_records\n" + "\n".join(rows) + "\n", encoding="utf-8")
            try:
                accepted = len(load_counts(path)) == 90
            except ValueError:
                accepted = False
            self.check(f"Forecast input {label}", accepted == (omitted is None and negative is None), accepted)


def forecast_probe():
    count = 180
    series = {
        "all_zero": [0] * count,
        "alternating_zero_and_spike": [120 * (i % 2) for i in range(count)],
        "shutdown_then_restart": [24] * 145 + [0] * 25 + [40] * 10,
        "steady_acceleration": [2 * i for i in range(count)],
    }
    start = date(2024, 1, 1)
    return {key: evaluate([(start + timedelta(days=i), value) for i, value in enumerate(values)])
            for key, values in series.items()}


def main():
    run = StressRun()
    run.setUp()
    try:
        with patch.dict(os.environ, {"SONIC_CONSTRUCTION_GROQ_API_KEY": "", "GROQ_API_KEY": "", "SARVAM_API_KEY": ""}):
            for scenario in (run.voice_stress, run.budget_stress, run.scheduling_stress,
                             run.documents_and_reports, run.forecast_input):
                try:
                    scenario()
                except Exception as exc:
                    run.check(scenario.__name__, False, f"{type(exc).__name__}: {exc}")
                print(scenario.__name__, "finished", file=sys.stderr, flush=True)
    finally:
        run.tearDown()
    timing = sorted(run.timings)
    results = {
        "passed": sum(row["pass"] for row in run.results), "total_checks": len(run.results),
        "timed_requests": len(timing), "timed_request_p95_ms": timing[max(0, (95 * len(timing) + 99) // 100 - 1)],
        "checks": run.results, "synthetic_forecasts": forecast_probe(),
    }
    Path("output").mkdir(exist_ok=True)
    Path("output/stress-unseen-results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"{results['passed']}/{results['total_checks']} checks passed")
    for row in run.results:
        if not row["pass"]:
            print(row["case"], row["observed"])
    return 0 if results["passed"] == results["total_checks"] else 1


if __name__ == "__main__":
    sys.exit(main())
