# Mabia AI: project brief

Written on 2026-12-17 from the repository at commit `710dc81` (branch `audit/2026-12-17`).
Everything here was read from the code or run locally unless marked otherwise.

## Purpose and users

Mabia AI is a maternal-health coordination platform for Ghana's CHPS (community health) system,
built for the UNICEF StartUp Lab "AI for Nurturing Care" hackathon 2026. It:

- places scheduled voice calls (IVR, keypad answers) to pregnant women on the WHO eight-contact
  antenatal schedule, asking about danger signs and dietary diversity;
- classifies each woman GREEN / AMBER / RED with a deterministic rule engine;
- on RED, alerts her community health officer (CHO) by SMS; after the CHO confirms, texts her family
  and rings community drivers in turn until one accepts, then notifies the receiving facility;
- runs a missed-call hotline (she rings and hangs up; the platform calls back), with "press 9 for a
  nurse" and "press 2 for a driver";
- gives health workers an offline-first web app (PWA) to enrol households, record visits and follow
  emergencies.

Users: CHOs, nutrition officers, on-call nurses (web app, USSD); pregnant women and caregivers,
drivers, family members (phone calls and SMS only, no accounts).

The data is health data about identifiable women: names, phone numbers, pregnancy dates, reported
danger signs (bleeding, convulsions), family contacts, NHIS numbers.

## Stack and versions

