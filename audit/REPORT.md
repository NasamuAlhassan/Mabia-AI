# Audit report: Mabia AI

Date: 2026-12-17. Branch: `audit/2026-12-17`, off `main` at `710dc81`. Nothing has been pushed, merged or deployed.
Details are in `audit/FINDINGS.md` (the register), `audit/LOG.md` (commands and results) and `audit/BRIEF.md`.

## What the project is

Mabia AI is a maternal-health platform for northern Ghana.
- Community health officers enrol pregnant women, record visits (offline-first, and synced later) and
  see a risk worklist.
- Scheduled voice calls in Dagbani, Kusaal and other languages ask each woman about danger signs.
  So do a "flash me" hotline and a USSD menu for workers.
- A RED answer opens an emergency, which a health worker confirms. Then the family is texted and local
  drivers are rung in turn to take her to a facility.

The stack:
- **Backend:** FastAPI and SQLAlchemy (SQLite locally and on Render).
- **Frontend:** a React and Vite PWA.
- **Telephony:** Africa's Talking voice, SMS and USSD webhooks, or a built-in simulator.

## Baseline compared with final

| Check | Baseline (before any change) | Final (this branch) |
|---|---|---|
| Backend tests (Windows, default encoding) | 6 failed, 322 passed | **385 passed, 0 failed** (57 tests added) |
| Backend tests in UTF-8 mode | 1 failed, 327 passed | not needed any more |
| Frontend tests (`npm test`) | 12/12 | 12/12 |
| Frontend build (`npm run build`) | OK | OK |
| `scripts/test.sh` on Windows | failed (`python3` placeholder, `.venv/bin`) | 363 backend + 12 frontend tests passed on a fresh venv (run before the last 22 tests were added; `test.sh` has not changed since) |
| Python dependency audit (`pip-audit`) | 14 advisories (starlette 7, python-multipart 6, pytest 1) | 6: starlette 5 and pytest 1, all fixed only in major versions |
| npm audit, all / production only | 14 (2 critical, 5 high) / 2 | 7 (0 critical, 2 high) / 2 (react-router: 1 high, 1 moderate; major upgrade) |
| Linter and type checker | none configured | none configured (recommendation) |

## Findings by severity and status

Counts cover the main register. The re-audit table in FINDINGS.md lists regressions found in my own
fixes separately.

| Severity | Fixed or verified | Partly fixed | Needs a decision | Open / suspected |
|---|---|---|---|---|
| Critical | — | — | AUTH-1 | — |
| High | AUTH-2, AUTH-3, AUTH-4, AUTH-6, TEL-4, TEL-5, TEL-6, DATA-1, DATA-2, DATA-3, DATA-6, EMG-5, EMG-8, WEB-3, DEP-1 | AUTH-7/TEL-2 and TEL-1 (the token is opt-in), TEL-3, DATA-5, LANG-2 | AUTH-5, DATA-4, EMG-6, LANG-1 | — |
| Medium | AUTH-9, TEL-7, TEL-8, TEL-11, DEP-2, DEP-3, BASE-1 | AUTH-10, DEP-6, DATA-7, EMG-11, TEL-10 | AUTH-8, AUTH-11, DATA-9, WEB-4, R2-3 | TEL-9, DATA-8, DATA-10, EMG-12, EMG-14, LANG-3, LANG-4, LANG-5, WEB-1, WEB-2; R3-4, R3-7 (confirmed, open) |
| Low | BASE-2, BASE-3, BASE-4, BASE-6, BASE-7, SCHED-AUTH | — | DEP-4, DEP-5, R2-4 | BASE-5, DEP-7, LANG-6, LANG-7, WEB-5, misc; R3-8 |

The re-audit found problems in my own changes: RA-1 to RA-9, R2-1 to R2-8 and R3-1 to R3-8. All are
fixed except these:
- R2-3, R2-4 and R3-7 behave as on `main`, and need decisions or follow-up;
- R3-4 and R3-8 are recorded;
- R2-8 is suspected only.

The serious ones were three Highs:
- **RA-1:** the scheduler could stall for good;
- **R2-1:** an offline bleed re-reported after a cancelled case raised nothing;
- **R3-1:** the same, for a remote woman's AMBER sign.

