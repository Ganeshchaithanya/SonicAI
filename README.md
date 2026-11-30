# SonicAI

## Hackathon judge startup

```sh
docker compose up --build
```

Open **http://localhost:3000**. Compose serves the app with three demo roles and a seeded project per browser. No `.env` file or provider keys are required. Choose **Switch role → Worker**, tap the microphone and say **Present**. Review the check-in, then use the same microphone control to say **Confirm**. Ask **What should I do today?**. Contractors can ask **What should we do tomorrow?** or **How much budget is left?** without a language-model key.

See [the pitch deck](output/pdf/sonicai-hackathon-pitch.pdf) and [the timed demo run sheet](output/SUBMISSION.md).

## Frontend preview

Run `python -m sonic.preview --port 8765` after installing the requirements, then open `http://127.0.0.1:8765/app/`. The preview creates a temporary sample database and starts its own report worker. Select **Switch role** to explore Contractor, Worker, or Engineer without credentials. Preview data resets when the server restarts.

The regular API at `/` serves the same frontend with bearer-token sign-in. The sample-role route is exclusive to the isolated preview process. The frontend connects to the API for project access, attendance, work plans, equipment, materials, purchases, budget, pay, food, overtime, history and PDF reports. You can use Wispr Flow in the transcript field. Speech recognition and playback availability depend on the device or configured providers.

The SOS command or button opens First Aid with India's emergency contact, general first-aid guidance by description or topic, and a local photo preview. Photos are neither uploaded nor used to assess injuries. The clinical first-aid service and image analysis are still pending. Equipment faults are recorded from the Machinery tab in Providers.

Tap the bottom-center voice button, allow microphone access if prompted, and speak in your SonicAI profile language. SonicAI sends the recording automatically and plays the reply aloud. The browser microphone works without an installation or developer key. For optional **Hey Sonic** detection on compatible browsers, say **Enable hands-free**. To dictate with a signed-in Wispr Flow desktop app, select **Profile → Voice and playback → Use Wispr Flow desktop**, match your Wispr and SonicAI languages, then open the voice button and use your Wispr shortcut.

The worker’s Today screen has four quick questions for work, attendance, meals, and overtime. Tap a question or ask it with **Speak**. SonicAI opens the relevant screen and leaves the answer above it. **Listen again** repeats the reply using an available device voice or the configured speech service. Check-in, check-out, and lunch changes still require confirmation.

The contractor navigation groups reviews under Approvals, food/items/machinery under Providers, and regular pay, overtime pay, lunch, and medical treatment expenses under Budget. The contractor and worker can open their respective attendance calendars from the top-right calendar button. Workers can record lunch breaks from Today. Select a worker card in the contractor’s Workers screen for that person’s shift history. Engineers have Home, Roadmap, Plan approval, Equipment and Reports. All roles can update their own name, trade, region, and language. Workers can create a profile from sign-in and join projects through the contractor. Existing installations should run `python -m sonic.admin init-db` to create the profile, staffing and project document tables.

Under Providers, save a referenced and dated rate for a meal or item. Drafting from a saved item quote calculates the total from quantity and snapshots the rate. A changed or expired quote requires a new draft before approval. Approved meal batches for a provider with saved rates use the applicable per-meal prices and contribute to the lunch commitment in Budget. Existing equipment rental rates continue to drive allocation estimates. Rates are project records and are not synchronized with external vendors.

**Projects** lets users leave or reopen a project while keeping their account signed in. Contractors can create a project, browse profiles that workers have opted into the directory, or publish and close staffing calls. Workers can express interest in the app. A contractor explicitly grants project membership when selecting a worker. Staffing calls do not send an external message.

**Roadmap** displays a timeline and verified progress for approved work. Contractors can upload project references of up to 8 MB each and request an engineering roadmap. Assigned engineers can download references and submit dated milestones and required items. Uploaded files are stored privately and downloaded as attachments. The manual submissions are separate from contractor approvals and allocations. Automatic document extraction is pending.

Try “Hey Sonic, open roadmap,” “leave current project,” “open project Kaveri Residences,” “create a new project,” “request roadmap,” or “publish staffing call.” Project changes still go through confirmation. Hands-free recognition depends on the browser. Typed or Wispr Flow transcripts can exercise these routes without audio.