| Layer | What | Version in use |
|---|---|---|
| Backend | Python, FastAPI, SQLAlchemy ORM, Pydantic | Python 3.11 on Render (`render.yaml`), 3.12 in the local `.venv`; fastapi 0.115.6, starlette 0.41.3 (transitive), SQLAlchemy 2.0.36, pydantic 2.10.4, uvicorn 0.34.0, httpx 0.28.1, python-multipart 0.0.20, psycopg2-binary 2.9.10, pytest 8.3.4 |
| Database | SQLite locally (`backend/mabia.db`), PostgreSQL on the live deployment (per README) | no migration tool; `create_all` plus a hand-written add-missing-columns step at startup |
| Frontend | React, React Router, Vite, vite-plugin-pwa, IndexedDB + WebCrypto | react 18.3.1, react-router-dom 6.30.4, vite 6.4.3, vite-plugin-pwa 0.21.2; Node 24 locally |
| Telephony | Africa's Talking Voice / SMS / USSD over HTTPS, or a built-in simulator | plain `httpx` calls, no SDK |
| Language | Tekyerema (the team's Hugging Face Space), Khaya / GhanaNLP, Meta MMS locally (optional torch) | HTTP APIs |
| Deploy | Render (API, `render.yaml`), Vercel (web, `frontend/vercel.json`), GitHub Actions as the scheduler | |

No linter, formatter, type checker or CI test workflow is configured in the repository.

## Architecture and main data flows

```
frontend/ (React PWA)  --Bearer JWT-->  backend/app (FastAPI)  -->  SQLite / Postgres
   IndexedDB outbox + encrypted cache        |  ^
                                             v  |  webhooks (unauthenticated form posts)
                                   Africa's Talking (voice, SMS, USSD)
GitHub Actions cron --X-Cron-Token--> /api/contacts/run-due, /api/telephony/run-callbacks
backend --HTTPS--> Tekyerema Space, Khaya API (translation and speech of fixed catalogue lines)
```

- **Event log** (`backend/app/events.py`, table `events`): append-only, idempotent on a client-generated
  UUIDv7. `PatientState` is a projection rebuilt by folding a patient's whole log
  (`refresh_state`), then classified by `engines/risk.py`.
- **Outreach loop**: enrolment builds eight `Contact` rows; `POST /api/contacts/run-due` (cron) places
  due calls through `telephony/service.py`; each keypress arrives at `POST /api/telephony/voice`
  and is advanced by the state machine in `telephony/ivr.py`; at the end `ivr.finalise` writes events
  and `services.raise_emergency` fires on RED.
- **Emergency loop** (`services.py`, `api/emergencies.py`): `pending_validation -> validated ->
  dispatching -> transporting -> arrived -> closed` (or `cancelled`, `no_transport`). Validation by a
  signed-in worker triggers family SMS and the driver cascade; a driver accepts by pressing 1 in a
  call; the facility is texted; a worker records the outcome, which is the only thing that clears a RED.
- **Hotline**: an inbound call is rejected and queued as a `CallbackRequest`; the cron drains the queue
  every ten minutes.
- **Offline sync** (`api/sync.py`, `frontend/src/db.js`): the device queues events in IndexedDB
  (payload AES-GCM encrypted with a non-extractable key) and pushes batches to `/api/sync/push`, which
  can also materialise a queued enrolment into a patient.
- **Language pipeline** (`language/pipeline.py`): catalogue of English lines -> translate -> validate ->
  synthesise or record -> files under `backend/audio/<language>/`, served publicly at `/audio`. The
  uncommitted work committed as `710dc81` adds a gate: machine-made clips do not play until the wording
  is marked reviewed.
- **Settings** (`settings_store.py`): telephony credentials and options live in the `settings` table,
  edited from the Setup screen, with environment-variable fallback.

## Install, build, run, test

| Task | Command | Note |
|---|---|---|
| Run everything | `./scripts/dev.sh` | POSIX only: uses `backend/.venv/bin/...`, which does not exist in a Windows venv |
| Backend install | `python -m venv backend/.venv && pip install -r backend/requirements.txt` | |
| Backend run | `uvicorn app.main:app --reload --port 8000` from `backend/` | seeds a demo caseload into an empty database unless `SEED_ON_START` is not `1` |
| Backend tests | `python -m pytest tests/ -q` from `backend/` | 328 tests; each module points `DATABASE_URL` at a temp SQLite file |
| Frontend install | `npm install` in `frontend/` | |
| Frontend dev / build | `npm run dev` / `npm run build` | Vite proxies `/api` and `/audio` to `127.0.0.1:8000` |
| Frontend tests | `npm test` (`node --test test/*.test.mjs`) | 12 tests, offline outbox only |
| Both test suites | `./scripts/test.sh` | POSIX only, same reason |

## Entry points

HTTP routers, all under `backend/app/api/` and mounted in `backend/app/main.py`:

| Prefix | Auth | What |
|---|---|---|
| `/api/auth` | none for `login`; Bearer for `me` | phone + four-digit PIN sign-in, in-memory rate limit |
| `/api/setup` | Bearer (any role) | read and write telephony settings, test call, test SMS |
| `/api/patients` | Bearer | enrol, list, detail, record observations |
| `/api/contacts` | Bearer, or `X-Cron-Token` for `run-due` | schedule, due list, the outreach run |
| `/api/circle` | Bearer (`/roles` open) | care circle read and upsert |
| `/api/drivers` | Bearer | roster, coverage map, queue for a patient, location notes |
| `/api/worklist` | Bearer | prioritised caseload, nutrition view |
| `/api/emergencies` | Bearer | list, validate, outcome, cancel, dispatch override, next driver |
| `/api/telephony/voice`, `/ussd` | **none** (provider webhooks) | IVR turns, call end, USSD worklist |
| `/api/telephony/run-callbacks` | Bearer or `X-Cron-Token` | drain the hotline queue |
| `/api/telephony/flash` | Bearer | simulate a missed call |
| `/api/simulator` | Bearer | on-screen handsets, recent SMS, press a key (calls the real webhook) |
| `/api/nutrition` | open for reference data; Bearer for `assess` | instruments, regions, food table, score a recall |
| `/api/language` | Bearer | catalogue status, translate, speak, edit, upload or clear audio, preview |
| `/api/sync` | Bearer | push (idempotent ingest), pull |
| `/api/facility` | Bearer (`/list` open) | inbound board, mark arrived |
| `/api/metrics` | Bearer | indicators and the Three Delays funnel |
| `/api/health`, `/`, `/docs`, `/openapi.json` | none | |
| `/audio/*` | none (static mount) | prompt recordings fetched by the telephony provider |

Jobs: `.github/workflows/outreach.yml` (daily 08:00 UTC, `run-due`) and `callbacks.yml` (every ten
minutes, `run-callbacks`), both against the live Render URL with the `CRON_TOKEN` secret.

CLIs: `backend/ingest_studio_audio.py`, `backend/file_studio_batch.py`,
`backend/scripts_generate_placeholder_audio.py` (audio housekeeping, run by hand).

Startup hook (`main.py:58`): `create_all`, `migrate.add_missing_columns`, optional `seed`.

## Data stores

- Relational database: `users`, `facilities`, `nurse_shifts`, `drivers`, `patients`, `children`,
  `events`, `patient_state`, `contacts`, `call_sessions`, `messages`, `ussd_sessions`,
  `callback_requests`, `emergencies`, `dispatches`, `care_circle`, `phrases`, `settings`
  (`backend/app/models.py`). The Africa's Talking API key is stored in `settings` in clear text.
- Files: `backend/audio/<language>/*.wav|mp3|ogg`, written by uploads and synthesis, served publicly.
  `backend/app/language/translations.json` is the committed translation cache.
- Browser: `localStorage` (JWT, user, device id, last phone), IndexedDB `mabia` (outbox, response
  cache, one non-extractable AES-GCM key), service-worker precache of the app shell.
- Process memory: the login attempt counter (`api/auth.py`), the MMS model cache.

## Trust boundaries

- **Outside input, unauthenticated**: `/api/auth/login`; `/api/telephony/voice` and `/ussd` (anyone who
  can reach the URL can post a form; nothing in the code checks that the caller is the provider);
  `/audio`; the open reference endpoints; `/docs`.
- **Outside input, authenticated**: every Bearer route. The token is a hand-rolled HS256 JWT
  (`security.py`), 12-hour lifetime, signed with `JWT_SECRET` (default `dev-secret-change-me`).
- **Roles**: `User.role` is one of `cho`, `nutrition_officer`, `nurse`, `admin`, but no route checks it.
  Scoping, where present, is by `patient_in_reach` (assigned CHO or same facility).
- **Accounts**: users exist only through `seed.py` (four demo workers, PIN `1234`); there is no
  endpoint to create a user or change a PIN. The README publishes one of these sign-ins for the live
  site.
- **Secrets**: `JWT_SECRET`, `CRON_TOKEN`, `AT_API_KEY`, `GHANANLP_API_KEY`, `DATABASE_URL` in the
  host environment; `at_api_key` optionally in the `settings` table; `CRON_TOKEN` as a GitHub secret.
  No secret values are committed (checked `.env.example`, `render.yaml`, workflows).
- **Outbound**: Africa's Talking (calls and SMS carry patient names and phone numbers), Tekyerema and
  Khaya (catalogue text; the `/api/language/preview` route sends caller-supplied text).

## External services

Africa's Talking (voice, SMS, USSD); Hugging Face Space `tekyerema-lang`; Khaya / GhanaNLP;
Render (API host, Postgres); Vercel (web host); GitHub Actions (scheduler). None of these was
contacted during this audit.

## Where a defect would do the most damage

1. **Telephony webhooks and the IVR state machine** (`api/telephony.py`, `telephony/ivr.py`). They are
   public, unauthenticated, and they write clinical findings, raise emergencies, record driver
   acceptance and place outbound calls. A forged or replayed request, or a wrong transition, either
   hides a danger sign or fabricates one.
2. **The emergency pipeline** (`services.py`, `api/emergencies.py`, `api/facility.py`). The product's
   promise is that no call ends without a health worker being told. A dropped alert, a stuck status, a
   double dispatch or a wrongly cleared RED is a patient-safety failure.
3. **Authentication and access control** (`security.py`, `api/auth.py`, every router). Four-digit PINs,
   seeded accounts, no role checks and per-route scoping decide who can read health records and who
   can redirect alerts or switch telephony off.
4. **The event log, the fold and offline sync** (`events.py`, `engines/risk.py`, `api/sync.py`,
   `frontend/src/db.js`). The log is the source of truth and sync is the only path for work recorded
   without signal. A defect loses a household or computes the wrong risk level.
5. **The language and audio pipeline** (`language/*`, `api/language.py`). It writes files that are
   served publicly and played to patients; a wrong, unreviewed or misfiled clip is spoken to a woman
   in an emergency call.
6. **Deployment configuration** (`config.py`, `main.py`, `render.yaml`, workflows, `seed.py`).
   Insecure defaults (secret, seeding, CORS) and the startup schema step decide whether the live
   service is safe and whether it boots.