Each was caused by an earlier fix on this branch, caught by the next re-audit, fixed, and tested.
Two of them came from one rule: when a synced push should reopen a case. That rule needed three tries to
get right, and the third version was not reviewed by a fresh agent (see "Re-audit rounds").

### Reasoning for the Critical and High items

- **AUTH-1 (Critical; needs a decision).** The README gives a working sign-in. `render.yaml` seeds those
  accounts on start, and no route changes a PIN. Before this branch that account could read every
  patient's record. It can still rewrite the deployment's telephony settings (AUTH-5).
- **Access control (AUTH-2, 3, 4, High; fixed).** Any account could read every patient's record and
  write danger signs on any patient, which raised emergencies and SMS.
- **Webhooks (TEL-1, TEL-2/AUTH-7, TEL-3, High; fixed when a token is set).** With no credentials, a
  forged post could:
  - raise or erase a danger sign;
  - accept an ambulance dispatch;
  - hijack a live call;
  - list RED patients over USSD;
  - make the platform call any number.
- **Silent failures in the emergency path (TEL-4, TEL-5, EMG-8, DATA-1, High; fixed).** In each of these
  cases a woman who reported a danger sign, or was told help was coming, could reach no person:
  - an unknown caller;
  - a sign on an already-open case;
  - an AMBER-only sign;
  - a call routed to a nurse who did not answer;
  - a danger sign synced from offline;
  - a stuck case reminded only once a day.
- **Integrity (DATA-2, DATA-3, DATA-5, EMG-5, High; fixed or partly).**
  - A pushed event could close another facility's emergency.
  - One malformed event froze a woman's record.
  - A wrong device clock could hide later danger signs.
  - Two confirmations sent two vehicles.
- **Reliability (TEL-6, DEP-1, LANG-2, DATA-6, High).**
  - Six simultaneous calls to one woman.
  - An anonymous Range header stalled the event loop.
  - About 15 language requests made every call webhook fail.
  - Online enrolment failed whenever the optional second phone was blank.
- **DATA-4, EMG-6, LANG-1, AUTH-5 (High; need decisions).**
  - DATA-4: a second woman on a shared handset is merged into the first.
  - EMG-6: the driver cascade falls back to the national roster.
  - LANG-1: unreviewed machine audio, and a silent test fixture, are played on live calls.
  - AUTH-5: any account can change the telephony settings.
- **WEB-3 (High if the repository is public; fixed).** Workflow logs printed patients' names and phone
  numbers.

## Commits on `audit/2026-12-17` (42, plus the audit records)

```
dc3f54d Scope patient lists, sync and patient writes to the worker's reach
a4afffb Refuse server-recorded event types from sync push
d045eb3 Check sync payloads before a visit is expanded into events
1ba410b Raise an emergency when a synced visit turns a patient red
9f5a42a Do not accept event times later than the server's clock
3e367cf Authenticate telephony webhooks with an optional shared token
da49210 Never sign tokens with the JWT secret printed in the repository
e2a068d Let the simulator press keys only in simulator calls in reach
e6b9302 Accept a blank second phone number at online enrolment
924d165 Claim emergency confirmation and driver acceptance in the database
9bd6dd6 Log only counts from the scheduled workflows
82ef16a Upgrade FastAPI, Starlette and python-multipart within their major versions
52e2a16 Apply npm audit fixes that stay inside the declared version ranges
72cde93 Read UTF-8 files as UTF-8 regardless of the platform default
3900721 Check MMS input length before checking that torch is installed
6921677 Tell a person whenever a hotline call ends without an alert
fb47a1f Ring each woman at most once per scheduler run
7fec667 Check for stuck emergencies on the ten-minute call-back run
ec102fd Count one attempt per call placed
703a759 Commit each call session before asking the provider to ring
f4789b3 Make the recordings-guard test exercise the guard itself
ea3030e Find the virtualenv and a working Python on Windows in the helper scripts
cc1f285 Bring the README's test counts up to date
5d7cafe Check that the account exists before the scheduler routes accept its token
9f7880b Keep the call scheduler moving past refused numbers and long backlogs
8febd48 Tag fallback alerts with the patient they are about
905e7de Tell a person when a check-in call put through to a nurse ends
6463eba Open an emergency from sync only for a danger reason she did not already have
cbeac98 Keep an early callback's transcript when recording the provider's call id
4b4a9d5 Keep the driver roster and inbound board inside the worker's reach
1bce264 Refuse a diet recall whose fields the fold cannot read
f8c24b1 Let a device record a delivery again
5c165dd Show the stale-case counts in the scheduled workflows' logs
e12388e Keep one token signing key for a dev.sh session
a28c0ad Release the database connection before a translation preview waits on a provider
9e70c98 Reopen a case from sync for a newly reported RED sign, not for AMBER findings
af121bd Do not send the nurse hang-up alert for the Setup test call
03dc378 Treat the old example secret and empty quotes as unset in dev.sh
1f8dc41 Reopen from sync for any finding that makes her RED now, reported since her last case closed
9b680b5 Do not send the no-nurse alert for the Setup test call either
5a28e2d Read the same JWT_SECRET line in dev.sh as the app does
51fc087 Update the README's test counts
```
One further commit adds these audit records.