Try **Press Budget** or **Read screen**. Tap the microphone in an open form to say **Set title to Site plan** or **Confirm**. These commands use the same validation as touch. Use **Spoken replies** in Profile to change automatic playback.

Budget shows committed versus approved funding and a category chart using the same ledger totals as the rest of the app. Provider meals and equipment rental commitments are included. Amounts use lakh and thousand wording in the selected language, including spoken budget replies. The ledger keeps exact paise values.

The preview uses an [illustrative site photograph from Unsplash](https://unsplash.com/photos/construction-of-several-high-rise-buildings-is-underway-gROCANC38BU).

SonicAI is a FastAPI modular monolith. The API and a separate report worker share the same codebase and PostgreSQL database. PostgreSQL uses row locks for project commands. The local SQLite demo serializes those write transactions before checking budget or other shared state. Use PostgreSQL for multi-user deployments.

## Run in PowerShell

```powershell
python -m pip install -r requirements.txt
# Set DATABASE_URL to a connection string for an existing PostgreSQL database.
# Example format: postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE
python -m sonic.admin init-db
python -m sonic.admin create-user contractor "Site Owner" --language kn-IN
python -m sonic.admin create-user worker "Site Worker" --language hi-IN
python -m sonic.admin create-user engineer "Site Engineer" --language ta-IN
python -m uvicorn sonic.api:app
```

In a second terminal with the same database configuration, run `python -m sonic.worker`. Open the API documentation at `http://127.0.0.1:8000/docs` and authorize with a token emitted by the CLI. Roles come from the authenticated profile. The CLI is the current provisioning path. Tokens are hashed at rest. Schema setup is for fresh installations and a production rollout needs migrations, identity lifecycle management, and access monitoring.

## API flow

1. Create a project as a contractor through `POST /projects` and add users through the member endpoint.
2. Draft a plan, record engineer sign-off when required, and approve or deny the plan as contractor. Assign work from an approved plan.
3. Workers check in and out, select food and respond to their overtime offers. Contractors handle the corresponding approvals, purchase requests and arrivals, equipment status, and payment recording. Approval and arrival entries are internal records. Supplier, hotel and bank integrations are future work.
4. Verify an assignment or scheduled activity with a measured quantity, unit and evidence reference. Confirm a site report using its date and optional dictated sections. The JSON and printable A4 PDF come from the same frozen snapshot. The PDF uses English form labels and renders dictated content in its original supported script.
5. Use `GET /me` for role-specific localized screen labels and `GET /projects/{id}/screens/{screen}` for each screen's data. Workers can send device coordinates with explicit consent during an active shift. Only the project owner sees the latest reading. Readings expire after 15 minutes, can be deleted by the worker, and are deleted on checkout. The frontend requests device permission and allows the worker to stop sharing.

Project commands accept `kind`, `data`, a client-generated UUID `request_id`, and `confirmed: true`. Retries of the same command retain the original event. The event log records actors, timestamps and references. Contractor approval, engineer sign-off and worker consent have distinct permissions.

### Food and overtime

- Workers can select a meal or decline for a service date, and can revise a pending preference. Contractors decide individual selections before approving a same-day batch for a named hotel. A confirmed external provider reference is required to record hotel acceptance, preparation, delivery or cancellation. Status entries are recorded by the contractor. The backend does not submit orders to hotels.
- Workers can register interest in overtime for a specific date. Contractors can review interest and issue a separate dated offer with a duration. Only the offered worker can give consent. Recorded consent is separate from actual hours, safety checks and payroll.
- `GET /commands` lists the command schemas allowed for the authenticated role. The Food and Overtime screens expose status codes for visible records. `GET /projects/{id}/screens/history?category=food` and `?category=overtime` expose category history with the same role and worker visibility rules.

### Equipment, activities, and adaptive planning

1. Register an asset with its inventory tag, category, capacity, ownership, and current site location. For rented machinery also record its rate and return date. Assets can be explicitly attached to another project owned by the same contractor. Bookings share the asset's calendar across those projects. A location change records a handover as unavailable and requires inspection at the new site.
2. Record a passing inspection, including certificate reference and validity. Record operator requirements with the asset or use `configure_equipment_operator` with evidence. Use `verify_operator` to record the worker's qualification and expiry. Date-specific worker availability can come from an explicit roster or a check-in. These are authenticated records entered by project users. Issuer verification, permit decisions, and real operating conditions require site procedures.
3. Define dated activities and their equipment, crew, predecessors, materials, duration and priority before approving the plan. Use `record_material` to record received or consumed quantities with a specification-and-unit identifier. Inventory and activity reservations are reconciled independently of supplier arrival records.
4. Read `GET /projects/{id}/recommendations?day=YYYY-MM-DD`. OR-Tools CP-SAT checks overlapping equipment bookings, crew allocation, material stock and equipment rental headroom within the 08:00–17:00 Asia/Kolkata planning window. It evaluates only activities with verified predecessors. The response includes work to consider, blocks and dependencies, deferred demand and a conditional shift forecast. Only an explicit `allocate_activity` command creates bookings and reserves stock.
5. A confirmed worker fault report with a safety defect puts the asset on hold immediately for scheduling. New allocations are blocked and existing allocations show that review is required. A contractor records inspection and explicitly resolves the referenced fault. A breakdown or maintenance status also requires a passing inspection and an available status. An expected restoration date remains an estimate.
6. Use `suspend_project` to pause new shifts and allocations, `resume_project` to reopen operations, and `close_project` with the outcome and a handover reference. Release outstanding manual reservations, end open shifts, and verify or cancel active allocations before closing. Completed handover requires verification of approved activities and legacy assignments. Incomplete handover retains the history. Closed projects can still generate reports.

The live recommendation is a single-shift scenario based on the approved work recorded in SonicAI. The dependency chain records a minimum using task duration before resource delays. The completion date is shown only when all remaining approved activities fit the assessed shift. Rental comparisons use the recorded rate. Live quotes, a multi-day resource forecast, learned recovery predictions, and certified operator registries are pending.

## Voice

The Docker demo includes Whisper models for keyless microphone capture over HTTPS. The browser records a short clip and prepares 16 kHz mono PCM before sending it to SonicAI. The server selects an English, Hindi, Kannada, Tamil or Telugu model using the user's profile language, which also determines the spoken reply language. The Indic models come from [Speech Lab, IIT Madras](https://huggingface.co/vasista22/models), with [whisper.cpp conversions and licenses](https://huggingface.co/ukta-app/indic-whisper-ggml) included in the image. For standalone installs, set `SONIC_WHISPER_MODEL` to a local multilingual whisper.cpp model file. Optionally place `speech-hi.bin`, `speech-kn.bin`, `speech-ta.bin` and `speech-te.bin` alongside it for language-specific recognition. Set the server-only `WISPR_FLOW_API_KEY` to use the [Wispr Voice Interface API](https://api-docs.wisprflow.ai/rest_api), which [requires approved access](https://api-docs.wisprflow.ai/quickstart). The `/voice/transcribe` response identifies the recognizer in its `X-Sonic-Transcription-Provider` header. Say **Enable hands free** first to enable short voice-activity-triggered clips while the app is open. Say **Hey Sonic, stop listening** to release the microphone.

`POST /onboarding/language` recognizes the five supported language names and returns an app locale. After authentication, `PATCH /me` can apply a reviewed language change. Exact screen labels work locally. Set `SONIC_CONSTRUCTION_GROQ_API_KEY` in the process environment to use semantic routing for multilingual or mixed-language transcripts. `GROQ_API_KEY` is a fallback for existing installations. `GROQ_MODEL` defaults to `openai/gpt-oss-20b`. The adapter uses [Groq strict JSON Schema](https://console.groq.com/docs/structured-outputs) with a single nonstreaming, tool-free request. Conditional schedule requests can open a verified plan scenario without a key. Proposed commands go through separate deterministic validation and confirmation. The transcript stays in its original language during interpretation and is discarded by the API after the request.

On the SOS screen, the app can read first-aid guidance in English, Hindi, Kannada, Tamil or Telugu using the symptoms the user describes. A photo can prompt a checklist alongside the description. Set the separate `SONIC_FIRST_AID_GROQ_API_KEY` to offer photo-assisted questions. The user explicitly sends the selected photo for that step. The application removes metadata, sends a resized image over HTTPS, and uses the response only to choose a follow-up question. Emergency guidance is driven by signs a person can check at the scene.

Common read-only questions get a short answer from verified project records. Planning and report explanations can give more detail. Unmatched requests can use the configured Groq model with relevant question examples and authorized record context. The command endpoint still validates intent fields, permissions and user confirmation. Spoken replies use a matching browser device voice or keyless server-side eSpeak NG in the Docker image. Set `SARVAM_API_KEY` to optionally synthesize replies with [Sarvam Bulbul](https://docs.sarvam.ai/api-reference/text-to-speech/convert) for users who enable the configured speech service.

The [question bank](sonic/question_bank.tsv) covers English, Hindi, Kannada, Tamil and Telugu. The packaged multilingual E5 encoder compares the full transcript with these examples. SonicAI checks the user's project membership and role, reads the relevant records, and sends an answer to the matching screen and speech playback. Questions that contain several requests or fail to match can prompt for clarification. SOS goes to First Aid before question matching. On non-Docker installs, set `SONIC_QUESTION_MODEL` to a directory containing the quantized E5 ONNX model as `model.onnx` and `sentencepiece.bpe.model`. The known-phrase and lexical pathways still work without those files.

| What the user asks about | What the backend reads | Where the answer appears |
| --- | --- | --- |
| My attendance, check-in time, breaks, assigned work, or location sharing | The signed-in worker's shift, assignments, and active sharing state | Today or Attendance calendar |
| My food or extra hours | The worker's latest meal selection and applicable overtime offer | Food or Overtime |
| Equipment holds, readiness, or planning alternatives | Current equipment status, readiness restrictions and scheduling constraints | Equipment or Work plan |
| Available budget, committed expenses, wages, meals, or medical costs | The project budget and recorded spending breakdown | Budget or permitted overview |
| Supplier quotes, deliveries and material stock | Current quotes, recorded arrivals and available inventory | Providers |
| Approvals, verified work, or attached documents | Role-specific review status, verified activities and uploaded references | Approvals or Roadmap |
| Report readiness or what the contractor recorded | The latest report request and its confirmed snapshot | Reports |
| Staffing, profile, site or history | Open project calls and role-visible account and project records | Staffing, Profile, Projects or History |

The browser microphone is the default voice input. It uses Wispr Voice Interface when a developer key is configured. Desktop Flow dictation remains available through the profile voice settings. Wispr's Notetaker MCP is authorized separately for saved recordings. SonicAI handles project decisions and plays replies through a device voice or its speech output service.

Use `POST /projects/{id}/voice/interpret` for project-aware commands. For semantic requests, this route sends Groq up to 20 role-visible record references and up to 30 project asset names, tags, locations, and statuses along with the transcript. The client confirms every proposed project command through the normal command endpoint.

### Wispr Flow MCP

Open **Profile → Wispr Flow MCP → Manage connection** or say **Open Wispr Flow**. Select **Connect Wispr Flow → Continue to Wispr Flow**, sign in and review the account-wide read grant, then select **Check connection**. Say **Search Wispr meetings for site handover** to search Notetaker and hear the result count. Meeting details are shown in the requesting browser. The meeting search uses `https://api.wisprflow.ai/connect/mcp`. [Wispr Flow MCP authorization and access](https://docs.wisprflow.ai/articles/9551372685-connect-an-mcp-client-to-wispr-flow-remote-mcp-server)

Contractors can record a site update in Notetaker, then open **Reports → Import Notetaker transcript**. Say **Draft a report from Wispr Flow site handover** to open the same workflow and search by title. Choose a recording with a transcript, review the work and materials in the draft, and say **Confirm** or use the confirmation button. The date defaults to the recording's date in the site's timezone when Wispr provides it. Drafts use a maximum of 4,000 characters, with a notice for longer transcripts. Among the app's five languages, Wispr currently lists English and Hindi for Notetaker recording. [Notetaker language support](https://docs.wisprflow.ai/articles/3512887047-use-notetaker-with-multiple-languages)

The integration uses OAuth with PKCE and works without a Groq or Wispr API key. A connection belongs to the signed-in SonicAI user and browser. Tokens stay in server memory for up to eight hours and connections reset on server restart. Use **Disconnect Wispr Flow** to remove the local session and request revocation. Run a single SonicAI server process for the current in-memory connection store.

Loopback previews infer the callback from their origin. On a hosted workspace set `WISPR_MCP_CALLBACK_URL` to the public HTTPS URL ending in `/integrations/wispr/callback` on the same origin as the app. Omit query strings from callback access logs. Hosted workspaces without a callback can still run the main app.

### Voice to daily report

Dictate into Wispr Flow, for example “Create today's report. Light rain after lunch. Mixer MX-01 was unavailable and slab casting was delayed.” Submit the transcript to the project voice route and review the `request_report` proposal. Confirm that proposal through the command endpoint. Use the resulting event ID to read `GET /projects/{id}/reports/{report_id}`, then append `/pdf` to print when ready. Dictated text appears in the contractor diary. Verified quantities, attendance, booked costs, material records and equipment conditions come from stored project data. No inventory or equipment status is changed when a diary is confirmed.

The layout draws on [WSDOT's Inspector's Daily Report](https://wsdot.wa.gov/publications/fulltext/forms/422-004.pdf) and [FHWA's Inspector's Daily Record of Construction Operations](https://highways.dot.gov/media/44421). The worker uses the confirmed input state, so later changes never alter the submitted report. The Docker image includes Noto fonts for the supported scripts. Windows uses Nirmala UI when available. Set `SONIC_REPORT_FONT` to override the font with a local TrueType font covering the script content in the report.

## Forecast evaluation

The report publishes an experimental persistence baseline using the count of verified work records on the last observed work day. It recalculates from evidence in each snapshot. The count measures recorded activity and carries no schedule, productivity, or safety guarantee.

Run `python -m sonic.evaluate observations.csv` with a project series of complete daily observations, including verified zero days. This compares persistence and a trailing-week mean in a chronological next-day holdout. Add `--catboost` after installing CatBoost in a compatible Python environment to compare that candidate on the same holdout. Keep the baseline until real project data supports a replacement. Split by project and use walk-forward evaluation before making a cross-project deployment decision.

## Verification and scope

Run `python -m unittest discover -s tests -v`. The integration suite exercises all roles, project isolation, duplicate requests, plan clearance, location access and checkout cleanup, constraint-based scheduling and equipment holds, project handover, report processing, PDF delivery, and mocked Groq interpretation. Set `SONIC_LIVE_GROQ=1` with a new construction key to include the live provider test. Apply `python -m sonic.admin init-db` before running the upgraded service to create the new equipment and report input tables.

To repeat the 300-activity and concurrent-write stress suite in PowerShell, run:

```powershell
$env:PYTHONPATH = (Get-Location).Path
python tests/stress_extreme.py
# Optional. Point to a test PostgreSQL database with permission to create a schema.
$env:SONIC_STRESS_POSTGRES_URL = 'postgresql+psycopg://USER:PASSWORD@HOST:5432/TEST_DB'
python tests/stress_extreme.py
```

Each run generates synthetic data. The PostgreSQL run creates and cleans up its own schema. Results are written under `output/` and labeled by database engine.

The submission preview uses Porcelain Sand, Dark Espresso and Chilli Flare. Interface translations cover English, Hindi, Kannada, Tamil and Telugu across navigation, forms, charts and common validation messages. Supplemental static translations are machine-assisted and may need native-speaker review. Project records retain their input language. Native browser prompts and exported PDF headings can differ from the interface language.

Other pending work includes image-assisted first aid, full translations of errors and documents, worker self-service onboarding, dialogue state, identity lifecycle, deployment migrations, payroll calculation and reconciliation, supplier and hotel fulfillment, full document workflows, multi-day scheduling, and validated forecasting with real project data. Current work verification records an authenticated contractor's assertion and evidence reference. It does not independently inspect or verify the evidence.
