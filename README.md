<p align="center">
  <img src="docs/hero.svg" width="100%"
       alt="Mabia AI. A danger sign is reported by phone at 00:00; a health worker confirms it at 00:41; drivers are rung in turn from 01:02; one accepts at 02:18; the facility is told at 04:12, before she arrives.">
</p>

# Mabia AI

**CHPS Emergency Response, Voice Outreach and Nutrition Coordination Platform**

An offline-first voice platform that calls pregnant women and caregivers in their own language over plain GSM — triaging danger signs, measuring dietary diversity, and dispatching community transport — so that silence is never mistaken for safety.

Built for the **UNICEF StartUp Lab · AI for Nurturing Care Hackathon 2026**. It began in the Northern, North East, Savannah, Upper East and Upper West Regions, and is now built for all sixteen regions of Ghana — see [Going national](#going-national) for what that does and does not yet cover.

> **Mabia** is the name of the language family spoken across most of Northern Ghana — Dagbani, Kusaal, Frafra and their siblings, where this started. It means *mother's child*, from **ma** (mother) and **bia** (child). The name stays; the reach is wider than the family.

**Live** → [mabia-ai.vercel.app](https://mabia-ai.vercel.app) · choose **Try the demo** on the first screen. No account is needed.

---

## See it work: the demo phones

<p align="center"><img src="docs/demo-phones.jpg" width="100%"
  alt="The Demo page. Four feature phones stand side by side: the mother's, the health worker's, a driver's and a family member's. The mother's screen shows a danger-sign question in Dagbani with the meaning of keys 1, 2 and 9. Under her phone the same line is given in English. A bar across the top shows seven steps from the call to the outcome, with the next thing to do."></p>

Open **Demo** and the whole service runs on four handsets you operate from the page: the mother's, the health worker's, a driver's and a family member's.

- **Start her check-in call** and her phone rings. Answer it, and Mabia speaks to her in her language, in the voice of our own language service. What she hears is shown in English under the phone.
- **Answer yes to a danger sign** and the worker's phone gets the alert. Nothing reaches the family or a driver until the worker confirms.
- **Confirm**, and the family is texted and the nearest driver's phone rings. Press 2 to decline as that driver and the next one is rung; press 1 to accept and the facility is told she is coming.
- The worker's handset also has the **USSD menu**, and the mother's can **flash the hotline**: a missed call that costs her nothing, which Mabia rings straight back.
- **She can speak.** On a yes or no question the mother's phone has a **Speak** key, and from her home screen she can **leave a voice message** in her own words. Mabia writes down what she said, puts it into English for her health worker, and looks for danger signs in her own words and in the English. The worker sees which word was heard, gets the recording too, and decides. With no microphone, sample answers and sample messages in her language stand in. English is the exception for now: our English recogniser is not reliable through the service yet, so an English answer is pressed on the keypad and an English message reaches the worker as a recording.
- **Play it for me** runs the whole story by itself, from the first ring to the outcome, and says in one line what each step is.

None of this is a recording of the product. Each key press goes through the same call flow a real handset reaches, to the same records; only the telephone network is pretended, so showing all of it costs nothing. **Start again** puts the demo data back.

## What a health worker sees

Every screen below is the running product against its own seeded data. Nothing is a mockup.

### Delay 2, made answerable on a quiet afternoon

<p align="center"><img src="docs/transport.jpg" width="100%"
  alt="The Transport screen. A run in progress: Hawa Sulemana, with Iddrisu Mohammed on a motorking from Kpale, and a field for where the driver says they are. Below it, each community on a line of time from care: Kpale at 95 minutes on a poor road."></p>

The map is drawn on **time from care**, not coordinates — because no driver in this system has coordinates, and none will. Riders in villages carry feature phones that report nothing, and dispatch has always worked on community. Each village sits at its *furthest* household; a mean would hide the compound an hour out. A broken line is a bad road.

The row that matters is the red one: **women enrolled here, and nothing registered that can carry them.** That is knowable on a Tuesday, and until this screen existed nothing in the product ever said it.

### The cascade, while it is running

<p align="center"><img src="docs/emergency.jpg" width="100%"
  alt="Hawa Sulemana's record. An open emergency reads: a driver is on the way. The drivers are listed in the order they were rung: Alhassan Yakubu could not come; Iddrisu Mohammed is on the way. Beside it are her care circle and what is known about her."></p>

The queue as it actually ran. One declined, one is coming. Before anyone accepts, the drivers **not yet tried** stay on the list — because whether two more can be rung or nobody is left is what decides if she waits or goes to find a car herself. Lower on the same record her eight WHO antenatal contacts are drawn as a **ruler of the schedule rather than a progress bar**: laid on the true week axis, so the way it tightens toward term is visible.

### The look

Glass panes over a picture of the Northern savannah at first light, in the device's own typeface, with a dark appearance for anyone who wants it. None of that is allowed to cost a health worker anything: **Sunlight** mode drops the picture and every translucent surface for black on white, and a phone that asks for less transparency, or reports very little memory, gets solid panes with nothing blurred.

---

## Run it

```bash
git clone https://github.com/NasamuAlhassan/Mabia-AI.git
cd Mabia-AI
./scripts/dev.sh
```

That is the whole setup. No Docker, no Postgres, no telephony account — SQLite and a built-in simulator cover all of it.

- **Web** → http://localhost:5173
- **API** → http://127.0.0.1:8000 (interactive docs at `/docs`)
- **Sign in** → `+233200000001` / PIN `1234` (development only; the sign-in screen shows these in dev mode and never in production)
- **Demo phones** → http://localhost:5173/demo

```bash
./scripts/test.sh    # 956 backend, 15 frontend
```

Two more checks look at the running app the way a visitor does, in a headless Edge or Chrome. Run them before a pitch or a practice, with `./scripts/dev.sh` running and `PUBLIC_DEMO=1` set for the backend:

```bash
backend/.venv/Scripts/python.exe scripts/check_demo.py play      # presses "Play it for me" and watches all seven steps
backend/.venv/Scripts/python.exe scripts/check_demo.py screens   # every screen in light, dark and sunlight, at desktop and phone width
```

On Linux and macOS the Python is `backend/.venv/bin/python`. Both report console errors and failed requests, and `screens` also reports anything that spills off the side of the screen.

## Make it call a real phone

Everything operational is entered on the **Setup** screen in the browser, not in a config file — a CHPS deployment gets handed to people who will never open a terminal.

1. Open **Setup**.
2. Switch the provider to **Africa's Talking** and paste your API key and username.
3. Enter your **voice number** — the number Africa's Talking issued you, which calls are placed *from* — and your **test phone**, which is the handset that rings. They are not the same number, and putting your own mobile in both is the commonest way to get this wrong.
4. Expose the API so Africa's Talking can call back:
   ```bash
   ngrok http 8000
   ```
   Paste the `https://…` URL into **Public callback URL**, and set the same URL as the voice callback on your number in the Africa's Talking dashboard.
5. Press **Place a test call**.

The Setup screen tells you what works right now and what is missing, in terms of what will actually go wrong. A missing callback URL doesn't say "field required" — it says the call will connect and then fall silent, which is what actually happens.

---

## Deploying

Two services. The web app is at **https://mabia-ai.vercel.app**, the API at **https://mabia-api.onrender.com**.

### Vercel — the web app

Root directory `frontend`. One environment variable:

| Variable | Value |
|---|---|
| `VITE_API_BASE` | `https://mabia-api.onrender.com` |

Leave it unset locally — Vite proxies `/api` to `127.0.0.1:8000`, so development needs no value at all.

### Render — the API

Root directory `backend`, from `render.yaml`:

| Variable | Value | Why |
|---|---|---|
| `CORS_ORIGINS` | `https://mabia-ai.vercel.app` | The web app's origin. Vercel preview URLs are allowed by pattern as well, so preview builds keep working. |
| `PUBLIC_BASE_URL` | `https://mabia-api.onrender.com` | Where Africa's Talking calls back during a call. Without it a call connects and then falls silent. |
| `JWT_SECRET` | generated | Sign-in tokens. |
| `WEBHOOK_TOKEN` | *not yet set* | Shared secret for the voice and USSD webhooks. When set, a request without `?token=<value>` is refused, and the callback URLs in the Africa's Talking dashboard must end in `?token=<value>`. Unset, anyone can post to the webhooks; Setup shows this as a red check. |
| `SEED_ON_START` | `1` | Seeds the demo caseload into an empty database. |
| `PUBLIC_DEMO` | `1` | Says the sign-in is public. Telephony then stays on the simulator whatever else is set, and the settings and the wording and voice of the calls cannot be edited, so one visitor cannot change the demo for the next or make it cost money. Remove it for a deployment that serves a real programme. |
| `DEMO_MODE` | `1` | Lets the Demo page put the seeded data back ("Start again"). Unset, it follows `SEED_ON_START`. A reset is refused unless the database also looks like a demo; the exact rule is in `backend/app/stage.py`. Set to `0` to switch it off outright. |
| `AUDIO_MACHINE_DIR` | *unset* | Where machine-made voice clips are kept. Unset, they go to `backend/audio/_machine/`, which is not committed and is emptied by every deploy on the free plan (they are made again on demand). Point it at a persistent disk to keep them. |
| `PYTHON_VERSION` | `3.11` | |
| `DATABASE_URL` | *not set* | Unset, the service uses SQLite on its own disk, which the free plan wipes on every deploy and every restart. Point it at Postgres to keep data. See the note below. |
| `CRON_TOKEN` | generated | Lets the scheduled workflows call `run-due` and `run-callbacks` without a user session. Nothing else accepts it. |
| `TEKYEREMA_URL` | `https://princealhassannasamu-tekyerema-lang.hf.space` | Our own language service, a Hugging Face Space: translation and speech for Dagbani and Kusaal (and Twi, Ewe and Hausa). No key. Tried **before** Khaya. Unset, nothing changes. Only fixed catalogue sentences are ever sent to it — never anything about a patient. |
| `GHANANLP_API_KEY` | *set in the dashboard* | Khaya translation and speech, now the fallback behind Tɛkyerɛma, and the only route for Frafra. Absent, the Voice screen reports Khaya as unconfigured and the platform runs on whatever audio is already recorded. |
| `TELEPHONY_PROVIDER` | `africastalking` | `simulator` runs the whole flow on screen with no account at all. |
| `AT_ENVIRONMENT` | `sandbox` or `live` | Two different hosts *and* two different usernames — in sandbox the username is literally `sandbox`. Mismatching them is a guaranteed 401, and the Setup screen now says so rather than showing green. |
| `AT_USERNAME` / `AT_API_KEY` | *set in the dashboard* | Africa's Talking. Absent, calls are simulator-only. |
| `AT_VOICE_NUMBER` | *set in the dashboard* | The number calls are placed **from**. Not your own handset — that goes in `TEST_PHONE`, which is the number that rings. |

The credential rows are declared in `render.yaml` with `sync: false`, so Render prompts for the value and never stores it in the repository.

**Set them on the host, not on the Setup screen.** Every setting falls back to an environment variable of the same name in upper case, and that fallback is not cosmetic: settings typed into Setup are written to the database, and a deployment on the free plan without Postgres has that disk wiped on every deploy. A key typed in worked until the next push and then stopped, with nothing on screen changing when it did. Setup now labels each field with which source is in force and whether it survives a deploy.

**On storage:** the live deployment is a demo and runs on SQLite on the service's own disk. The free plan wipes that disk on every deploy and every time the service wakes from sleep, so the seeded caseload comes back each time and nothing a visitor enters lasts. That is right for a demo and wrong for a pilot: set `DATABASE_URL` to a Postgres database before real women are enrolled. `psycopg2-binary` is already installed and `config.py` handles the legacy `postgres://` scheme Render still hands out.

**On the scheduler:** it is not a Render cron. Render has no free plan for cron services, and a blueprint declaring one fails validation — which rejects the *whole file*, silently, so the service stops taking new deploys and keeps serving the last good build. It lives in `.github/workflows/` instead: `outreach.yml` places the day's due calls each morning, `callbacks.yml` drains the hotline queue every ten minutes so a missed call at two in the morning is not answered next morning. Both need `CRON_TOKEN` as a repository secret.

**Two things that will bite if you change them.** `allow_credentials` must stay `False` while `allow_origins` can be `*` — browsers reject that combination outright and every request fails with an opaque CORS error. And `DATABASE_URL` pointing at Postgres without `psycopg2` installed gives a `ModuleNotFoundError` several frames inside SQLAlchemy; `config.py` now catches that at startup and says what to do.

---

## Going national

Two things in the platform only made sense in the north, and both are fixed:

- **Regions.** All sixteen are selectable, validated on the server, and defined once in `backend/app/data/foods.py` (the offline form carries a copy, and a test fails if the two differ). There is no default region any more: enrolment requires one, and a queued enrolment that arrives without one is kept as **Unknown** rather than being quietly filed as Northern.
- **Seasons.** The north has one rainy season; everywhere south of the savanna belt has two. A household's advice now follows its own region's calendar — lean season is May–August in the north and April–June in the south — instead of the northern one for everybody. A household whose region is unknown gets no seasonal adjustment and only the foods sold and grown everywhere.

**What is not done, plainly.** The nutrition calendar for the south is a first approximation, and the region-to-zone assignments (Oti and Bono East especially) have not been checked by anyone who works those regions. And **the southern food table is not written**: every food was built for the north, the northern-only ones are now tagged and never offered elsewhere, but nothing replaces them — plantain, cocoyam leaves, palm nut, year-round fish and the rest. Until it exists a southern household has fewer foods to be advised from, and a gap with nothing to fill it ends in "this needs a home visit". `GET /api/nutrition/foods?region=…` reports exactly which food groups that affects. That is nutrition content for whoever owns the food model, not something to guess.

The call prompts themselves still ask about northern foods by name (*tuo zaafi*, *ayoyo*, *baobab leaf*), and rewording them would invalidate their translations, so they are unchanged for now.

### The language layer

Translation and speech go through **Tɛkyerɛma**, our own Hugging Face Space (`PrinceAlhassanNasamu/tekyerema-lang`), first; Khaya is the fallback and MMS the local last resort. A human recording still outranks all of them and is never overwritten.

| | Tɛkyerɛma | Khaya | MMS |
|---|---|---|---|
| Dagbani, Kusaal | translate + speak | translate | Kusaal speak |
| Frafra | — | translate | — |
| Gonja | — | — | — (human voice only) |
| Twi, Ewe, Hausa | translate + speak | Twi, Ewe | — |

The Space is opt-in (`TEKYEREMA_URL`), so a laptop or a test run never reaches out by accident. **Twi, Ewe and Hausa are now product languages** on the backend: they have catalogue rows, can be translated and spoken through the Space, and a caller with no audio yet hears spoken English as before. Hausa has no route at all without the Space, and says so rather than marking every line failed. The language pickers in the web app (enrolment, Settings, Language) now offer all of them. Speech *recognition* is in the Space too, and it is deliberately **not wired into real calls**: it would send a caller's voice to another host, which is a consent decision before it is a plumbing one. It is wired in two places, and in both the voice belongs to the person at the screen. One is the "Try it" bench on the Language screen, where a signed-in worker records a few seconds of their own voice to see what the service hears. The other is the Demo page, where a visitor can answer a yes or no question aloud, or leave a voice message, on the mother's phone.

A service being ours does not make its output right. A probe left an English word in a Twi sentence. Everything it returns goes through the same validation as Khaya's, and a speaker still has to read it before it is trusted with a patient.

**That last sentence is enforced, not hoped for.** A clip that Tɛkyerɛma, Khaya or MMS generated is *held back* on calls until a person has marked its wording reviewed on the Voice screen; until then the caller hears plain English, which is the same fallback she gets for any line with no recording. Human recordings and the clips shipped in the repository are never held. Machine-made clips are kept apart from them, in `backend/audio/_machine/`, which is never committed: a clip found there is always treated as awaiting review, so one made during a demo can never be mistaken for a recording after a restart. The Demo page is the one place a held-back clip is heard, and it says so under the phone. The Voice status reports `held_back`, and `core_playable_coverage` — the share of the spine of every call that a caller actually hears in her language — which is the number to quote, not `core_coverage`. Approving a translation as it stands keeps its clip; changing the wording retires it. Two limits: review covers the *wording*, and a reviewer who approves text has not listened to how a voice model says it; and `ALLOW_UNREVIEWED_AUDIO=1` turns the gate off for a laptop demo, so it must never be set on a deployment that takes real calls. The rule is borrowed from the sister project F2M, where an unreviewed catalog resolves to English on every farmer-facing surface.

---

## The problem

Maternal mortality in Ghana stood at 234 per 100,000 live births in 2023, against an SDG target of under 70. Between 2019 and 2023 the Northern Region alone accounted for 10% of the country's neonatal deaths. Stunting reaches nearly 30% in the Northern and North East Regions, and only 26.4% of children aged 6–23 months receive a minimum acceptable diet.

These failures map onto the **Three Delays** (Thaddeus & Maine, 1994):

| Delay | What fails | What Mabia AI does |
|---|---|---|
| **1 — Deciding to seek care** | Helplines wait passively; they assume a woman already knows something is wrong | The system **calls her**, on a schedule anchored to her pregnancy |
| **2 — Reaching care** | Long distances, poor roads, almost no ambulances | A roster of community drivers ranked by who she trusts, rung in turn and accepted by keypad — and a woman in labour can press **2** and be put through to her own driver without waiting for anyone |
| **3 — Receiving adequate care** | Facilities learn of a case as the patient arrives; referral completion is never confirmed | Facility notified ahead with the reasons; case stays open until the outcome is logged |

---

## How it works

```mermaid
flowchart TD
    A[CHO enrols household<br/>offline, on device] --> B[(Append-only<br/>event log)]
    B --> C[Cloud scheduler<br/>WHO 8-contact model]
    C --> D[Outbound voice call<br/>in local language]
    D --> E[Danger-sign triage<br/>keypad, single digit]
    D --> F[Dietary diversity<br/>MDD-W / child MDD]
    F --> G[Nutrition engine<br/>gap × region × month × affordability]
    G --> D
    E --> H{Risk engine<br/>rule-based, explainable}
    H -->|Green| B
    H -->|Amber| I[CHO worklist<br/>follow up this week]
    H -->|Red| J[SMS alert to CHO]
    J --> K{CHO validates<br/>human in the loop}
    K --> L[Transport engine<br/>drivers by community]
    L --> M[Voice call to driver<br/>press 1 to accept]
    M --> N[Facility notified<br/>prepares resources]
    N --> O[CHO logs outcome:<br/>was care received?]
    O --> B
```

A caregiver can also reach the platform at any time: she rings and hangs up, and the system **calls her back** — so reaching help never depends on having airtime at the moment of crisis. She can press **9** at any point to be routed to an on-call nurse, or **2** to be connected straight to a driver.

That second one does not break *nothing dispatches before a human confirms*. That rule governs the platform ringing round a village on its own judgement and telling a man to leave his house. Pressing 2 is a call she could place herself — the only reason she cannot is that it is two in the morning and his number is written on a wall at home. Nothing is decided: no dispatch is recorded, no cascade starts, no family is messaged. She is handed a line, and her health worker is told it happened. If her village has nobody, she reaches a nurse — never silence. If nobody answers at any level of the cascade, the call still ends by telling her that her health worker has been alerted, and a RED is raised. **No call is permitted to end silently.**

---

## Six decisions worth knowing

**The event log is append-only because two writers act on the same patient by design** — the cloud scheduler writing call results, and the CHO recording a visit offline. Both append; neither overwrites, so a worker who syncs three days late cannot destroy data. Patient state and risk are *projections*, recomputed by folding the log, never stored as authoritative values.

**Ingest is idempotent on a client-generated id.** A worker on a failing 3G link can retry the same batch forever and the result is identical. This one property removes most sync bugs, and it is why enrolment generates its id on the device.

**SMS pushes, USSD pulls.** A USSD session can only be started by the person holding the handset, so it cannot be used to alert anyone. SMS carries the interrupt; USSD is how a CHO pulls her worklist with no mobile data at all.

**Nutrition advice is filtered by what she can actually get.** Northern Ghana has one rainy season, so May–August is a lean period when advice to *buy* food is not advice. In that window the engine shifts to gathered and stored foods — dried fish powder, groundnut paste, dawadawa, and baobab leaf and moringa, which grow locally and cost nothing. MDD-W (ten groups, women) and the child indicator (eight, including breast milk) are kept separate throughout and never conflated.

**The AI recommends; it never decides.** Every classification carries structured reason codes rendered in the worker's language, every escalation passes a named human, and every case is closed by a person. The engine is deterministic and auditable — the event log is shaped so models can be trained later, rather than claiming prediction without data.

**Speech is an enhancement layer, not a dependency.** The keypad path is complete and stands alone. Speech rides on top of it. The voices, the recognisers and the translation model for Dagbani, Kusaal, Twi, Ewe and Hausa are models our team lead trained on Ghanaian speech and text, served by our own language service. [`docs/DATA_AND_MODELS.md`](docs/DATA_AND_MODELS.md) lists every one with its data and licence. Khaya and Meta's MMS stay behind them as fallbacks. Frafra and Gonja have no model, and need a human voice. None of the models has been tuned for 8 kHz telephone audio yet, and that is the next step before speech is trusted on a real line. Recorded prompts drop into `backend/audio/<language>/` and are picked up automatically; anything missing falls back to spoken English so the flow is always testable.

---

## Stack

| Layer | Technology |
|---|---|
| Frontend | React, Vite, PWA, IndexedDB |
| Backend | Python, FastAPI, SQLAlchemy |
| Database | SQLite locally, PostgreSQL in the cloud |
| Intelligence | Rule engines for risk and nutrition that a worker can read and overrule; seasonal food model |
| Language | Our own speech and translation models for Dagbani, Kusaal, Twi, Ewe and Hausa, served by the Tɛkyerɛma Space |
| Communications | Africa's Talking Voice, SMS, USSD — or the built-in simulator |
| Deploy | Render (API) + Vercel (web) |

## Layout

```
backend/
  app/
    events.py          the append-only log and the fold
    engines/risk.py    Green / Amber / Red with reason codes
    engines/nutrition.py   gap × region × month × affordability
    data/foods.py      the seasonal food table for Northern Ghana
    telephony/ivr.py   the call state machine
    language/          translation, voices, and hearing a spoken answer
    her_words.py       danger signs in her own words, from a table of words
    understanding.py   danger signs in the English of what she said
    telephony/africastalking.py  |  telephony/simulator.py
    services.py        emergencies, dispatch, nurse cascade, no dead ends
    stage.py           what the Demo page shows: four handsets and one story
    api/               routes, incl. the voice and USSD webhooks
  tests/               956 tests
  audio/<language>/    recorded prompts, served publicly
  audio/_machine/      machine-made clips awaiting review; never committed
frontend/src/pages/    Dashboard, Patients, Patient, Visits, Transport, Reports, Settings, Demo
frontend/src/styles/   tokens, glass, shell, components, then one file per group of screens
frontend/src/glass/    the wallpaper and the glass, and which appearance is showing
scripts/               dev.sh, test.sh, check_demo.py
```

---

## What the tests actually check

Not coverage — the specific claims that would be embarrassing to have broken in
front of a judge. Several of these exist because a review broke the earlier
version live:

- A **DTMF timeout is never recorded as a denial**. A woman too weak or
  unfamiliar with a keypad to press anything used to be written down as having
  denied bleeding
- **Pressing 9 for a nurse keeps** everything she just reported
- A **late keypress does not re-fold the call** into the log and manufacture a
  clinical finding from one call
- A **driver whose phone is off advances the queue** instead of stranding the
  emergency
- **Two drivers cannot both accept**; double-tapping Confirm does not dispatch twice
- An **enrolment queued offline becomes a real patient**, and pushing it twice
  enrols one woman
- A **queued visit keeps the arm measurement**, the iron answer and the note
- A **late sync does not overwrite a newer reading**
- A **RED stays RED** until a human records the outcome
- **Distance escalates a symptom but not a missed tablet** — a poor road must
  not dispatch a vehicle at night because someone skipped iron
- A **call in which she reports nothing raises no emergency**, however high her
  standing risk already is. A routine check-in to a woman with a low arm
  measurement and a long road used to open one every time
- A **machine-made clip is never played to a real call unreviewed**, even after
  the database is lost, and never ships in the repository
- The **Demo page shows what the real flow did**: the same records, in order,
  with the family and the driver told only after a worker confirms
- On the **public demo nothing a visitor does outlasts them**: telephony stays
  on the simulator, the settings and the wording of the calls cannot be
  edited, and nobody can lock the published sign-in
- **Reset refuses a database that is not a demo**: one worker beyond the seeded
  four, or one call or text that ever left through a real provider, and it
  will not run
- A **slow answer from the language service cannot stall the app**: at most
  four requests to it run at once, each with a real time limit, and waiting
  for a clip never holds a database connection
- A **spoken answer that is not plainly a yes or a no is never recorded** as
  her answer. The phone says it did not understand, and she presses a key
- A **danger sign heard in a voice message only raises an alert**. Her family
  and the drivers hear nothing until a health worker has confirmed it
- A **device cannot write a voice message** into a woman's record, and what a
  message shows is text and nothing else
- **Text that is not words is never shown as what she said.** A recogniser
  that returns symbols or another script is refused
- A **danger word she denies raises nothing**, and her health worker is still
  shown the word and the "not" that was heard before it
- A **recording is measured by what is in it**, not by what its header claims,
  and on the public demo it is deleted after fifteen minutes
- **Advice rotates through her gaps** rather than repeating one sentence for a year
- **MDD-W is ten groups, the child indicator is eight**, and they never mix
- The **catalogue covers every line the platform says**, so a new danger sign
  cannot escape translation
- A **recorded human voice is never overwritten** by a generated one

## Status

Honest about the difference between built, partly built, and not built. An
earlier version of this table listed things as working that had no trigger, read
columns that did not exist, or lived in an empty directory — so this one is
written to be checkable.

| Component | Status |
|---|---|
| Append-only event log, idempotent sync, projections | **Working** |
| Risk engine with reason codes, human-in-the-loop | **Working** |
| Nutrition engine: gap-first, seasonal, affordability-aware | **Working** |
| IVR state machine, keypad triage, press-9 to a nurse | **Working** |
| Inbound hotline, flash-to-callback, nurse cascade, no dead ends | **Working** |
| Emergency validation, driver cascade, outcome logging | **Working** |
| CHO worklist, enrolment, visit recording, facility board | **Working** |
| Demo phones: the whole flow on four on-screen handsets, no telephony account | **Working** |
| The text the closing line promises her (her next visit) | **Working** |
| Outreach scheduler (run-due endpoint + daily cron) | **Working** |
| Call wording in Dagbani | **Working.** 80 of the 90 lines are shipped in the repo. 9 of them are marked stale because the English was rewritten after they were translated; they are kept and flagged, not deleted |
| Call wording in Kusaal | **Partly.** 18 of 90 lines are shipped in the repo. The rest are translated by our language service when a call first needs them, and wait for a speaker to approve them |
| Call wording in Twi, Ewe and Hausa | **Partly.** Translated by our language service when a call first needs them. None has been approved by a speaker yet |
| Call wording in Frafra and Gonja | **Not possible yet.** Our service has no model for either. Khaya can translate Frafra. Nothing translates Gonja, so it needs a person |
| Local-language *audio* | **Partly.** Tɛkyerɛma now speaks Dagbani, Kusaal, Twi, Ewe and Hausa, on demand and for free, and the Demo page plays it. On a **real** call those clips stay held back until a worker has listened and approved each one on the Language screen; approved so far: Kusaal 17/45 core lines, Dagbani 2/45. Anything not yet approved plays English |
| Speech recognition | **Demo stage only.** On the demo phones she can answer a yes/no question aloud and leave a message in her own words. Whatever is heard goes to her health worker, and a danger sign heard in it waits for the worker to confirm. How well it hears is measured per language in [`docs/evaluation/voice-understanding.md`](docs/evaluation/voice-understanding.md). It is not used on real calls: the recogniser is a hosted service, and nothing a patient says on a real line is sent to one. Before spoken answers are used there, the recogniser has to run on the programme's own machine (`TEKYEREMA_URL` pointed at a self-hosted copy). The keypad path is complete and stands alone |
| USSD worklist retrieval | Built; needs a live shared code to dial |
| Predictive models, DHIMS2 integration | Roadmap, and deliberately so — see below |

**On the audio, plainly:** the platform has real Dagbani *wording*, and since
Tɛkyerɛma it has a Dagbani *voice* too — but a machine's voice, which nobody
who speaks the language has yet listened to line by line. Two approved clips
stand against the forty-five lines every outreach call plays. So on a real call
today most of it is still English, the Demo page plays the machine voice and
labels it as unapproved, and the Language screen is where a speaker turns one
into the other: play, then approve or re-record.

The fallback is deliberate, and getting it wrong taught us something worth
writing down. `<Say>` is the provider's **English** text-to-speech voice; there
is no Dagbani, Kusaal, Frafra or Gonja voice behind it. An early build handed it
the Dagbani translation, reasoning that her language beats English. It does not:
what comes out is an English speaker failing at Dagbani orthography, which is
less use to the woman on the line than plain English. The rule is now explicit
and tested — a recording in her language is **played**, and anything without one
is **said** in English until a recording exists. The translation is what we
record and what we display. It is never what we speak.

That is also why coverage is reported as two numbers. The whole catalogue
includes thirty-four food messages of which a call plays one, and eight
next-visit intervals of which it plays one; averaging those with the greeting
every call opens with produces a figure that means nothing. The badge shows the
share of the lines every call actually walks through, and the fix for it is
either Khaya returning or a speaker sitting down with the recording list — which
the app generates, in priority order, and can record into directly.

**On the AI, plainly:** there are two kinds, and we keep them apart. Language
is done by models: speech recognition, translation and voices for five
Ghanaian languages, trained by our team lead on Ghanaian data. The first
dataset we name is UGSpeechData from the University of Ghana, as released in
WAXAL. [`docs/DATA_AND_MODELS.md`](docs/DATA_AND_MODELS.md) lists every
dataset and model with its owner and licence, and
[`docs/evaluation/`](docs/evaluation/) holds our own tests, each with the script
that produced it: how well a spoken danger sign is understood, and how the
Dagbani recogniser does on 100 clips of real speech (word error rate 0.372,
against 0.358 on its model card).

The triage and nutrition engines are deterministic rule
engines, not models. That is a choice, not a gap. A rule that fires because a
woman reported bleeding can be read, argued with and overruled by a health
worker; a model trained on data that does not yet exist cannot. The event log is
shaped so models can be trained once real programme data accumulates. Claiming
prediction today would be the easy thing and the wrong one.

## Team

| Member | Role |
|---|---|
| **Prince Nasamu Alhassan** | Engineering and AI lead — backend, speech models, risk and nutrition engines. University of Ghana, Legon (Mathematical Science with Computer Science) |
| **Joshua Akum Winyelsum** | Full-stack and design — CHPS Progressive Web App and interface. University for Development Studies, Tamale (Computer Science) |
| **Dawuda Mardia** | Nutrition and community research — owns the local-food model: seasonal availability, affordability, food groups and cultural food taboos. University for Development Studies, Tamale (Food and Nutrition) |

---

## Acknowledgements

Built for the KOICA–UNICEF Accelerating Entrepreneurship and Innovation in Ghana Project, UNICEF StartUp Lab.

Mabia AI does not replace national health information systems. It captures the out-of-facility community contacts that those systems structurally cannot see.