Two existing tests had their setup changed, but not their assertions. Both are justified in LOG.md:
- `test_an_environment_key_makes_the_provider_ready` now also sets the new `WEBHOOK_TOKEN`;
- `test_one_dropped_call_does_not_retire_an_antenatal_contact` now starts the third call with
  `attempts = 3`.

One of my own new tests (R2-1) had its timestamps moved after the cancel it follows; its assertions are
unchanged.

One test was strengthened: BASE-6. No test was skipped, deleted or weakened, and no security control was
switched off.

## Needs a decision

1. **AUTH-1:** published demo credentials on the live service.
   - Remove the README pair.
   - Stop `SEED_ON_START` on Render, or change the seeded PINs there.
   - Add PIN change and account management.
2. **Webhook token (finishes TEL-1, TEL-2, TEL-3):**
   - set `WEBHOOK_TOKEN` on Render;
   - add `?token=<value>` to the voice and USSD callback URLs in the Africa's Talking dashboard.

   Until then the webhooks stay unauthenticated. The Setup readiness check now reports this.
3. **AUTH-5 and AUTH-8:** who may change Setup, language content and the driver roster. There is no admin
   role or account today.
4. **LANG-1:**
   - delete or replace `backend/audio/dagbani/closing.wav` (0.5 s of a test pattern, played at the end of
     every Dagbani call);
   - decide whether the 17 machine-generated Kusaal clips committed as `shipped` may play before review;
   - make the review gate fail closed.

   Each of these deletes files, or changes what callers hear.
5. **DATA-4:** what identifies a woman, given shared handsets and repeat pregnancies. This may need a
   schema change.
6. **EMG-6:** give drivers a region or facility, and cap the cascade (schema change).
7. **DATA-5 (back-dated clocks), DATA-9/EMG-13:** what a cancelled or closed case settles.
8. **R2-3:** how to tell a provider outage from a bad number. This needs Africa's Talking's per-entry
   status values, or a refusal counter (schema change). **R2-4:** what recording a delivery should do.
9. **Major upgrades:**
   - Starlette 1.x with FastAPI ≥ 0.133, which removes 5 advisories, including an NTLM leak on Windows;
   - pytest 9, ideally also moving test-only packages out of the runtime `requirements.txt`;
   - react-router 7 and a vite-plugin-pwa change, which remove the remaining high npm advisories.
10. **WEB-4:** Render runs SQLite on a disk that is wiped and re-seeded at each deploy. Patient data does
    not survive a deploy. Postgres, or a persistent disk, is an infrastructure decision.
11. **WEB-3 follow-up:** check whether the repository is public. If it is, delete old workflow run logs,
    which may hold names and phone numbers.
12. **AUTH-11:** the PIN lockout design: a persistent counter, a normalised key, and a longer lockout.
13. **Backlog policy (DATA-7):** which overdue contacts a late enrollee should get.
14. **LANG-2 remainder and R3-4:**
    - stop `/language/status` re-syncing the catalogue on every load;
    - keep `/translate` and `/speak` from holding a session across outbound calls;
    - bound concurrent previews and shorten their timeout.
15. **R3-7:** a new RED sign recorded on a visit while her case is already open should be added to the
    case and send "WORSE", as the phone path does. This is a behaviour change in the emergency flow, so
    it should be reviewed by someone who owns that flow.

## Not assessed

- The live Render and Vercel deployments: their environment variables, whether the live database still
  holds the seeded accounts, disk persistence, and logs.
