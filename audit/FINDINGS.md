# Findings register

Audit of 2026-12-17, branch `audit/2026-12-17`. Paths are relative to the repository root.
`<scratch>` is the session's temporary directory (outside the repository). Proof scripts named below
are in `<scratch>/agents/` (auditors) and `<scratch>/agents/verify/` (independent verifiers); they
are not part of the repository.

**Status values.**
- *suspected*: reported by one auditor (often with a script) and not re-checked by anyone else.
- *confirmed*: reproduced a second time, by a different agent or by a test written to fail first.
- *fixed*: changed on the branch, with a regression test that failed before the change and passes
  after, and the full suite green.
- *verified*: fixed, then re-checked by the Phase 6 re-audit agent, which had not seen the reasoning.
- *needs decision*: confirmed, but the fix needs the owner (deleting data or files, a product or
  schema choice, a deployment change, or a major upgrade).
- *won't fix*: deliberately left.

**Severity.**
- Critical: full compromise, admin takeover, or major data loss or exposure.
- High: serious security or reliability impact.
- Medium: a real weakness under specific conditions.
- Low: minor.

**How findings were checked.**
- Six auditors, one per risk area, reported more than 70 findings.
- Every Critical and High, and most Mediums, then went either to a different agent told to disprove
  them (`verify/v_auth_*`, `v_tela_*`, `v_telb_*`, `v_emd_*`), or to a test in
  `backend/tests/test_audit.py` written to fail before the fix.
- Findings that neither route reached stay *suspected*.

---

## Critical

### AUTH-1 — The published demo sign-in reaches the live service and cannot be changed
- **Status:** needs decision.
  - Confirmed from the repository: `verify/v_auth_12_extras.py` shows that an empty database seeded on
    start accepts the README pair, and that all four seeded accounts share PIN `1234`.
  - Whether the live database still holds these accounts was **not assessed**: there is no access to it.
- **Location:**
  - `README.md:16` and `:56` give the sign-in.
  - `backend/app/seed.py:16` and `:37-48` create the accounts.
  - `render.yaml:23` sets `SEED_ON_START=1`.
  - No route creates a user or changes a PIN.
- **Why Critical:**
  - Anyone who reads the README can sign in to the live service.
  - Before this branch, that account could read every patient's record (AUTH-2, AUTH-4).
  - It can still change the telephony provider, API key and callback URL for the whole deployment (AUTH-5).
  - The PIN cannot be rotated, because no route exists to change it.
