import json
import os
import tempfile
import unittest
import wave
from base64 import b64decode, urlsafe_b64encode
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine

from sonic.api import app
from sonic import wispr
from sonic.db import Base, Session, create_user
from sonic.operations import SITE_ZONE
from sonic.worker import process_one


class VerticalSlice(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.engine = self.make_test_engine()
        self.original_engine = Session.kw["bind"]
        Session.configure(bind=self.engine)
        Base.metadata.create_all(self.engine)
        self.client = TestClient(app)
        self.users = {}
        with Session.begin() as db:
            for name, role in (("owner", "contractor"), ("worker", "worker"),
                               ("engineer", "engineer"), ("outsider", "worker")):
                user, token = create_user(db, name, role, "kn-IN")
                self.users[name] = (user.id, token)

    def make_test_engine(self):
        return create_engine("sqlite:///" + (Path(self.directory.name) / "test.db").as_posix())

    def tearDown(self):
        self.client.close()
        Session.configure(bind=self.original_engine)
        self.engine.dispose()
        self.directory.cleanup()

    def call(self, method, path, role, status=200, body=None):
        response = self.client.request(method, path, json=body,
                                       headers={"Authorization": "Bearer " + self.users[role][1]})
        self.assertEqual(response.status_code, status, response.text)
        return response

    def command(self, root, role, kind, data, status=200, request_id=None):
        response = self.call("POST", root + "/commands", role, status,
                             {"kind": kind, "data": data, "confirmed": True,
                              "request_id": request_id or str(uuid4())})
        return response.json()

    def test_wispr_oauth_and_mcp_use_private_browser_session(self):
        callback = "http://127.0.0.1:3000" + wispr.CALLBACK_PATH
        calls = []
        requests = []
        project_id = self.call("POST", "/projects", "owner", 201, {
            "name": "Notetaker test project", "site": "Site A", "budget_paise": 10000,
        }).json()["id"]

        def provider(request):
            requests.append(request)
            if request.url.host == "mcp-auth.wisprflow.com":
                return httpx.Response(200, json={
                    "/oauth2/register": {"client_id": "sonic-test"},
                    "/oauth2/token": {"access_token": "mock-access", "refresh_token": "mock-refresh", "expires_in": 3600},
                    "/oauth2/revoke": {},
                }[request.url.path])
            self.assertEqual(str(request.url), wispr.MCP_URL)
            self.assertEqual(request.headers["authorization"], "Bearer mock-access")
            message = json.loads(request.content)
            method = message["method"]
            calls.append(method)
            if method == "notifications/initialized":
                return httpx.Response(202)
            result = {
                "initialize": {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                               "serverInfo": {"name": "Wispr test server", "version": "1"}},
                "tools/list": {"tools": [{"name": "search_meetings", "inputSchema": {
                    "type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                }}, {"name": "get_meeting", "inputSchema": {"type": "object", "properties": {
                    "meeting_id": {"type": "string"}, "view_transcript": {"type": "object"},
                }}}]},
                "tools/call": {"content": [{"type": "text", "text": "Test meeting summary"}]},
            }[method]
            if method == "tools/call":
                name = message["params"]["name"]
                arguments = message["params"]["arguments"]
                if name == "search_meetings":
                    self.assertEqual(arguments["limit"], 8)
                    if arguments["query"] == "daily update":
                        result = {"content": [], "structuredContent": {"meetings": [{
                            "meeting_id": "meeting-a", "title": "Site daily update", "has_transcript": True,
                        }]}}
                    else:
                        self.assertEqual(arguments["query"], "site handover")
                else:
                    self.assertEqual(name, "get_meeting")
                    self.assertEqual(arguments, {"meeting_id": "meeting-a", "view_transcript": {}})
                    result = {"content": [{"type": "text", "text": json.dumps({
                        "start_time": "2026-05-06T20:00:00Z",
                        "summary": "An unverified claim to keep out of the draft.",
                        "transcript": "Work done: Set out the east wall. Materials used: A laser level and chalk.",
                    })}]}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

        real_client = httpx.AsyncClient
        owner = {"Authorization": "Bearer " + self.users["owner"][1]}
        worker = {"Authorization": "Bearer " + self.users["worker"][1]}
        with (patch.dict(os.environ, {"WISPR_MCP_CALLBACK_URL": ""}),
              patch.dict(wispr.sessions, {}, clear=True),
              patch("sonic.wispr.httpx.AsyncClient",
                    side_effect=lambda **params: real_client(transport=httpx.MockTransport(provider), **params)),
              TestClient(app, base_url="http://127.0.0.1:3000") as browser,
              TestClient(app, base_url="http://127.0.0.1:3000") as other_browser):
            self.assertEqual(browser.get(wispr.API_PATH, headers=owner).json(), {"enabled": True, "connected": False})
            route = browser.post("/voice/interpret", headers=owner, json={"text": "Open Wispr Flow"})
            self.assertEqual(route.json()["intents"][0]["kind"], "open_wispr_flow")
            start = browser.post(wispr.API_PATH + "/connect", headers=owner)
            self.assertEqual(start.status_code, 200, start.text)
            self.assertIn("HttpOnly", start.headers["set-cookie"])
            authorization = urlsplit(start.json()["authorization_url"])
            query = parse_qs(authorization.query)
            self.assertEqual(authorization.hostname, "mcp-auth.wisprflow.com")
            self.assertEqual(query["redirect_uri"], [callback])
            self.assertEqual(query["code_challenge_method"], ["S256"])
            params = {"state": query["state"][0], "code": "test-code"}
            self.assertEqual(other_browser.get(wispr.CALLBACK_PATH, params=params).status_code, 400)
            self.assertEqual(browser.get(wispr.CALLBACK_PATH, params={**params, "state": "wrong"}).status_code, 400)
            connected = browser.get(wispr.CALLBACK_PATH, params=params)
            self.assertEqual(connected.status_code, 200, connected.text)
            self.assertNotIn("mock-access", connected.text)
            exchange = parse_qs(requests[1].content.decode())
            challenge = urlsafe_b64encode(sha256(exchange["code_verifier"][0].encode()).digest()).decode().rstrip("=")
            self.assertEqual(query["code_challenge"], [challenge])
            self.assertEqual(browser.get(wispr.CALLBACK_PATH, params=params).status_code, 400)
            self.assertTrue(browser.get(wispr.API_PATH, headers=owner).json()["connected"])
            self.assertFalse(browser.get(wispr.API_PATH, headers=worker).json()["connected"])
            self.assertFalse(other_browser.get(wispr.API_PATH, headers=owner).json()["connected"])
            lookup = "/integrations/wispr/meetings/search"
            self.assertEqual(browser.post(lookup, headers=worker, json={"query": "site handover"}).status_code, 409)
            result = browser.post(lookup, headers=owner, json={"query": "site handover"})
            self.assertEqual(result.json(), {"result": "Test meeting summary"})
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(calls.count("initialize"), 2)
            self.assertEqual(calls.count("tools/call"), 1)
            lookup_response = browser.post(lookup, headers=owner, json={"query": "daily update"})
            self.assertEqual(lookup_response.json()["meetings"], [
                {"id": "meeting-a", "title": "Site daily update", "has_transcript": True},
            ])
            draft_path = wispr.API_PATH + f"/projects/{project_id}/report-draft"
            source = {"meeting_id": "meeting-a"}
            self.assertEqual(browser.post(draft_path, headers=worker, json=source).status_code, 403)
            self.assertEqual(other_browser.post(draft_path, headers=owner, json=source).status_code, 409)
            report = browser.post(draft_path, headers=owner, json=source)
            self.assertEqual(report.status_code, 200, report.text)
            self.assertEqual(report.headers["cache-control"], "no-store")
            self.assertEqual(report.json(), {"draft": {"day": "2026-05-07",
                "work_performed": ["Set out the east wall"], "resources_used": ["A laser level and chalk"]},
                "partial": False})
            root = f"/projects/{project_id}"
            route = browser.post(root + "/voice/interpret", headers=owner,
                                 json={"text": "Draft a report from Wispr Flow daily update."}).json()
            self.assertEqual(route["intents"], [{"kind": "wispr_report", "data": {"query": "daily update"}}])
            self.assertFalse(self.call("GET", root + "/screens/reports", "owner").json()["records"])
            report_id = self.command(root, "owner", "request_report", report.json()["draft"])["id"]
            self.assertTrue(process_one())
            saved = self.call("GET", root + "/reports/" + report_id, "owner").json()["report"]
            self.assertEqual(saved["site_diary"]["resources_used"], ["A laser level and chalk"])
            self.assertTrue(self.call("GET", root + "/reports/" + report_id + "/pdf", "owner").content.startswith(b"%PDF"))
            self.assertEqual(browser.delete(wispr.API_PATH, headers=owner).json(), {"revoked": True})
            self.assertFalse(browser.get(wispr.API_PATH, headers=owner).json()["connected"])

    def test_wispr_distinguishes_provider_errors_from_declined_consent(self):
        owner = {"Authorization": "Bearer " + self.users["owner"][1]}
        with (patch.dict(os.environ, {"WISPR_MCP_CALLBACK_URL": ""}),
              patch.dict(wispr.sessions, {}, clear=True),
              patch("sonic.wispr.oauth", return_value={"client_id": "test-client"}) as provider,
              TestClient(app, base_url="http://127.0.0.1:3000") as browser):
            for error, status, message in (
                ("server_error", 502, "reported a server error"),
                ("temporarily_unavailable", 502, "reported a server error"),
                ("access_denied", 400, "access was declined"),
            ):
                start = browser.post(wispr.API_PATH + "/connect", headers=owner)
                self.assertEqual(start.status_code, 200)
                state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
                params = {"state": state, "error": error, "error_description": "do-not-render"}
                returned = browser.get(wispr.CALLBACK_PATH, params=params)
                self.assertEqual(returned.status_code, status)
                self.assertIn(message, returned.text)
                self.assertIn('href="/app/"', returned.text)
                self.assertNotIn("do-not-render", returned.text)
                self.assertEqual(browser.get(wispr.CALLBACK_PATH, params=params).status_code, 400)
                self.assertFalse(browser.get(wispr.API_PATH, headers=owner).json()["connected"])
            self.assertEqual([call.args for call in provider.await_args_list], [("register",)] * 3)

    def test_keyless_present_and_live_work_recommendation(self):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Voice site", "site": "Mysuru", "budget_paise": 10000,
        }).json()["id"]
        self.call("PUT", root + "/members/" + self.users["worker"][0], "owner", 204)
        with patch.dict(os.environ, {"SONIC_CONSTRUCTION_GROQ_API_KEY": "", "GROQ_API_KEY": ""}):
            response = self.call("POST", root + "/voice/interpret", "worker", body={"text": "Present."}).json()
            self.assertEqual(response["intents"][0]["kind"], "check_in")
            self.assertFalse(self.call("GET", root + "/screens/today", "worker").json()["checked_in"])
            self.command(root, "worker", "check_in", {})
            repeat = self.call("POST", root + "/voice/interpret", "worker", body={"text": "Present"}).json()
            self.assertEqual(repeat["reply"], "You are checked in.")
            reply = self.call("POST", root + "/voice/interpret", "worker",
                              body={"text": "What should I do today?"}).json()
            self.assertEqual(reply["reply"], "No upcoming work is assigned.")
            budget = self.call("POST", root + "/voice/interpret", "owner",
                               body={"text": "How much budget is left?"}).json()
            self.assertEqual(budget["reply"], "Uncommitted budget: 100 rupees")
            self.assertEqual(budget["intents"][0]["data"], {"screen": "budget", "balance_paise": 10000})

    def test_wispr_recording_uses_official_transcription_api_before_interpretation(self):
        clip = BytesIO()
        with wave.open(clip, "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x40\x00" * 1600)
        payload = clip.getvalue()
        owner = {"Authorization": "Bearer " + self.users["owner"][1], "Content-Type": "audio/wav"}
        url = "https://platform-api.wisprflow.ai/api/v1/dash/api"
        request = httpx.Request("POST", url)
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Speech pipeline", "site": "Test site", "budget_paise": 100000,
        }).json()["id"]
        with (patch.dict(os.environ, {"WISPR_FLOW_API_KEY": "mock-wispr", "GROQ_API_KEY": "mock-groq"}),
              patch("sonic.voice.httpx.post") as call,
              patch("sonic.voice.model_path", return_value=Path("whisper-model")),
              patch("sonic.voice.transcribe_locally") as local):
            profile = self.call("GET", "/me", "owner").json()
            self.assertEqual(profile["microphone_provider"], "wispr")
            self.assertEqual(self.client.post("/voice/transcribe", headers=owner, content=b"bad").status_code, 422)
            call.assert_not_called()
            for locale, question in (
                ("en-IN", "How much budget is left?"),
                ("hi-IN", "कितना बजट बाकी है?"),
                ("kn-IN", "ಎಷ್ಟು ಬಜೆಟ್ ಉಳಿದಿದೆ?"),
                ("ta-IN", "எவ்வளவு பட்ஜெட் மீதமுள்ளது?"),
                ("te-IN", "ఎంత బడ్జెట్ మిగిలింది?"),
            ):
                with self.subTest(locale=locale):
                    self.call("PATCH", "/me", "owner", body={"language": locale})
                    call.reset_mock()
                    call.return_value = httpx.Response(200, json={"text": question}, request=request)
                    answer = self.client.post("/voice/transcribe", headers=owner, content=payload)
                    self.assertEqual(answer.status_code, 200, answer.text)
                    self.assertEqual(answer.headers["X-Sonic-Transcription-Provider"], "wispr")
                    self.assertEqual(answer.headers["Cache-Control"], "no-store")
                    call.assert_called_once()
                    self.assertEqual(call.call_args.args, (url,))
                    self.assertEqual(call.call_args.kwargs["headers"]["Authorization"], "Bearer mock-wispr")
                    self.assertEqual(b64decode(call.call_args.kwargs["json"]["audio"]), payload)
                    self.assertEqual(call.call_args.kwargs["json"]["language"], [locale.split("-")[0]])
                    routed = self.call("POST", root + "/voice/interpret", "owner", body=answer.json()).json()
                    self.assertEqual(routed["intents"][0]["data"], {"screen": "budget", "balance_paise": 100000})
            call.return_value = httpx.Response(401, json={"message": "Invalid credential"}, request=request)
            with self.assertLogs("sonic.voice", "WARNING") as logs:
                rejected = self.client.post("/voice/transcribe", headers=owner, content=payload)
            self.assertEqual(rejected.status_code, 502)
            self.assertNotIn("X-Sonic-Transcription-Provider", rejected.headers)
            self.assertIn("HTTP 401", logs.output[0])
            local.assert_not_called()
        search = self.call("POST", "/voice/interpret", "owner",
                           body={"text": "Search Wispr Flow meetings for site handover."}).json()
        self.assertEqual(search["intents"], [{"kind": "search_wispr_meetings", "data": {"query": "site handover"}}])

    def test_semantic_voice_routes_common_paraphrases_without_a_model(self):
        project = self.call("POST", "/projects", "owner", 201, body={
            "name": "Semantic intent", "site": "Test site", "budget_paise": 100000,
        }).json()
        root = "/projects/" + project["id"]
        self.call("PUT", root + "/members/" + self.users["worker"][0], "owner", 204)
        with patch.dict(os.environ, {"GROQ_API_KEY": "", "SONIC_CONSTRUCTION_GROQ_API_KEY": ""}):
            for role, text, screen in (
                ("owner", "Tell me how much funding remains.", "budget"),
                ("owner", "कितना पैसा शेष है? बजट बताओ।", "budget"),
                ("worker", "What is on my task list for this shift?", "today"),
                ("worker", "என்ன உணவு கிடைக்கும்?", "food"),
                ("worker", "ఈ రోజు అదనపు పని ఎంత?", "overtime"),
            ):
                with self.subTest(text=text):
                    result = self.call("POST", root + "/voice/interpret", role, body={"text": text}).json()
                    self.assertEqual(result["intents"][0]["data"]["screen"], screen)
            self.call("POST", root + "/voice/interpret", "owner", 503,
                      {"text": "Record how much we paid for lunch."})

    def test_question_bank_uses_live_records_role_access_and_sos_priority(self):
        from sonic.voice_knowledge import examples

        self.assertGreaterEqual(len(examples()), 100)
        self.assertEqual(len({row.locale for row in examples()}), 5)
        project = self.call("POST", "/projects", "owner", 201, body={
            "name": "Question bank", "site": "Mysuru", "budget_paise": 1000000,
        }).json()
        root = "/projects/" + project["id"]
        self.call("PUT", root + "/members/" + self.users["worker"][0], "owner", 204)

        def ask(text, role="owner"):
            return self.call("POST", root + "/voice/interpret", role, body={"text": text}).json()

        self.call("PATCH", "/me", "owner", body={"language": "en-IN"})
        direct = "What is the total regular pay?"
        self.assertIn("0 rupees", ask(direct)["reply"])
        self.command(root, "owner", "record_payment", {"worker": self.users["worker"][0],
                      "amount_paise": 134500, "external_reference": "QUESTION-BANK-001"})
        self.assertIn("1 thousand 345 rupees", ask(direct)["reply"])
        self.assertEqual(ask(direct)["intents"][0]["data"], {"screen": "budget"})
        self.command(root, "owner", "record_provider_rate", {"category": "items", "provider": "Site Supply",
                      "item": "Cement", "unit": "bag", "unit_paise": 42000, "quote_reference": "Q-42",
                      "valid_through": datetime.now(SITE_ZONE).date().isoformat()})
        quote = ask("Which material suppliers have active quotes?")
        self.assertEqual(quote["intents"][0]["data"], {"screen": "purchases"})
        self.assertIn("Site Supply, Cement, 420 rupees", quote["reply"])
        self.assertEqual(ask(direct, "worker")["intents"], [])
        self.assertEqual(ask("How many workers are on site right now and what is left in our project budget?")["intents"], [])
        self.assertEqual(ask("Hey Sonic, SOS, someone is unresponsive", "worker")["intents"][0]["data"], {
            "screen": "help", "description": "someone is unresponsive",
        })

    @unittest.skipUnless(os.getenv("SONIC_QUESTION_MODEL"), "Packaged sentence model required")
    def test_sentence_embeddings_match_unseen_questions(self):
        from sonic.voice_knowledge import match_question

        for role, question, expected in (
            ("contractor", "Which of our machines are sidelined by safety restrictions?", "equipment_hold"),
            ("contractor", "How much are the normal wage payments booked in the ledger?", "regular_pay"),
            ("worker", "मेरी उपस्थिति सिस्टम में दिखाई देती है क्या?", "attendance"),
            ("worker", "ನಾನು ಕೆಲಸಕ್ಕೆ ಬಂದದ್ದು ದಾಖಲೆಯಲ್ಲಿ ಕಂಡುಬರುತ್ತದೆಯೇ?", "attendance"),
            ("worker", "எனக்கு மதிய சாப்பாடு என்ன கிடைக்கும்?", "meal"),
            ("worker", "నా హాజరు వ్యవస్థలో కనిపిస్తోందా?", "attendance"),
            ("engineer", "Does the report from the last site shift have a PDF yet?", "reports"),
            ("worker", "How much are the normal wage payments booked in the ledger?", "unavailable"),
            ("contractor", "What is the capital of Brazil?", "unknown"),
        ):
            with self.subTest(question=question):
                self.assertEqual(match_question(question, role).route, expected)

    def test_keyless_speech_uses_requested_language_and_bypasses_cloud(self):
        texts = {
            "en-IN": ("en", "Budget is ready."), "hi-IN": ("hi", "बजट तैयार है।"),
            "kn-IN": ("kn", "ಬಜೆಟ್ ಸಿದ್ಧವಾಗಿದೆ."), "ta-IN": ("ta", "வரவுசெலவு தயாராக உள்ளது."),
            "te-IN": ("te", "బడ్జెట్ సిద్ధంగా ఉంది."),
        }

        def play(args, *, input, **options):
            self.assertEqual(args[args.index("-v") + 1], voice)
            self.assertEqual(input.decode("utf-8"), text)
            self.assertTrue(options["check"])
            with wave.open(args[args.index("-w") + 1], "wb") as audio:
                audio.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                audio.writeframes(b"\x20\x00" * 200)

        with (patch.dict(os.environ, {"SARVAM_API_KEY": "mock-sarvam"}),
              patch("sonic.voice.run", side_effect=play), patch("sonic.voice.httpx.post") as cloud):
            for locale, (voice, text) in texts.items():
                self.call("PATCH", "/me", "owner", body={"language": locale})
                result = self.call("POST", "/voice/speech", "owner", body={"text": text, "allow_cloud": False})
                self.assertEqual(result.headers["cache-control"], "no-store")
                self.assertEqual(result.json()["media_type"], "audio/wav")
                with wave.open(BytesIO(b64decode(result.json()["audio_base64"]))) as audio:
                    self.assertEqual(audio.getnframes(), 200)
            cloud.assert_not_called()

    def test_budget_reply_uses_lakh_thousand_and_exact_paise(self):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Budget wording", "site": "Mysuru", "budget_paise": 250_000_000,
        }).json()["id"]
        self.call("PUT", root + "/members/" + self.users["engineer"][0], "owner", 204)
        self.command(root, "owner", "record_site_expense", {
            "category": "lunch", "amount_paise": 108450, "external_reference": "VOICE-BALANCE",
        })
        for role, screen in (("owner", "budget"), ("engineer", "overview")):
            result = self.call("POST", root + "/voice/interpret", role,
                               body={"text": "ಎಷ್ಟು ಬಜೆಟ್ ಉಳಿದಿದೆ?"}).json()
            self.assertEqual(result["reply"], "Uncommitted budget: 24 lakh 98 thousand 915 rupees and 50 paise")
            self.assertEqual(result["intents"], [{"kind": "navigate", "data": {
                "screen": screen, "balance_paise": 249_891_550,
            }}])

    def test_keyless_worker_questions_open_personal_answers(self):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Worker voice guide", "site": "Mysuru", "budget_paise": 100000,
        }).json()["id"]
        for member in ("worker", "outsider"):
            self.call("PUT", root + "/members/" + self.users[member][0], "owner", 204)
        day = datetime.now(SITE_ZONE).date().isoformat()
        self.command(root, "owner", "record_provider_rate", {
            "category": "food", "provider": "Site Kitchen", "item": "Vegetarian thali", "unit": "meal",
            "unit_paise": 8450, "quote_reference": "VOICE-FOOD", "valid_through": day,
        })
        self.command(root, "owner", "offer_overtime", {
            "worker": self.users["outsider"][0], "day": day, "minutes": 60,
        })

        def answer(phrase, expected_screen, expected_reply):
            response = self.call("POST", root + "/voice/interpret", "worker", body={"text": phrase}).json()
            self.assertEqual(response, {"reply": expected_reply, "intents": [
                {"kind": "navigate", "data": {"screen": expected_screen}},
            ]})

        with patch.dict(os.environ, {"SONIC_CONSTRUCTION_GROQ_API_KEY": "", "GROQ_API_KEY": ""}):
            answer("ನನ್ನ ಹಾಜರಾತಿ ದಾಖಲಾಗಿದೆಯೇ?", "today", "You are not checked in.")
            answer("இன்று மதிய உணவு என்ன?", "food", "Meal choices: Vegetarian thali")
            answer("आज ओवरटाइम है क्या?", "overtime", "You have no open overtime offer today.")
            self.command(root, "owner", "offer_overtime", {
                "worker": self.users["worker"][0], "day": day, "minutes": 90,
            })
            answer("ఈ రోజు ఓవర్‌టైమ్ ఉందా?", "overtime", "Overtime offer in minutes: 90")
            answer("Am I on lunch?", "today", "No lunch break is active.")
            self.assertFalse(self.call("GET", root + "/screens/today", "worker").json()["checked_in"])
            self.command(root, "worker", "check_in", {})
            self.command(root, "worker", "start_lunch", {})
            answer("Am I on lunch?", "today", "Your lunch break is active.")
            answer("Am I checked in?", "today", "You are checked in.")

    def test_keyless_dictated_report_preserves_work_and_resources(self):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Voice diary site", "site": "Mysuru", "budget_paise": 100000,
        }).json()["id"]
        transcript = ("Create today’s report. Work done: Laid 20 square metres of blockwork. "
                      "Materials and equipment used: 120 blocks, 3 bags of cement, and mixer MX-01.")
        with patch.dict(os.environ, {"SONIC_CONSTRUCTION_GROQ_API_KEY": "", "GROQ_API_KEY": ""}):
            proposal = self.call("POST", root + "/voice/interpret", "owner", body={"text": transcript}).json()
            free = self.call("POST", root + "/voice/interpret", "owner", body={
                "text": "Create today's report. We finished wall layout and cleaned the storage yard.",
            }).json()
        self.assertEqual(proposal["intents"][0]["kind"], "request_report")
        fields = proposal["intents"][0]["data"]
        self.assertEqual(fields["work_performed"], ["Laid 20 square metres of blockwork"])
        self.assertEqual(fields["resources_used"], ["120 blocks, 3 bags of cement, and mixer MX-01"])
        self.assertEqual(free["intents"][0]["data"]["dictated_notes"],
                         "We finished wall layout and cleaned the storage yard")
        self.assertFalse(self.call("GET", root + "/screens/reports", "owner").json()["records"])
        report = self.command(root, "owner", "request_report", fields)
        self.assertTrue(process_one())
        path = root + "/reports/" + report["id"]
        snapshot = self.call("GET", path, "owner").json()["report"]
        self.assertEqual(snapshot["site_diary"]["work_performed"], fields["work_performed"])
        self.assertEqual(snapshot["site_diary"]["resources_used"], fields["resources_used"])
        self.assertEqual(snapshot["verified_work"], [])
        self.assertEqual(snapshot["materials"]["movement"], [])
        self.assertTrue(self.call("GET", path + "/pdf", "owner").content.startswith(b"%PDF"))

    def test_localized_worker_shift_commands_and_help_are_keyless(self):
        samples = {
            "मेरी शिफ्ट खत्म करो": ("check_out", {}),
            "ಊಟದ ವಿರಾಮ ಆರಂಭಿಸಿ": ("start_lunch", {}),
            "உணவு இடைவேளையை முடி": ("end_lunch", {}),
            "ప్రథమ చికిత్స చూపించండి": ("navigate", {"screen": "help"}),
        }
        with patch.dict(os.environ, {"SONIC_CONSTRUCTION_GROQ_API_KEY": "", "GROQ_API_KEY": ""}):
            for phrase, (kind, fields) in samples.items():
                with self.subTest(phrase=phrase):
                    result = self.call("POST", "/voice/interpret", "worker", body={"text": phrase}).json()
                    self.assertEqual(result["intents"], [{"kind": kind, "data": fields}])
            self.call("POST", "/voice/interpret", "owner", 503, {"text": "ಊಟದ ವಿರಾಮ ಆರಂಭಿಸಿ"})

    def test_staffing_documents_and_engineer_roadmap(self):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Campus", "site": "Mysuru", "budget_paise": 10000,
        }).json()["id"]
        self.assertEqual(self.call("GET", "/worker-directory", "owner").json(), [])
        self.call("PUT", "/me/directory", "worker", 204, {"listed": True})
        self.assertEqual(self.call("GET", "/worker-directory", "owner").json()[0]["id"], self.users["worker"][0])
        day = datetime.now(SITE_ZONE).date().isoformat()
        call = self.call("POST", root + "/staffing", "owner", 201, {
            "title": "Mason needed", "trade": "Mason", "starts_on": day, "openings": 2, "description": "Blockwork",
        }).json()["id"]
        self.call("PUT", f"/staffing/{call}/interest", "worker", 204)
        self.assertEqual(self.call("GET", "/staffing", "owner").json()[0]["applicants"][0]["id"],
                         self.users["worker"][0])
        self.assertEqual(self.call("GET", "/projects", "worker").json(), [])
        self.call("PUT", root + "/members/" + self.users["engineer"][0], "owner", 204)
        self.call("PUT", root + "/members/" + self.users["worker"][0], "owner", 204)
        upload = self.client.post(root + "/documents?name=plan.txt", content=b"Sample site reference",
                                  headers={"Authorization": "Bearer " + self.users["owner"][1]})
        self.assertEqual(upload.status_code, 201)
        doc = upload.json()["id"]
        self.assertEqual(self.call("GET", root + "/documents/" + doc, "engineer").content, b"Sample site reference")
        self.call("GET", root + "/documents/" + doc, "worker", 403)
        request = self.command(root, "owner", "request_engineering_roadmap", {
            "title": "Foundation plan", "description": "Review the project reference",
        })
        fields = {"target": request["id"], "title": "Foundation", "required_items": ["Cement"],
                  "milestones": [{"title": "Setting out", "starts_on": day, "ends_on": day}]}
        self.command(root, "owner", "submit_engineering_roadmap", fields, 403)
        self.command(root, "engineer", "submit_engineering_roadmap", fields)
        view = self.call("GET", root + "/roadmap", "owner").json()
        self.assertEqual(view["engineering"][-1]["data"]["required_items"], ["Cement"])
        self.call("GET", root + "/roadmap", "worker", 403)

    def test_saved_provider_rates_drive_cost_and_commitments(self):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Site", "site": "Mysuru", "budget_paise": 100000,
        }).json()["id"]
        self.call("PUT", root + "/members/" + self.users["worker"][0], "owner", 204)
        day = datetime.now(SITE_ZONE).date().isoformat()
        details = {"category": "items", "provider": "Steel Co", "item": "Steel",
                   "unit": "kg", "unit_paise": 6425, "quote_reference": "RATE-10", "valid_through": day}
        quote = self.command(root, "owner", "record_provider_rate", details)
        fields = {"rate": quote["id"], "quantity": 3}
        self.command(root, "owner", "draft_purchase", {**fields, "cost_paise": 1}, 422)
        request = str(uuid4())
        draft = self.command(root, "owner", "draft_purchase", fields, request_id=request)
        self.assertEqual(draft["data"]["cost_paise"], 19275)
        self.assertEqual(self.command(root, "owner", "draft_purchase", fields, request_id=request), draft)
        self.command(root, "owner", "record_provider_rate", {**details, "unit_paise": 7000})
        self.command(root, "owner", "decide_purchase", {
            "target": draft["id"], "accept": True, "reason": "Reviewed",
        }, 409)
        selection = self.command(root, "worker", "select_meal", {"day": day, "choice": "Thali", "quantity": 2})
        self.command(root, "owner", "decide_meal", {"target": selection["id"], "accept": True, "reason": "Reviewed"})
        self.command(root, "owner", "record_provider_rate", {
            **details, "category": "food", "provider": "Site Kitchen", "item": "Thali",
            "unit": "meal", "unit_paise": 8450,
        })
        batch = self.command(root, "owner", "approve_meal_batch", {
            "hotel": "Site Kitchen", "selections": [selection["id"]],
        })
        self.assertEqual(batch["data"]["cost_paise"], 16900)
        budget = self.call("GET", root + "/screens/budget", "owner").json()
        self.assertEqual(budget["committed_paise"], 16900)
        self.assertEqual(budget["breakdown"]["lunch"], 16900)
        self.assertEqual(sum(budget["breakdown"].values()), budget["committed_paise"])
        self.command(root, "owner", "update_meal_batch", {
            "target": batch["id"], "status": "cancelled", "provider_reference": "CXL-1",
        })
        self.assertEqual(self.call("GET", root + "/screens/budget", "owner").json()["committed_paise"], 0)

    def test_profile_registration_and_wake_routing(self):
        registered = self.client.post("/onboarding/worker", json={
            "name": "Sample Worker", "language": "en-IN", "trade": "Mason",
        })
        self.assertEqual(registered.status_code, 201)
        result = registered.json()
        self.assertEqual(result["profile"]["role"], "worker")
        self.users["new"] = (result["profile"]["id"], result["token"])
        self.assertEqual(self.call("GET", "/projects", "new").json(), [])
        proposal = self.call("POST", "/voice/interpret", "new", body={
            "text": "Hey Sonic, set my region to Mysuru",
        }).json()["intents"][0]
        self.assertEqual(proposal["kind"], "update_profile")
        self.assertIsNone(self.call("GET", "/me", "new").json()["region"])
        changed = self.call("PATCH", "/me", "new", body=proposal["data"]).json()
        self.assertEqual(changed["region"], "Mysuru")
        self.call("PATCH", "/me", "new", 422, {"role": "engineer"})
        route = self.call("POST", "/voice/interpret", "engineer", body={
            "text": "Hey Sonic, open plan approval",
        }).json()["intents"][0]
        self.assertEqual(route["data"], {"screen": "approvals"})

        auth = {"Authorization": "Bearer " + result["token"]}
        response = self.client.post("/voice/transcribe", headers=auth, content=b"audio")
        self.assertEqual(response.status_code, 415)
        with patch("sonic.api.microphone_provider", return_value="groq"), patch(
            "sonic.api.transcribe", return_value="Open profile"
        ) as provider:
            response = self.client.post("/voice/transcribe", content=b"audio",
                                        headers={**auth, "Content-Type": "audio/webm; codecs=opus"})
            self.assertEqual(response.json(), {"text": "Open profile"})
            provider.assert_called_once_with(b"audio", "audio/webm", "en-IN")

    def test_shift_break_calendar_and_site_expenses(self):
        root = "/projects/" + self.call("POST", "/projects", "owner", 201, {
            "name": "Site", "site": "Mysuru", "budget_paise": 10000,
        }).json()["id"]
        self.call("PUT", root + "/members/" + self.users["worker"][0], "owner", 204)
        self.command(root, "worker", "start_lunch", {}, 409)
        shift = self.command(root, "worker", "check_in", {})
        self.command(root, "worker", "start_lunch", {})
        self.command(root, "worker", "check_out", {}, 409)
        self.assertTrue(self.call("GET", root + "/screens/today", "worker").json()["lunch_active"])
        self.command(root, "worker", "end_lunch", {})
        self.command(root, "worker", "check_out", {})
        self.command(root, "owner", "decide_attendance",
                     {"target": shift["id"], "accept": True, "reason": "On site"})
        day = datetime.now(SITE_ZONE).date().isoformat()
        for role in ("worker", "owner"):
            data = self.call("GET", root + "/calendar?day=" + day, role).json()
            self.assertTrue(data["shifts"][0]["approval"])
            self.assertEqual(len(data["shifts"][0]["breaks"]), 1)
            self.assertIsNotNone(data["shifts"][0]["breaks"][0]["end"])
        self.call("GET", root + "/calendar?day=" + day, "outsider", 404)
        self.command(root, "owner", "record_site_expense", {
            "category": "lunch", "amount_paise": 3200, "external_reference": "LUNCH-1",
        })
        self.assertEqual(self.call("GET", root + "/screens/budget", "owner").json()["committed_paise"], 3200)
        self.command(root, "owner", "record_site_expense", {
            "category": "medical", "amount_paise": 7000, "external_reference": "SITE-MED-1",
        }, 409)
        result = self.call("POST", "/voice/interpret", "worker", body={"text": "Hey Sonic, activate SOS"}).json()
        self.assertEqual(result["intents"], [{"kind": "navigate", "data": {"screen": "help"}}])

    def test_project_to_printable_verified_report(self):
        project = self.call("POST", "/projects", "owner", 201,
                            {"name": "Sonic Site", "site": "Mysuru", "budget_paise": 10000}).json()
        root = "/projects/" + project["id"]
        self.call("GET", root + "/screens/today", "outsider", 404)
        for role in ("worker", "engineer"):
            self.call("PUT", root + "/members/" + self.users[role][0], "owner", 204)
        plan = self.command(root, "owner", "draft_plan",
                            {"title": "Site prep", "scope": "Measured clearance", "estimated_cost_paise": 2000})
        decision = {"target": plan["id"], "accept": True, "reason": "Reviewed"}
        self.command(root, "owner", "decide_plan", decision, 409)
        self.command(root, "engineer", "decide_plan", decision, 403)
        self.command(root, "engineer", "sign_off_plan", decision)
        self.command(root, "owner", "decide_plan", decision)
        day = datetime.now(SITE_ZONE).date().isoformat()
        assignment = self.command(root, "owner", "assign_work",
                                  {"plan": plan["id"], "worker": self.users["worker"][0],
                                   "day": day, "task": "Clear access"})
        request_id = str(uuid4())
        shift = self.command(root, "worker", "check_in", {}, request_id=request_id)
        self.assertEqual(self.command(root, "worker", "check_in", {}, request_id=request_id), shift)
        self.command(root, "worker", "check_in", {}, 409)
        self.call("PUT", root + "/shift-location", "worker", 204,
                  {"consent": True, "latitude": 12.3, "longitude": 76.6})
        self.assertEqual(len(self.call("GET", root + "/shift-location", "owner").json()), 1)
        self.call("GET", root + "/shift-location", "engineer", 403)
        self.command(root, "worker", "check_out", {})
        self.assertEqual(self.call("GET", root + "/shift-location", "owner").json(), [])
        self.command(root, "owner", "decide_attendance",
                     {"target": shift["id"], "accept": True, "reason": "Verified shift"})
        self.command(root, "owner", "verify_work",
                     {"assignment": assignment["id"], "quantity": 5, "unit": "m2", "evidence": "Site log 4"})
        report = self.command(root, "owner", "request_report", {"day": day})
        path = root + "/reports/" + report["id"]
        self.assertEqual(self.call("GET", path, "engineer").json()["status"], "pending")
        self.assertTrue(process_one())
        self.assertFalse(process_one())
        result = self.call("GET", path, "engineer").json()["report"]
        self.assertEqual(result["verified_work"][0]["quantity"], 5)
        self.assertEqual(result["forecast"]["next_day_estimate"], 1)
        self.call("GET", path, "worker", 403)
        pdf = self.call("GET", path + "/pdf", "engineer")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        if os.getenv("SONIC_SAMPLE_PDF"):
            Path(os.environ["SONIC_SAMPLE_PDF"]).write_bytes(pdf.content)

    def test_voice_public_language_and_groq_proposals(self):
        self.assertEqual(self.client.post("/onboarding/language", json={"text": "Kannada"}).json()["language"],
                         "kn-IN")
        result = self.call("POST", "/voice/interpret", "worker", body={"text": "ಊಟ"}).json()
        self.assertEqual(result["intents"][0]["data"]["screen"], "food")

        def provider(kind, data):
            return httpx.Response(200, request=httpx.Request("POST", "https://api.groq.com"), json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "reply": "ದಯವಿಟ್ಟು ಪರಿಶೀಲಿಸಿ",
                    "intents": [{"kind": kind, "fields_json": json.dumps(data)}],
                })}}],
            })

        with patch.dict(os.environ, {"GROQ_API_KEY": "dummy"}), patch("sonic.voice.httpx.post") as post:
            post.return_value = provider("check_in", {})
            parsed = self.call("POST", "/voice/interpret", "worker", body={"text": "ನಾನು ಸೈಟ್‌ಗೆ ಬಂದಿದ್ದೇನೆ"}).json()
            self.assertEqual(parsed["intents"], [{"kind": "check_in", "data": {}}])
            payload = post.call_args.kwargs["json"]
            self.assertFalse(payload["stream"])
            self.assertNotIn("tools", payload)
            self.assertTrue(payload["response_format"]["json_schema"]["strict"])
            intent_schema = payload["response_format"]["json_schema"]["schema"]["properties"]["intents"]["items"]
            self.assertIn("overtime", intent_schema["anyOf"][0]["properties"]["screen"]["enum"])
            self.assertNotIn("budget", intent_schema["anyOf"][0]["properties"]["screen"]["enum"])
            post.return_value = provider("decide_plan", {})
            self.call("POST", "/voice/interpret", "worker", 502, {"text": "ಯೋಜನೆ ಅನುಮೋದಿಸಿ"})

    def test_food_batch_overtime_consent_and_history(self):
        project = self.call("POST", "/projects", "owner", 201,
                            {"name": "Site", "site": "Mysuru", "budget_paise": 10000}).json()
        root = "/projects/" + project["id"]
        for role in ("worker", "outsider", "engineer"):
            self.call("PUT", root + "/members/" + self.users[role][0], "owner", 204)
        day = datetime.now(SITE_ZONE).date().isoformat()
        choice = {"day": day, "choice": "Vegetarian", "quantity": 1}
        first = self.command(root, "worker", "select_meal", choice)
        self.command(root, "worker", "decline_meal", {"day": day})
        self.command(root, "owner", "decide_meal",
                     {"target": first["id"], "accept": True, "reason": "Reviewed"}, 409)
        meal = self.command(root, "worker", "select_meal", choice)
        order = {"hotel": "Site Kitchen", "selections": [meal["id"]]}
        self.command(root, "owner", "approve_meal_batch", order, 409)
        self.command(root, "owner", "decide_meal",
                     {"target": meal["id"], "accept": True, "reason": "Reviewed"})
        batch = self.command(root, "owner", "approve_meal_batch", order)
        self.command(root, "owner", "approve_meal_batch", order, 409)
        status = {"target": batch["id"], "provider_reference": "Kitchen-123"}
        self.command(root, "owner", "update_meal_batch", {**status, "status": "delivered"}, 409)
        self.command(root, "owner", "update_meal_batch", {**status, "status": "hotel_accepted"})
        self.command(root, "owner", "update_meal_batch", {**status, "status": "delivered"})
        food = self.call("GET", root + "/screens/history?category=food", "worker").json()
        self.assertEqual(food["meal_statuses"][meal["id"]], "delivered")
        self.assertEqual(food["meal_statuses"][first["id"]], "superseded")
        self.assertEqual(self.call("GET", root + "/screens/food", "outsider").json()["records"], [])

        interest = self.command(root, "worker", "request_overtime", {"day": day})
        self.command(root, "owner", "decide_overtime_request",
                     {"target": interest["id"], "accept": True, "reason": "Extra crew needed"})
        offer = self.command(root, "owner", "offer_overtime",
                             {"worker": self.users["worker"][0], "day": day, "minutes": 60})
        consent = {"target": offer["id"], "accept": True}
        self.command(root, "outsider", "respond_overtime", consent, 403)
        self.command(root, "worker", "respond_overtime", consent)
        self.command(root, "worker", "respond_overtime", {**consent, "accept": False}, 409)
        overtime = self.call("GET", root + "/screens/overtime", "worker").json()
        self.assertEqual(overtime["overtime_statuses"][offer["id"]], "accepted")
        self.assertEqual(self.call("GET", root + "/screens/history", "engineer").json()["records"], [])

        with patch("sonic.api.interpret", return_value={"intents": [], "reply": "OK"}) as interpret:
            self.call("POST", root + "/voice/interpret", "worker", body={"text": "Explain the overtime policy."})
            context = interpret.call_args.args[2]
            self.assertIn({"id": offer["id"], "kind": "offer_overtime", "day": day,
                           "minutes": 60, "status": "accepted"}, context)
            self.assertFalse(any(item["id"] == batch["id"] for item in context))

    def test_equipment_constraints_and_voice_report(self):
        def create(name):
            project = self.call("POST", "/projects", "owner", 201,
                                {"name": name, "site": "Mysuru", "budget_paise": 1000000}).json()
            path = "/projects/" + project["id"]
            self.call("PUT", path + "/members/" + self.users["worker"][0], "owner", 204)
            return path

        root, other = create("Kaveri Residences"), create("Kaveri Annex")
        today = datetime.now(SITE_ZONE).date()
        shift = (today + timedelta(days=1)).isoformat()
        validity = (today + timedelta(days=30)).isoformat()
        asset = self.command(root, "owner", "register_equipment", {
            "tag": "MX-01", "name": "Concrete mixer", "category": "Mixer", "capacity": "350 L",
            "ownership": "rented", "location": "Mysuru", "availability": "available",
            "required_qualification": "Mixer operator",
            "rental": {"rate_paise": 30000, "unit": "hour", "return_by": validity},
        })["id"]
        self.command(other, "owner", "attach_equipment", {"asset": asset})
        plan = self.command(root, "owner", "draft_plan", {
            "title": "First floor", "scope": "Masonry and concreting", "estimated_cost_paise": 100000,
            "requires_engineer_signoff": False,
        })["id"]
        activity = {"plan": plan, "planned_day": shift, "duration_minutes": 120,
                    "workers": [self.users["worker"][0]]}
        pour = self.command(root, "owner", "add_activity", {
            **activity, "title": "Cast entrance slab", "equipment": [asset], "priority": 3,
            "materials": {"CEMENT-OPC53-BAG": 12},
        })["id"]
        masonry = self.command(root, "owner", "add_activity", {
            **activity, "title": "Complete independent blockwork",
        })["id"]
        self.command(root, "owner", "decide_plan", {"target": plan, "accept": True, "reason": "Scope reviewed"})
        self.command(root, "owner", "set_worker_availability",
                     {"worker": self.users["worker"][0], "day": shift, "available": True})
        request_id = str(uuid4())
        movement = {"sku": "CEMENT-OPC53-BAG", "direction": "received", "quantity": 12, "evidence": "GRN-42"}
        received = self.command(root, "owner", "record_material", movement, request_id=request_id)
        self.assertEqual(self.command(root, "owner", "record_material", movement, request_id=request_id), received)

        recommendations = root + "/recommendations?day=" + shift
        result = self.call("GET", recommendations, "owner").json()
        self.assertEqual(result["blocked"][0]["activity"], pour)
        self.assertEqual(result["proposed"][0]["activity"], masonry)
        self.assertIn("passing inspection required", result["blocked"][0]["blocks"]["equipment"][asset])
        self.assertEqual(result["blocked"][0]["blocks"]["qualified_operator_required"], [asset])
        scenario = self.call("POST", root + "/voice/interpret", "owner", body={
            "text": "Push tomorrow's slab pour until the mixer is cleared. Keep the crew on blockwork until then.",
        }).json()
        self.assertEqual(scenario["intents"], [{"kind": "navigate", "data": {"screen": "plans", "day": shift}}])
        self.assertIn("Cast entrance slab", scenario["reply"])
        self.assertIn("Complete independent blockwork", scenario["reply"])
        self.assertEqual(self.call("GET", recommendations, "owner").json()["committed"], [])
        inspection = {"asset": asset, "result": "passed", "certificate": "INS-102", "valid_through": validity}
        self.command(root, "owner", "inspect_equipment", inspection)
        self.command(root, "owner", "verify_operator", {
            "worker": self.users["worker"][0], "qualification": "Mixer operator",
            "certificate": "OP-7", "valid_through": validity,
        })
        window = {"asset": asset, "day": shift, "start_minute": 480, "end_minute": 600, "purpose": "Annex shift"}
        booking = self.command(other, "owner", "book_equipment", window)
        self.command(root, "owner", "book_equipment", window, 409)
        proposal = next(task for task in self.call("GET", recommendations, "owner").json()["proposed"]
                        if task["activity"] == pour)
        self.assertGreaterEqual(proposal["start_minute"], 600)
        self.command(other, "owner", "cancel_equipment_booking", {"target": booking["id"]})
        assignment = {"target": pour, "day": shift, "start_minute": 480}
        allocation = self.command(root, "owner", "allocate_activity", assignment)
        self.command(root, "owner", "record_material", {**movement, "direction": "consumed", "quantity": 1}, 409)
        self.command(other, "owner", "book_equipment", window, 409)
        fault = self.command(root, "worker", "report_equipment_fault",
                             {"asset": asset, "observation": "Drive guard detached", "safety_defect": True})
        result = self.call("GET", recommendations, "owner").json()
        self.assertEqual(result["committed"][0]["allocation"], allocation["id"])
        self.assertTrue(result["committed"][0]["requires_review"])
        self.command(root, "owner", "cancel_allocation", {"target": allocation["id"]})
        self.command(root, "owner", "allocate_activity", assignment, 409)
        self.command(root, "owner", "set_equipment_status", {
            "asset": asset, "availability": "broken", "location": "Mysuru",
            "evidence": "Mechanical check MX-01", "expected_restoration": shift,
        })
        self.command(root, "owner", "record_equipment_usage", {
            "asset": asset, "day": today.isoformat(), "operating_minutes": 90,
            "downtime_minutes": 120, "operating_cost_paise": 8200, "evidence": "Shift plant log",
        })
        report_fields = {
            "day": today.isoformat(), "weather_am": "Clear; dry", "weather_pm": "Light rain",
            "executive_summary": "Mixer MX-01 was held for inspection. Independent blockwork remains an option.",
            "delays": ["Concrete placement deferred pending repair and safety inspection."],
            "observations": ["ಮಿಕ್ಸರ್ ತಪಾಸಣೆ ಬಾಕಿಯಿದೆ.", "मिक्सर का निरीक्षण बाकी है।",
                             "கலவை இயந்திரம் ஆய்வுக்காக நிறுத்தப்பட்டது.", "మిక్సర్ తనిఖీ పెండింగ్‌లో ఉంది."],
            "safety_observations": ["Keep MX-01 isolated until a passing inspection is recorded."],
        }
        provider = httpx.Response(200, request=httpx.Request("POST", "https://api.groq.com"), json={
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                "reply": "Review the report draft.", "intents": [
                    {"kind": "request_report", "fields_json": json.dumps(report_fields)},
                ],
            })}}],
        })
        with patch.dict(os.environ, {"GROQ_API_KEY": "dummy"}), patch("sonic.voice.httpx.post", return_value=provider):
            draft = self.call("POST", root + "/voice/interpret", "owner",
                              body={"text": "Create today's daily report; the mixer is still down."}).json()["intents"][0]
        report = self.command(root, "owner", draft["kind"], draft["data"])

        # Changes made after confirmation cannot change the stored report scenario.
        self.command(root, "owner", "inspect_equipment", {**inspection, "resolves": [fault["id"]]})
        self.command(root, "owner", "set_equipment_status", {
            "asset": asset, "availability": "available", "location": "Mysuru", "evidence": "Repaired and inspected",
        })
        self.assertFalse(self.call("GET", recommendations, "owner").json()["blocked"])
        self.assertTrue(process_one())
        path = root + "/reports/" + report["id"]
        snapshot = self.call("GET", path, "owner").json()["report"]
        self.assertEqual(snapshot["equipment"][0]["availability"], "broken")
        self.assertEqual(snapshot["equipment_features"]["recorded_downtime_minutes"], 120)
        self.assertEqual(snapshot["adaptive"]["equipment_blocked_activities"], 1)
        self.assertIsNone(snapshot["adaptive"]["forecast"]["completion_date"])
        self.assertEqual(snapshot["adaptive"]["proposed"][0]["activity"], masonry)
        self.assertEqual(snapshot["adaptive"]["material_demand_delayed_by_equipment"], {"cement-opc53-bag": 12})
        self.assertEqual(snapshot["site_diary"]["observations"], report_fields["observations"])
        if os.getenv("SONIC_REPORT_SAMPLE"):
            pdf = self.call("GET", path + "/pdf", "owner")
            self.assertTrue(pdf.content.startswith(b"%PDF"))
            Path(os.environ["SONIC_REPORT_SAMPLE"]).write_bytes(pdf.content)

        self.command(root, "owner", "suspend_project", {"reason": "Site handover pending"})
        self.command(root, "owner", "allocate_activity", assignment, 409)
        self.call("GET", recommendations, "owner", 409)
        self.command(root, "owner", "resume_project", {"reason": "Handover review completed"})
        incomplete = {"outcome": "incomplete", "reason": "Scope cancelled", "handover_reference": "HN-07"}
        self.command(root, "owner", "close_project", {**incomplete, "outcome": "completed"}, 409)
        self.command(root, "owner", "close_project", incomplete)
        self.assertEqual(self.call("GET", root + "/screens/plans", "owner").json()["project_status"], "incomplete")
        self.call("GET", path, "owner")
        self.command(root, "owner", "record_material", movement, 409)

    def test_optional_first_aid_photo_only_returns_a_follow_up(self):
        auth = {"Authorization": "Bearer " + self.users["worker"][1], "Content-Type": "image/png"}
        route = "/first-aid/photo-prompt"
        sample = BytesIO()
        Image.new("RGB", (4, 4)).save(sample, format="PNG")
        with patch.dict(os.environ, {"SONIC_FIRST_AID_GROQ_API_KEY": ""}):
            self.assertEqual(self.client.post(route, headers=auth, content=sample.getvalue()).status_code, 422)
            consent = {**auth, "X-Sonic-Photo-Consent": "yes"}
            response = self.client.post(route, headers=consent, content=sample.getvalue())
            self.assertEqual(response.json(), {"prompt": "check_in_person"})
        response = httpx.Response(200, request=httpx.Request("POST", "https://api.groq.com"), json={
            "choices": [{"message": {"content": '{"prompt":"check_wound"}'}}],
        })
        with (patch.dict(os.environ, {"SONIC_FIRST_AID_GROQ_API_KEY": "mock-photo-key"}),
              patch("sonic.first_aid.httpx.post", return_value=response) as provider):
            self.assertEqual(self.client.post(route, headers=consent, content=b"not a photo").status_code, 422)
            result = self.client.post(route, headers=consent, content=sample.getvalue())
            self.assertEqual(result.json(), {"prompt": "check_wound"})
            self.assertEqual(result.headers["cache-control"], "no-store")
            image = provider.call_args.kwargs["json"]["messages"][0]["content"][1]["image_url"]["url"]
            self.assertTrue(image.startswith("data:image/jpeg;base64,"))

    @unittest.skipUnless(os.getenv("SONIC_LIVE_GROQ") == "1" and (
        os.getenv("SONIC_CONSTRUCTION_GROQ_API_KEY") or os.getenv("GROQ_API_KEY")
    ),
                         "Live Groq credentials and opt-in required")
    def test_live_groq_structured_output(self):
        response = self.call("POST", "/voice/interpret", "worker",
                             body={"text": "ದಯವಿಟ್ಟು ನನಗೆ ಓವರ್‌ಟೈಮ್ ಅವಕಾಶಗಳು ಇರುವ ಪರದೆಯನ್ನು ತೋರಿಸಿ"})
        self.assertIn({"kind": "navigate", "data": {"screen": "overtime"}}, response.json()["intents"])


if __name__ == "__main__":
    unittest.main()