- The Africa's Talking account and dashboard:
  - the real callback behaviour, including what is sent after an unanswered `<Dial>`, which TEL-4 relies on;
  - per-entry error statuses (R2-3);
  - whether it can sign callbacks. Its documentation returned HTTP 403 to every fetch.
- GitHub: repository visibility, Actions secrets, and existing workflow logs.
- Postgres behaviour of the migration and of the race fixes (reasoned about; no server was available).
  SQLite behaviour was tested.
- Real traffic and load, and real handsets and networks.
- Clinical correctness of the danger-sign and nutrition rules, and the quality of translations and audio.
- Legal and data-protection compliance (Ghana's Data Protection Act, consent wording).

## Suspected but unconfirmed

These were reported by one auditor, sometimes with a script, and not re-checked by anyone else:
- **TEL-9:** silence after consent counted as a completed contact.
- **TEL-10:** the driver leg has no limit on turns and thanks the driver whatever the dispatch result.
- **DATA-7:** a late enrollee's contacts are counted from conception.
- **DATA-8:** a double enrolment from simultaneous retries.
- **DATA-10:** the outbox retries for ever, and one unreadable row hides the queue.
- **EMG-11:** `/next-driver` after an acceptance.
- **EMG-12:** alerts stamped as delivered when they were not.
- **EMG-14:** the household driver form skips validation.
- **LANG-3:** review status is not tied to the text.
- **LANG-4:** preview sends free text to third parties.
- **LANG-5:** the upload cap applies after spooling.
- **LANG-6:** `/audio` serves retired files.
- **LANG-7:** nutrition overrides.
- **WEB-1:** a shared-handset cache and outbox.
- **WEB-2:** dashboard state labels.
- **WEB-5:** small frontend error-handling issues.
- **R2-8:** the transcript-overwrite window.
- **The `enrol` route:** the same gap as DATA-1 when signs are sent at enrolment.

## Production readiness

Not ready to carry real patients yet, and the reasons are mostly not code.

The code on this branch is substantially safer than `main`:
- workers see and change only their own patients;
- the emergency path no longer ends silently in the cases found;
- a forged webhook can be refused;
- the double dispatch race is closed;
- the known dependency holes that are reachable without credentials are patched.

Each fix has a test that failed first, and the suite passes on Windows without workarounds.

Four things stand in the way, and none can be closed from the code alone:
1. **The live service's sign-in is published** (AUTH-1), and any account can rewrite the telephony
   settings (AUTH-5).
2. **The webhooks stay unauthenticated** until `WEBHOOK_TOKEN` is set on Render and in the Africa's
   Talking dashboard.
3. **Patient data does not survive a deploy** (WEB-4), and online enrolment merges women who share a
   handset (DATA-4).
4. **Callers can hear audio no person has reviewed**, including a test fixture (LANG-1).

Once those four are settled, a controlled pilot is reasonable, given:
- the remaining suspected items checked;
- a CI job running the 385 tests;
- the Starlette 1.x upgrade scheduled;
- a human review of the sync reopen rule in `backend/app/api/sync.py`. It took three tries, and the last
  one had no fresh reviewer.

The remaining suspected items should be checked before the pilot grows beyond a few facilities.

## Re-audit rounds

The rules allowed at most three rounds, stopping early if a round found no new confirmed Critical or High.
- **Round 1:** 20 commits. 1 High (RA-1, a regression), 2 Medium, 6 Low. All fixed except the RA-8 retry
  spacing.
- **Round 2:** 15 commits. 1 High (R2-1, a regression), 2 Medium (R2-2 fixed; R2-3 as on `main`), 5 Low.
- **Round 3:** 4 commits. 1 High (R3-1, a regression), 4 Medium (R3-2 and R3-3 fixed; R3-4 open; R3-7 as
  on `main`), 3 Low (R3-5 and R3-6 fixed; R3-8 open).

Because round 3 still found a High, the stopping condition (a round with no new confirmed Critical or
High) was never met. The rules cap the process at three rounds, so it stopped there. The three fixes
made after round 3 (`1f8dc41`, `9b680b5`, `5a28e2d`) were verified by tests that failed first, by the
full suite, and by rerunning round 3's own probe script. No fresh reviewer has looked at them.