- **Trigger:** open the live site and sign in with the pair from the README.
- **Root cause:** demo seed credentials double as the live sign-in, and there is no account management.
- **Fix (owner's decision):**
  - Remove the pair from the README.
  - Stop seeding on the live service, or change the seeded PINs there.
  - Add a PIN-change route and require a change at first sign-in.

  This needs the owner because it changes the live demo and the people who use it.

---

## High

### AUTH-2 — `GET /api/sync/pull` returned the whole event log to any account — fixed
- **Location:** `backend/app/api/sync.py` (pull).
- **Evidence:** an account at another facility received 22 of 22 events, including a care-circle phone
  number (`verify/v_auth_02_pull.py`).
- **Why High:** one request exposed every patient's health record to any signed-in worker.
- **Root cause:** pull had no reach filter.
- **Fix:** commit `dc3f54d` joins events to patients and keeps only those in the worker's reach. It
  also bounds `limit` to 1–1000.
- **Test:** `test_sync_pull_returns_only_events_in_reach`.

### AUTH-3 — An outsider could record a danger sign on any patient, raising an emergency and an SMS — fixed
- **Location:** `backend/app/api/patients.py` (`record_observation`).
- **Evidence:** the route returned 404, yet the event, the emergency and the SMS had already been
  written (`verify/v_auth_03_observations.py`).
- **Why High:** any account could raise false emergencies on any woman and text her health worker.
- **Root cause:** reach was checked only after the commit.
- **Fix:** `dc3f54d` checks `patient_in_reach` first.
- **Test:** `test_an_outsider_cannot_write_a_danger_sign_on_another_facilitys_patient`.

### AUTH-4 — Patient lists, worklists, the due list and the simulator lists covered every facility — fixed
- **Location:**
  - the patient list in `api/patients.py`;
  - both routes in `api/worklist.py`;
  - `/due` in `api/contacts.py`;
  - `/messages` and `/handsets` in `api/simulator.py`.
- **Evidence:** an outsider saw 5 of 5 patients' names and phone numbers (`verify/v_auth_04_lists.py`).
- **Why High:** names, phone numbers and danger signs of every patient were open to any account.
- **Fix:** `dc3f54d` adds `reach_clause` and `can_reach`, which apply the same rule as `patient_in_reach`.
- **Tests:** `test_lists_show_only_patients_in_reach[*]` and `test_simulator_lists_are_scoped`.
- **Not changed:**
  - `/api/metrics` returns aggregates only.
  - The `/api/drivers` roster shows the `patient_name` of a driver's current run (see AUTH-8).

### AUTH-5 — Any account can change the platform's telephony settings — needs decision
- **Status:** confirmed by `verify/v_auth_05_setup.py`:
  - an outsider's `PUT /api/setup` switched the provider, the key and `public_base_url`;
  - the new callback URL then appeared in the call XML handed to the provider.
- **Location:** `backend/app/api/setup.py:32-37`. Roles are never checked anywhere.
- **Why High:** one request can silence every alert, or point Africa's Talking's keypress callbacks at
  another host.
  - A wrong key silences alerts.
  - So does switching back to `simulator`, where alerts are recorded as sent but nothing leaves.
- **Fix (owner's decision):** restrict Setup, and writes under `/api/language/*`, to a role. No admin
  account exists, so who holds that role, and how the account is created, is for the owner to decide.

### AUTH-7 / TEL-2 — USSD answered anyone who posted a worker's number, listing every facility's RED patients — fixed, but the token is opt-in
- **Evidence:** `verify/v_auth_07_ussd.py` and `verify/v_tela_2.py`. Also, `1*0` and `1*-1` picked rows
  from the end of the list, and the list had no ordering.
- **Why High:** anyone who knew a worker's number could read RED and AMBER patients' names, reasons and
  phone numbers, with no credentials.
- **Fix:** `3e367cf`:
  - when `WEBHOOK_TOKEN` is set, it must be sent as `?token=`;
  - lists show only the worker's caseload, in a fixed order;
  - choices below 1 are refused.
- **Tests:** `test_ussd_lists_only_the_workers_own_caseload` and
  `test_with_a_webhook_token_set_the_webhooks_refuse_requests_without_it`.
- **Remaining:** until `WEBHOOK_TOKEN` is set on Render and in the Africa's Talking dashboard, the
  sender is still not authenticated (see "Needs a decision").

### TEL-1 — The voice webhook accepted forged keypresses and attached them to calls by phone number — fixed, but the token is opt-in
- **Evidence:** `verify/v_tela_1ab.py`, `v_tela_1c.py`, `v_tela_1de.py` and `v_auth_10_writes.py` show
  that forged posts could:
  - turn a patient RED and send an SMS with a forged "yes";
  - clear her danger signs with a forged "no";
  - accept a dispatch as the driver with a forged "1";
  - rebind a live call to an invented session id, so the genuine call heard "could not be matched".
- **Why High:** with no credentials, a forged post could raise or erase emergencies and accept ambulance
  dispatches.
- **Root cause:**
  - the webhook did not authenticate the sender;
  - the phone-number fallback in `_find_session` rebound sessions already bound to a provider id.
- **Fix:** `3e367cf`:
  - the same optional token as above;
  - the phone-number fallback now binds only sessions that have no provider id yet.
- **Test:** `test_an_invented_session_id_cannot_take_over_a_bound_call`.

### TEL-3 — Any inbound post queues a ring-back to any number, with no ordering, retry or de-duplication — partly fixed
- **Evidence:**
  - `verify/v_tela_3.py`:
    - a foreign number was placed in the queue and called;
    - an empty caller id was queued and dialled;
    - a late end-of-call notice re-queued the caller.
  - `verify/v_auth_10_writes.py`: `/flash` does not de-duplicate.
- **Why High:** without authentication, anyone can make the platform place calls to any number.
- **Fixed:** forged inbound posts are refused once `WEBHOOK_TOKEN` is set (`3e367cf`).
- **Open (Medium once the token is set):**
  - accept only plausible Ghanaian numbers;
  - call known patients first;
  - retry rows that ended `failed`;
  - de-duplicate `/flash`.

### TEL-4 / EMG-3 — A hotline call put through to a nurse, or dropped after an answer, ended with nobody told — fixed
- **Evidence:**
  - `verify/v_telb_c1_nurse.py`: pressing 1 and then hanging up sent 0 SMS, and a ring-back that was
    never answered was not retried;
  - `emg.md` EMG-3.
- **Why High:** a woman who reported a danger sign could be lost with no person aware of it.
- **Root cause:** nurse two, the facility and `terminal_fallback` all waited for a second keypress, and
  none arrives after a `<Dial>`.
- **Fix:** `6921677` texts her health worker (or any worker) when a call routed to a nurse hangs up,
  asking them to check she was reached.
- **Test:** `test_a_hotline_call_put_through_to_a_nurse_does_not_end_silently`.
- **Depends on:** what Africa's Talking sends after an unanswered `<Dial>`. That was not assessed.

### TEL-5 / EMG-1 / EMG-2 — Callers heard "your health worker is being told now" when nothing was sent — fixed
- **Evidence:** 0 SMS in three cases (`emg.md` EMG-1/2, `tel.md` TEL-5; the tests below failed before
  the fix):
  - an unknown caller reporting bleeding;
  - a sign that is only AMBER;
  - a repeat sign while her emergency is open.
- **Why High:** the woman is told help is coming when no person has been told.
- **Fix:** `6921677`: when a hotline call reports signs and produces no alert, the signs and the
  caller's number are texted to a worker.
- **Tests:** `test_an_unknown_hotline_caller_reporting_bleeding_reaches_a_person` and
  `test_a_repeat_report_on_an_open_case_is_still_passed_on`.

### TEL-6 / EMG-9 — One scheduler run rang a woman once for each overdue contact, up to 6 calls at once — fixed
- **Evidence:** 16 calls to 5 women, 6 of them to one woman (`verify/v_auth_04_lists.py`, `v_emd_2_misc.py`).
- **Why High:**
  - simultaneous calls to one handset are lost;
  - the end of one call closed another session on the same handset;
  - each call costs money.
- **Fix:** `fb47a1f` places at most one call per woman per run.
- **Test:** `test_one_scheduler_run_rings_each_woman_at_most_once`.
- **Open:** a woman enrolled late is still rung for her backlog of contacts, one per run (DATA-7).

### DATA-1 / EMG-4 — A danger sign synced from an offline device never opened an emergency — fixed
- **Evidence:** the patient became RED, with 0 emergencies and 0 SMS (`verify/v_auth_12_extras.py` C).
- **Why High:** an offline-first app exists to work in areas without signal. There, a CHO's report of
  bleeding produced no escalation.
- **Fix:** `1ba410b`: push applies the online rule after refolding the patient's state.
- **Test:** `test_a_danger_sign_synced_from_offline_opens_an_emergency`.
- **Open (suspected):** online enrolment that includes `danger_signs` has the same gap
  (`api/patients.py`, enrol).

### DATA-2 — Sync push accepted events for any patient, and event types only the server should record — fixed
- **Evidence:** an outsider pushed `referral_outcome: care_received`, which turned an open RED case
  green (`verify/v_auth_12_extras.py` D).
- **Why High:** any account could close another facility's emergency, or forge call records.
- **Fix:**
  - `dc3f54d` checks reach;
  - `a4afffb` refuses server-only types.
- **Tests:** `test_sync_push_refuses_an_event_for_a_patient_out_of_reach` and
  `test_a_device_cannot_push_what_only_the_server_records[*]`.

### DATA-3 — One malformed sync event froze a patient's record — fixed
- **Evidence:** `verify/v_emd_3_poison.py`:
  - validating and cancelling her RED case returned 500;
  - a bleeding report on the IVR raised nothing;
  - a mixed batch lost another woman's event.

  The verifier rated it Critical. I rate it High: it needs a signed-in account or a broken client.
- **Why High:** one bad event permanently disables emergency handling for that woman.
- **Fix:** `d045eb3` checks the payload's shape before a visit is expanded:
  - lists must hold strings;
  - MUAC values must be finite numbers.
- **Test:** `test_a_rejected_visit_writes_nothing_and_cannot_freeze_her_record[*]`.
- **Open (Medium):** with no per-event savepoint, an unexpected exception still rolls back the whole
  batch (DATA-10).

### DATA-4 — Phone de-duplication drops the second woman on a shared handset, and repeat pregnancies — needs decision
- **Status:** confirmed by `verify/v_emd_2_misc.py`:
  - enrolling a new name on an existing number returns the other woman's record;
  - offline, her enrolment is filed in the other woman's log.
- **Location:** `backend/app/api/patients.py:90-94` and `backend/app/api/sync.py:62-66`.
- **Why High:** a woman's record is silently lost while the device is told it was accepted.
- **Fix (owner's decision):** decide what identifies a woman. `ivr.py` expects shared handsets, and this
  may need a schema change. A transition that closes a pregnancy is also missing.

### DATA-5 / EMG-7 — The device clock decided which observation wins — partly fixed
- **Evidence:** a future-dated denial masked later reports, including ones made through the IVR
  (`verify/v_emd_2_misc.py`).
- **Why High:** one device with a wrong clock could hide every later danger sign for a woman.
- **Fixed:** `9f5a42a` stores times more than 10 minutes ahead of the server as the server's time.
- **Test:** `test_a_future_dated_denial_cannot_mask_a_report_made_today`.
- **Open (needs decision):** a clock that runs *behind* still lets an older-dated report lose to a newer
  denial. Ordering by server receipt instead would change the fold's meaning, so it is listed as a
  decision.

### DATA-6 — Online enrolment failed whenever the optional second phone was left blank — fixed
- **Evidence:** `Enrol.jsx:28` sends `""`, and the server returned 422 (`verify/v_emd_2_misc.py`).
- **Why High:** online enrolment, a core workflow, failed for every woman without a second phone.
- **Fix:** `e6b9302`.
- **Test:** `test_online_enrolment_accepts_the_forms_blank_second_phone`.

### EMG-5 — Two confirmations texted the family twice and rang two drivers; two acceptances sent two vehicles — fixed
- **Evidence:** `verify/v_emd_1_race.py` (threads, each with its own database session).
- **Why High:** two vehicles sent to one woman means another woman waits.
- **Fix:** `924d165` claims confirmation and acceptance with conditional UPDATEs; only the request that
  wins sends anything. After the fix, the same script gave:
  - 1 family alert;
  - 1 driver rung;
  - 1 acceptance;
  - 1 facility SMS.
- **Test:** `test_two_confirms_of_one_emergency_alert_the_family_once`.

### EMG-6 — After her village, the driver cascade falls back to the national roster, ranked by vehicle type before distance — needs decision
- **Status:** confirmed by `verify/v_emd_2_misc.py`: drivers in Accra, Kumasi and Ho were queued before
  one in neighbouring Kpale.
- **Location:** `rank_drivers` in `backend/app/services.py`. `Driver` has no region or facility.
- **Why High:** minutes are spent ringing drivers hundreds of kilometres away.
- **Fix (owner's decision):** add a region or facility to drivers (a schema change) and cap how far the
  cascade goes.

### EMG-8 — The stuck-case reminder ran only once a day — fixed
- **Evidence:** traced by `v_emd` (#9): only `run-due`, at 08:00 daily, called it.
- **Why High:** an emergency stuck in dispatch could wait almost a day before anyone was reminded.
- **Fix:** `7fec667` also runs it from the 10-minute `run-callbacks` job.
- **Test:** `test_the_ten_minute_job_reminds_about_stuck_cases`.
- **Open (Low):** cases that reached `arrived` with no outcome are never reminded.

### LANG-1 — Machine-made clips play on calls unreviewed, and a silent test fixture ends every Dagbani call — needs decision
- **Status:** confirmed.
  - The auditor's scripts: `lang_gate1.py` to `lang_gate4.py`.
  - My own check:
    - `backend/audio/dagbani/closing.wav` is 0.5 s of a repeating `00 01` sample pattern, not speech;
    - the 17 Kusaal clips come from commit `eb3fa20` ("Kusaal now has a voice, generated locally").
  - Files found on disk are adopted with the source `shipped`. The review gate (`pipeline.py:80`) never
    holds `shipped` clips back.
- **Why High:** it defeats commit `710dc81`, whose purpose is that unreviewed machine audio is not
  played to pregnant women.
- **Why not fixed here:**
  - `backend/tests/test_nationwide.py` deliberately asserts that `shipped` counts as a human recording;
  - removing the fixture means deleting a file.

  The owner should decide how to classify the shipped clips, whether to delete or replace `closing.wav`,
  and whether to make the gate fail closed.

### LANG-2 — A burst of language requests empties the connection pool, and the voice webhook fails — partly fixed
- **Status:** confirmed. I reran the auditor's scripts myself and measured where connections are held (`<scratch>/agents/mine/held.py`, `held30.py`):
  - 15 slow `/preview` calls: voice webhook 500 after 30.05 s (pool 5 + 10 exhausted);
  - 30 slow `/status` loads: voice webhook 500 after 30.10 s.
- **Root cause, corrected from the auditor's account:**
  - `/preview` holds its connection through the third-party call;
  - `/status` does not hold one during the call, but runs `sync_catalogue` for every language on every load: a disk rescan and writes, serialised by SQLite's single writer. Under a burst, 15 loads hold connections in that step.
- **Why High:** with ~15 concurrent requests, any signed-in account (and, through AUTH-1, anyone) can make every call webhook fail, including emergency calls, for as long as the burst lasts.
- **Fixed:** `a28c0ad` ends the transaction before `/preview` calls out. The same script after the fix: voice webhook 200 in 0.02 s. Test: `test_a_preview_does_not_hold_the_database_while_it_waits`.
- **Open:**
  - `/status` should not re-sync the catalogue on every load (throttle it, or sync on start and on edits);
  - `/translate` and `/speak` batches hold a session across many outbound calls (auditor's `lang_race.py`; not re-checked).

  These change when new audio files are picked up, so they are left as recommendations.

### WEB-3 — Scheduled workflows printed patient names and callers' numbers into Actions logs — fixed
- **Evidence:** the response bodies contain names and phone numbers (`web_cron.py`). Confirmed by
  reading both workflows.
- **Why High:** if the repository is public, those logs are public.
- **Fix:** `9bd6dd6` logs counts only.
- **Open:** repository visibility was not checked, and existing logs may already hold this data (see
  "Needs a decision").

### DEP-1 — Starlette 0.41.3's Range-header denial of service could be reached without credentials through `/audio` — fixed
- **Advisory:** CVE-2025-62727 (GHSA-7f5h-v6xp-fcq8).
- **Evidence:** one request with a 15,000-digit `Range` header cost 1.51 s on 0.41.3 and 0.005 s on 0.49.3
  (`dep_range.py`). The parse runs on the event loop, so it stalls every request, including live call
  webhooks.
- **Why High:** a single anonymous client can hold up emergency call handling.
- **Fix:** `82ef16a` moves to fastapi 0.120.4, starlette 0.49.3 and python-multipart 0.0.34.
  - A clean install leaves the suite unchanged.
  - A smoke test through the real `get_db` gives identical status codes on the old and new pins.

---

## Medium

| ID | Status | Summary and location | Fix or next step |
|---|---|---|---|
| AUTH-8 | confirmed (`v_auth_08_drivers.py`) | Any account can add, rename, move or retire any driver (`api/drivers.py`, add and edit). A retired driver disappears from every facility's cascade. | Needs a role or an owning facility on drivers. Decision, together with AUTH-5 and EMG-6. |
| AUTH-9 | fixed `dc3f54d` | `POST /api/drivers/dispatches/{id}/location` was unscoped, although its twin route was scoped. | Test `test_the_drivers_location_route_is_scoped_like_its_twin`. |
| AUTH-10 | partly fixed | Unscoped writes. Fixed: sync push and nutrition assess (`dc3f54d`), and simulator press on real calls (`e2a068d`). Open: `/telephony/flash` calls any number. | Restrict `/flash` to the simulator provider or to plausible numbers. |
| AUTH-11 | confirmed (`v_auth_11_login.py`) | Sign-in allows 10 PIN guesses per 15 minutes per number. The counter lives in memory, so a restart or a correct sign-in resets it. A second spelling of the number doubles the allowance to 20. That is about 9.6% of the PIN space per account per day. | Persist the counter, key it on the normalised number, and add a longer lockout. Open; a design decision. |
| TEL-7 | fixed `ec102fd` | Attempts were counted two or three times per call, so one "call me later" could retire a contact. | Now counted once, at placement, and only if the call was placed. Test `test_one_call_counts_as_one_attempt`. |
| TEL-8 / EMG-10 | fixed `703a759` | The session row was not committed before the phone rang, so a quick answer heard "could not be matched". | Test `test_the_call_session_is_visible_before_the_phone_rings`. |
| TEL-9 | suspected | Consent followed by silence until the end is recorded as a completed contact (`telephony/ivr.py:582`). | End the contact as incomplete when no danger question was answered. |
| TEL-10 | suspected (part fixed) | The driver leg has no limit on silence. The "thank you, go now" reply ignores the dispatch result. `924d165` now cancels an acceptance that arrives after the case closed, but the spoken reply is unchanged. | Cap the turns; choose the reply from `dispatch.status`. |
| TEL-11 | fixed `dc3f54d`, `e2a068d` | The simulator lists were unscoped, and `press` could drive sessions of the real provider. | Tests in `test_audit.py`. |
| DATA-7 | suspected (part fixed by `fb47a1f`) | Late enrolment schedules all eight contacts counted from conception, so her backlog is rung one per run. | Create only the contacts due from enrolment onward. |
| DATA-8 | suspected | Two simultaneous retries of one enrolment create two patients (`data_concurrency.py`). | Insert the enrolment event first and roll back on collision. |
| DATA-9 / EMG-13 | confirmed (`v_emd` #7) | A cancelled false alarm reopens as a new emergency, with an SMS, at her next routine visit. | Record what a closure settled. Needs a design choice; open. |
| DATA-10 | suspected | The offline outbox resends a failing batch forever, and one unreadable row hides the whole queue (`frontend/src/db.js`). | Per-event savepoints on the server; decrypt rows one at a time on the device. |
| EMG-11 | suspected (part fixed) | `/next-driver` after an acceptance rings another driver. A late acceptance used to rewind `arrived`; `924d165` now refuses it. | Guard `offer_next_driver`. |
| EMG-12 | suspected | "Facility notified", "no driver" and family alerts are stamped as delivered even when the message was refused or never sent. | Stamp only when a message was sent. |
| EMG-14 | suspected | The household form bypasses the driver roster's validation. | Share one validator. |
| LANG-3 | suspected | Review status is not tied to the text that was reviewed or is spoken, and translating again overwrites corrections. | Store the reviewed text and gate on equality. |
| LANG-4 | suspected | `/api/language/preview` sends any typed text, including names and numbers, to a public Space and then to GhanaNLP. | Accept only catalogue keys. |
| LANG-5 | suspected | The upload size cap applies only after the whole body is spooled, and the database row and the file on disk can disagree. | Reject on `Content-Length`; play the file at `audio_path`. |
| WEB-1 | suspected | On a shared handset, the next worker sees the previous worker's cached patients, and the previous worker's queued work is sent under the next worker's name. | Clear the cache on sign-out and on change of user; stamp outbox rows with their author. |
| WEB-2 | suspected | The dashboard and facility screens hide or misstate dispatch states. | See `<scratch>/agents/reports/langweb.md`. |
| WEB-4 | confirmed (traced, `render.yaml`) | Render runs SQLite on a disk that is wiped at each deploy, and re-seeds it. | Needs decision (infrastructure). |
| DEP-2 | fixed `82ef16a` | Starlette CVE-2025-54121: a large multipart part blocks the event loop while it rolls over to disk. | — |
| DEP-3 | fixed `82ef16a` | python-multipart CVE-2026-40347, CVE-2026-42561 and CVE-2026-53539: parser denial of service, reachable through the webhooks. | — |
| DEP-6 | partly fixed `52e2a16` | npm: 14 vulnerable packages (2 critical) down to 7 (0 critical). Left: react-router (high, ships to users) and serialize-javascript through vite-plugin-pwa (build only). | react-router 7 and a vite-plugin-pwa change are breaking; decision. |
| BASE-1 | fixed `72cde93` | UTF-8 files were read with the Windows default encoding, which caused 5 of the 6 baseline failures. | — |

## Low

| ID | Status | Summary | Fix or next step |
|---|---|---|---|
| BASE-2 | fixed `72cde93` | A test read `Voice.jsx` with the default encoding. | — |
| BASE-3 | fixed `3900721` | MMS reported "torch not installed" before refusing an over-long line, so a test failed on every clean install. | — |
| BASE-4 | fixed `ea3030e` | `scripts/dev.sh` and `scripts/test.sh` assumed `.venv/bin` and `python3` (a Store placeholder on this machine), so both failed on Windows. | Verified: `test.sh` on a scratch copy created a fresh venv; 363 backend and 12 frontend tests passed. |
| BASE-5 | open | No CI runs the tests; there is no linter or type checker. | Recommendation. |
| BASE-6 | fixed `f4789b3` | `tests/test_regressions.py:2485` asserted `... or True`, which can never fail. | The test now drives `_snapshot`. It fails if the guard is reverted to comparing sizes. |
| BASE-7 | fixed `cc1f285` | The test counts in the README were out of date. | Updated again at the end. |
| DEP-4 | needs decision | Five Starlette advisories are fixed only in 1.x, including CVE-2026-48818 (a UNC path leaks NTLM credentials on Windows). | Major upgrade, needing FastAPI 0.133 or later. |
| DEP-5 | needs decision | pytest 8.3.4 has CVE-2025-71176 (local temporary directory). pytest is also installed in production through `requirements.txt`. | pytest 9 (major); move test dependencies out of the runtime requirements. |
| DEP-7 | confirmed | `psycopg2-binary==2.9.10` has no wheel for Python 3.15. | Pin the Python version (Render does) or upgrade when needed. |
| LANG-6 | suspected | `/audio` serves `.retired` recordings and `.md` files. | Move retired files out of the served folder. |
| LANG-7 | suspected | Nutrition assess lets a caller override recorded taboos, and a child's recall can replace her MDD-W. | Merge taboos; refuse `mdd_child` on a pregnancy record. |
| WEB-5 | suspected | A wrong PIN shows "Session expired"; a 401 mid-session does not redirect; audio links ignore `VITE_API_BASE`. | See `<scratch>/agents/reports/langweb.md`. |
| SCHED-AUTH | fixed `5d7cafe` | `run-due` and `run-callbacks` accepted a validly signed token for an account that no longer exists (a token for "no-such-user" placed 5 calls). The cron token was compared with `==`. | Account looked up; `hmac.compare_digest`. Tests in `test_audit.py`. |
| misc | confirmed (traced) | `GET /api/facility/list` and `/docs` need no sign-in. Tokens cannot be revoked. The Africa's Talking key is stored unencrypted. | Recommendations. |
| misc (telephony) | suspected | An unused `keep_open` parameter. "Call me later" with nothing collected can re-open a RED from history. A form field sent as a file part gives 500. An empty `sessionId` binds as `""`. `voice` is `async` but sends SMS with a blocking client. | Recommendations. |

## Re-audit findings (Phase 6)

Fresh agents that had not seen my reasoning reviewed the branch's diff against `main`:
- round 1 reviewed the first 20 commits;
- round 2 reviewed the 15 commits that answered round 1;
- round 3 reviewed the 4 commits that answered round 2. It found one High (R3-1), now fixed; the
  three rounds the rules allow were then used up.

Several findings were regressions introduced by this branch; they are marked as such.

| ID | Severity | Status | Summary | Fix |
|---|---|---|---|---|
| RA-1 | High (regression) | fixed `9f7880b` | The scheduler stalled for good. Refused placements were not counted (`ec102fd`), and the batch limit counted contacts, not women (`fb47a1f`), so four refused numbers or one late enrollee's backlog meant nobody else was rung. Reproduced: `reaudit/r_3_contacts.py` showed 7 runs with the on-time woman never rung. | Every placement counts again, as on `main`; the limit counts women. The same script now reaches her on run 1. Tests: `test_a_number_the_provider_refuses_is_retired_and_the_queue_moves_on`, `test_the_batch_limit_counts_women_not_contacts`. |
| RA-2 | Medium (regression) | fixed `6463eba`, then corrected by `9e70c98` (see R2-1) | Sync re-raised RED, with an SMS, for any push touching a red patient with no open case (a note, a retried batch). | — |
| RA-3 | Medium (gap in `6921677`) | fixed `905e7de` | A check-in call routed to a nurse (press 9) still ended with nobody told. | Test `test_a_check_in_call_put_through_to_a_nurse_does_not_end_silently`. |
| RA-4 | Low | fixed `8febd48` | For an unassigned woman, the hotline sent two alerts to the same worker, because fallback alerts carried no `patient_id`. | Test `test_an_unassigned_womans_hotline_report_sends_one_alert`. |
| RA-5 | Low/Medium (partly a regression) | fixed `cbeac98` | After `703a759`, recording the provider's call id replaced the transcript an early callback had written, and left a write open through the rest of the run. | Appended and committed at once. Test `test_recording_the_providers_id_keeps_what_an_early_callback_wrote`. |
| RA-6 | Low | fixed `4b4a9d5` | `/api/drivers` showed the name, village and location of the woman on a driver's run to any account. `/api/facility/inbound` listed every open case to an account with no facility. | Tests in `test_audit.py`; the Transport screen lists only runs in reach. |
| RA-7 | Low (one part a regression) | fixed `1bce264`, `f8c24b1` | A malformed `diet_recall` failed the whole batch with a 500. `a4afffb` wrongly made `delivered` server-only, although nothing else writes it. | Payload check; `delivered` allowed again. |
| RA-8 | Low | partly fixed `5c165dd` | The stale-case counts were missing from the workflow logs (fixed). A refused stale reminder is retried every 10 minutes (open: spacing the retries needs a column, a schema change). | — |
| RA-9 | Low (regression, development only) | fixed `e12388e`, `03dc378` | With `JWT_SECRET` unset, `dev.sh --reload` signed everyone out on each save. | — |
| R2-1 | High (regression from `6463eba`) | fixed `9e70c98` | A bleed re-reported offline after a cancelled or refused case opened no emergency. Reproduced by `reaudit2/r2_sync.py` cases B and C. | Sync raises for a new RED reason, or for a RED sign or child MUAC reported in a new event. The same script now gives 1 open case for B, C and D. Test: `test_a_sign_reported_again_offline_after_a_cancel_opens_a_case_but_an_amber_finding_does_not`. |
| R2-2 | Medium (regression) | fixed `9e70c98` | An AMBER-only offline visit (thin arm, missed iron) reopened a cancelled case with its old RED reasons. | Same test; case A now gives 0 open cases. |
| R2-3 | Medium (as on `main`) | open; needs a decision | A provider outage (no credit, bad key) counts as three attempts over three daily runs, so contacts are retired as "needs a physical visit" with no call made. `ec102fd` tried to stop this but caused RA-1. | Telling a rejected number from an account failure depends on Africa's Talking's per-entry status values, which could not be read (docs HTTP 403). Options: a separate refusal counter (schema change), or vendor-specific statuses. |
| R2-4 | Low (as on `main`) | open; needs a decision | A synced `delivered` event is recorded but changes nothing: she stays `active` and keeps being rung. No screen sends it. | Product decision: set `Patient.status`, stop antenatal contacts, add a UI action. |
| R2-5 | Low (regression from `905e7de`) | fixed `af121bd` | Pressing 9 on the Setup test call texted a worker. | Test `test_pressing_9_on_the_setup_test_call_alerts_nobody`. |
| R2-6 | Low (development only) | fixed `03dc378` | `dev.sh` treated the old example secret and empty quotes as a usable key. | Verified on a scratch copy across six cases. |
| R2-7 | Low | fixed at the end | README test count stale again. | — |
| R2-8 | Low | suspected | A microsecond window remains in which a callback committed between the reload and the update of the transcript is overwritten. | A row lock or a separate column. |
| R3-1 | High (regression from `9e70c98`) | fixed `1f8dc41` | A remote woman's AMBER sign, RED because of distance, re-reported offline after a cancelled case opened nothing. Online and by phone it does. | A clinical finding reported in a new event after her last closure reopens when it is RED, or when distance makes it RED. Test `test_a_remote_womans_swelling_reported_again_offline_opens_a_case`. |
| R3-2 | Medium (regression) | fixed `1f8dc41` | A healthy child arm measured before a severe one, or any event carrying a child value, reopened a cancelled case. | MUAC is judged against the engine's thresholds, and only from visit and MUAC events. Test `test_a_normal_child_arm_or_an_old_report_does_not_reopen_a_cancelled_case`. |
| R3-3 | Medium (regression) | fixed `1f8dc41` | An old report, or a late copy of an online visit whose reply was lost, reopened a case a worker had cancelled. | Only reports dated after her last case closed count. A late report of a *different* sign still raises, as a new reason. Test `test_a_late_copy_of_a_report_already_dealt_with_does_not_reopen_its_case`. Round 3's probe: P2, P2b, P3, P4 no longer reopen. |
| R3-4 | Medium | open | More than 40 previews waiting on a slow provider fill the 40-thread pool. The voice webhook then waits for a thread (5.3 s with 45 in flight). `a28c0ad` fixed the connection pool, not the thread pool. | Bound concurrent previews (a semaphore answering "busy"), and give previews a much shorter timeout than 180 s. Recommendation. |
| R3-5 | Low (development only) | fixed `5a28e2d` | `dev.sh` read the last `JWT_SECRET` line, and missed one after a BOM; the app reads the first. | Probed six layouts of `.env`. |
| R3-6 | Low (gap in `af121bd`) | fixed `9b680b5` | With nobody on call, pressing 9 on the Setup test call still texted a worker. | Test `test_the_setup_test_call_with_no_nurse_on_call_alerts_nobody`. |
| R3-7 | Medium (as on `main`) | open | A new RED sign recorded on a visit (online or synced) while her case is already open is not added to the case, and sends no "WORSE" alert. The phone path does both. | Call `raise_emergency` when she is `red_open` and new RED codes appear; it already merges them and sends "WORSE". |
| R3-8 | Low | open | Up to three full folds per patient per push. | Derive the RED codes from the state `refresh_state` has just computed. |

**Verified.** These fixes were re-checked by a re-audit round, which found them sound. They count as *verified* in the sense defined at the top.
- **Round 1:**
  - TEL-1/TEL-2/AUTH-7: every URL handed to the provider carries the token, and it is compared in constant time;
  - EMG-5: the conditional UPDATEs are correct on SQLite, and by reasoning on Postgres under READ COMMITTED;
  - AUTH-2/3/4/9/10/TEL-11: `reach_clause` matches `can_reach`, and a worker's own and unassigned patients stay visible;
  - DATA-3/DATA-6: the frontend's own payloads pass the new checks;
  - DATA-5: timezone handling;
  - TEL-7: one count per placed call;
  - DEP-1/2/3: the pins are consistent;
  - BASE-1: UTF-8 reads.
- **Round 2:**
  - SCHED-AUTH;
  - RA-1 (the limit counts women; no woman is rung twice in a run);
  - RA-4, RA-6, RA-7 (payload part), RA-8 (log part);
  - BASE-4, BASE-6.
- **Round 3:**
  - LANG-2 `/preview`: no side effects from the added commit;
  - R2-5: the hang-up condition is correct for every purpose;
  - R2-6: dev.sh under `set -euo pipefail`;
  - sync: affirm-then-deny within a batch, interleaved patients, direct `muac_measured` and
    `danger_signs_reported` events, and retried batches.
- **Not re-checked by a fresh agent:** the three fixes made after round 3 (`1f8dc41`, `9b680b5`,
  `5a28e2d`), because the three rounds the rules allow were used up. Each has tests written to fail
  first, the full suite passes, and round 3's own probe script was rerun against `1f8dc41`.

## Checked and found sound
- Every `/api/emergencies` route, `/api/circle`, `/api/contacts/schedule`, and `patient_in_reach` itself.
- Token signature and expiry handling: no algorithm confusion; expired, unsigned and wrong-secret
  tokens are refused.
- PIN hashing:
  - PBKDF2-HMAC-SHA256 with 120,000 iterations and a per-user salt;
  - a constant-time comparison;
  - an unknown number costs the same as a known one.
- The cron token does not fail open when it is unset.
- IVR XML:
  - 8,580 fuzzed posts gave well-formed XML;
  - no caller text reaches a response;
  - every call ends (the longest took 41 turns);
  - duplicate final webhooks do not walk the state machine again.
- Path traversal on `/audio` and in audio writes; audio type checks; no directory listing.
- Frontend:
  - no `innerHTML`, `dangerouslySetInnerHTML` or `eval`;
  - the service worker caches no API responses;
  - outbox payloads are encrypted.
- The human gate: nothing texts the family or rings a driver before a person confirms.
- Event replay is idempotent; equal timestamps are ordered consistently; `Z` timestamps are handled.
- The startup migration runs on SQLite.
