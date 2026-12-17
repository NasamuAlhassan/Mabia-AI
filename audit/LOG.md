# Audit log

Commands run and changes made, in order, with results. Times are local to the session on 2026-12-17.
`<scratch>` is the session's temporary directory, outside the repository.

## Phase 0: starting state

| Step | Command | Result |
|---|---|---|
| Check tree | `git status --short`, `git diff --stat` | 12 modified files and 1 untracked on `main` (469 insertions, 147 deletions). Stopped and asked. |
| Owner's decision | (question in chat) | "Commit to main first" |
| Commit owner's work | `git add -A && git commit` on `main` | `710dc81` "Hold back unreviewed machine-made audio on calls; patient cards on list pages" |
| Branch | `git checkout -b audit/2026-12-17` | on `audit/2026-12-17`, tree clean |

Nothing was pushed.

## Phase 1: discover

Read: `README.md`, `render.yaml`, `.env.example`, `.gitignore`, both workflows, both scripts, all of
`backend/app/` except the bulk of `data/foods.py`, the frontend entry files (`api.js`, `db.js`,
`vault.js`, `lib/data.jsx`, `App.jsx`, `pages/Login.jsx`), `backend/tests/conftest.py`.
Output: `audit/BRIEF.md`.

## Phase 2: baseline

Toolchain: Python 3.12.10 (system), 3.12.16 (project `.venv`, created by uv, has no `pip`), 3.11.18
(clean venv made for this audit, the version `render.yaml` pins); Node v24.22.1, npm 12.2.1; uv 0.13.7.

| What | Command | Result |
|---|---|---|
| Clean backend install | `uv venv --python 3.11 <scratch>/venv311` then `uv pip install -r backend/requirements.txt` | OK, 28 packages |
| Backend tests, clean 3.11 | `<scratch>/venv311/Scripts/python -m pytest tests/ -q -p no:cacheprovider` (cwd `backend/`) | **6 failed, 322 passed** in 40.9 s |
| Backend tests, project `.venv` (3.12) | `.venv/Scripts/python -m pytest tests/ -q -p no:cacheprovider` | **6 failed, 322 passed** (same six) |
| Same, UTF-8 mode | `PYTHONUTF8=1 ... -m pytest tests/ -q` | **1 failed, 327 passed**; confirms five failures come from reading UTF-8 files with the Windows default encoding |
| Test script | `bash scripts/test.sh` | fails: `.venv/bin/python: No such file or directory` (Windows venv layout) |
| Byte-compile | `python -m compileall -q backend/app` | OK |
| Frontend install state | `npm ls --depth=0` (cwd `frontend/`) | consistent with the lockfile |
| Frontend tests | `npm test` | **12 passed, 0 failed** |
| Frontend build | `npm run build` | OK; `index-*.js` 299 kB (92 kB gzip), PWA precache 10 entries |
| Python dependency audit | `uvx pip-audit -r backend/requirements.txt` | could not resolve: uvx used Python 3.15, for which `psycopg2-binary==2.9.10` has no wheel and a source build needs `pg_config` |
| Python dependency audit, resolved set | `uv pip freeze` of the 3.11 venv, then `uvx pip-audit -r frozen311.txt --no-deps --disable-pip` | **14 distinct advisories in 3 packages**: starlette 0.41.3 (7), python-multipart 0.0.20 (6), pytest 8.3.4 (1) |
| npm dependency audit | `npm audit` | **14 vulnerable packages**: 2 critical, 5 high, 6 moderate, 1 low; all have a fix within the declared ranges |
| npm audit, production only | `npm audit --omit=dev` | 2 (react-router high, react-router-dom moderate) |
| Lint | none configured. Informational: `uvx ruff check backend --isolated --select F,SIM222,...` | 23 unused imports, 5 redefinitions, 2 unused variables, 1 assertion that is always true (`tests/test_regressions.py:2485`) |
| Type check | none configured | not run |

The six failing backend tests:

| Test | Cause |
|---|---|
| `test_the_shipped_corpus_speaks_real_dagbani` | `language/pipeline.py:140` reads `translations.json` with `read_text()` and no encoding; on Windows that is cp1252, so the Dagbani text is mis-decoded |
| `test_coverage_reports_what_a_caller_actually_hears` | same; mis-decoded source text marks lines stale, so fewer count as translated |
| `test_the_greeting_now_fits_the_synthesis_ceiling` | same; mojibake lengthens the greeting past the 100-character ceiling |
| `test_the_simulator_shows_what_she_actually_hears` | same |
| `test_every_catalogue_category_is_reachable_in_the_workbench` | the test reads `Voice.jsx` with `read_text()` and no encoding (`tests/test_regressions.py:3899`) |
| `test_mms_refuses_an_input_it_cannot_finish_inside_a_request` | `language/mms.py:97` reports "torch not installed" before it checks the length ceiling; torch is optional and absent from `requirements.txt`, so this fails on any clean install |

## Phase 3: audit

### Sandbox for audit scripts

`<scratch>/agents/harness.py` was written so that no audit script can touch the developer's database
or the shipped recordings. It must be the first import of a script. It points `DATABASE_URL` at a
temporary SQLite file, sets `SEED_ON_START=0`, removes telephony and language credentials from the
environment (so the built-in simulator is used and no third party is called), copies `backend/audio`
to a temporary directory and points the language pipeline at the copy.

| Step | Command | Result |
|---|---|---|
| Check the sandbox | `PYTHONUTF8=1 <scratch>/venv311/Scripts/python _smoke.py` (cwd `<scratch>/agents`) | 5 seeded patients, database and audio root both under the temp directory |

### Parallel read-only audit passes

Six subagents were started in parallel, each given `audit/BRIEF.md`, the finding format, the sandbox
and one area. They were told to change nothing in the repository and to write proof scripts only in
`<scratch>/agents/`. Reports land in `<scratch>/agents/reports/`.

| Area | Report | State when this entry was written |
|---|---|---|
| AUTH: authentication and access control | `auth.md` | finished: 11 findings (1 Critical, 6 High, 4 Medium) plus lesser observations |
| TEL: telephony webhooks and the call state machine | `tel.md` | running |
| EMG: emergency, dispatch and scheduler logic | `emg.md` | running |
| DATA: event log, sync, integrity, migration | `data.md` | running |
| LANG: language, audio, nutrition | `lang.md` | running |
| WEB: frontend, frontend/backend contract, deploy configuration | `web.md` | running |

### Dependencies (done by the lead while the passes ran)

Sources consulted on 2026-12-17: the PyPI JSON API for current versions and `requires_dist`; the
FastAPI release notes (https://fastapi.tiangolo.com/release-notes/); the Starlette release notes
(https://starlette.dev/release-notes/); the python-multipart changelog
(https://github.com/Kludex/python-multipart/blob/master/CHANGELOG.md); advisory text returned by
`pip-audit` (PyPA/OSV) and `npm audit` (GitHub Advisory Database).

| Step | Command | Result |
|---|---|---|
| Current versions | PyPI JSON API | fastapi 0.168.1, starlette 1.10.0, python-multipart 0.0.34, pytest 9.2.0 (latest 8.x is 8.4.2) |
| What pins Starlette | `requires_dist` of fastapi 0.115.6 | `starlette<0.42.0,>=0.40.0`; nothing newer can be installed without moving FastAPI |
| First FastAPI that allows Starlette 0.49.x | FastAPI release notes, read verbatim | 0.120.1 (`<0.50.0`). 0.133.0 is the first that supports Starlette 1.0. No "Breaking Changes" heading between 0.115.7 and 0.124.4. 0.118.0 moves the exit code of `yield` dependencies to after the response is sent. |
| Experiment 1 | `<scratch>/venv-mp`: current pins with python-multipart 0.0.34; `PYTHONUTF8=1 python -m pytest tests/ -q` | 1 failed (the torch test, unrelated), 327 passed: same as baseline |
| Experiment 2 | `<scratch>/venv-fa`: `fastapi>=0.120.1,<0.121` resolved to fastapi 0.120.4, starlette 0.49.3, python-multipart 0.0.34, pydantic 2.10.4; same test command | 1 failed (the torch test), 327 passed: same as baseline |
| Audit of experiment 2 | `uvx pip-audit -r frozen-fa.txt --no-deps --disable-pip` | Left: pytest 8.3.4 (1 advisory) and starlette 0.49.3 (5 advisories, all fixed only in Starlette 1.0.1 to 1.3.1) |
| Smoke test through the real database dependency | `python dep_smoke.py` in both venvs. The test suite replaces `get_db` with a shared session, so it never exercises the real generator; this script does, with the startup hook, across 31 requests (sign-in, enrol, record a danger sign, validate, driver call, outcome, sync, webhooks, audio upload) | Identical status codes on fastapi 0.115.6 and 0.120.4 |
| Static audio and `Range` | `python dep_static.py` in both venvs | Full file, single range and traversal attempt behave the same on both (200, 206, 404) |
| Is the `Range` advisory real here? | `python dep_range.py`: `GET /audio/kusaal/<file>` with a `Range` header of N digits (fits uvicorn's default header limit) | starlette 0.41.3: 0.19 s at 4,000 digits, 0.39 s at 8,000, 1.51 s at 15,000. starlette 0.49.3: 0.15 s, 0.008 s, 0.006 s. Confirms CVE-2025-62727 is reachable through the public `/audio` mount and fixed by the upgrade. |
| Does the app use the features behind the remaining Starlette advisories? | `grep -rn "request\.url\|HTTPEndpoint\|request\.base_url\|url_for" backend/app` | no matches |

### Documentation that could not be read

Africa's Talking's developer and help sites returned HTTP 403 to every automated fetch, so how (or
whether) Africa's Talking lets a receiver authenticate its callbacks was not confirmed from the
vendor's own documentation. A web search found only the title of the relevant help article
(https://help.africastalking.com/en/articles/5947646-how-can-ensure-that-the-post-request-to-my-callback-url-is-coming-from-africa-s-talking-and-not-some-other-place).
Any webhook fix is therefore designed not to depend on a vendor signature.

## Phase 3 onward (continued)

Entries are appended below as the work proceeds.

### Verification (Phase 3, second half)

- Seven verifier and auditor agents running on Fable all stopped at a usage limit partway through.
  The model was switched to Opus by the owner. Before that, the data and emergency reports had been
  saved in full.
- I ran the stopped verifiers' saved scripts myself (`<scratch>/agents/verify/v_auth_*.py`,
  `v_tela_*.py`, `v_telb_*.py`) inside the sandbox `harness.py`: a temporary SQLite database, a
  temporary copy of `backend/audio`, and no provider credentials. They reproduced AUTH-2 to AUTH-11,
  TEL-1 to TEL-4, the offline-RED gap and the pushed `referral_outcome`.
- New Opus agents:
  - one emergency and data verifier, which confirmed EMG-5, EMG-6, EMG-7, EMG-8, EMG-9 and EMG-13, and
    DATA-3, DATA-4, DATA-5 and DATA-6;
  - one language and frontend auditor, which reported LANG-1 to LANG-7 and WEB-1 to WEB-5.
- I checked LANG-1 myself: `backend/audio/dagbani/closing.wav` is 0.5 s of a repeating two-byte
  pattern, and the Kusaal clips were added by commit `eb3fa20` as locally generated speech.

### Fixes (Phase 5)

Each fix followed the same steps:
1. Write the test in `backend/tests/test_audit.py`.
2. `git stash push -- app`, run the test, and see it fail.
3. `git stash pop`.
4. Run the full suite with
   `<scratch>/venv-new/Scripts/python.exe -m pytest tests/ -q -p no:cacheprovider`
   from `backend/`.
5. Commit.

| Commit | Finding | Test result before the fix | Full suite after |
|---|---|---|---|
| dc3f54d | AUTH-2, 3, 4, 9, 10 (sync, nutrition), TEL-11 lists | new scope tests failed (outsider saw 5/5, 22/22 events, observation written) | passed |
| a4afffb | DATA-2 server-only types | pushed `referral_outcome` accepted | passed |
| d045eb3 | DATA-3 malformed payloads | null list / number in signs / MUAC "abc" wrote events and froze the record | passed |
| 1ba410b | DATA-1 offline RED | 0 emergencies after a synced bleeding sign | passed |
| 9f5a42a | DATA-5 future-dated times | future denial masked today's report | passed |
| 3e367cf | TEL-1, TEL-2, AUTH-7 | no token check; invented session id took over a bound call; USSD listed other facilities | passed |
| da49210 | AUTH-6 | token signed with the published literal accepted | passed |
| e2a068d | TEL-11 press, AUTH-10 | simulator press drove an Africa's Talking session | passed |
| e6b9302 | DATA-6 | blank second phone gave 422 | passed |
| 924d165 | EMG-5 | two confirms in two sessions sent the family SMS twice | passed. Threaded script `v_emd_1_race.py` after the fix: 1 family alert per member, 1 dispatch SMS, 1 validated event, 1 accepted and 1 cancelled offer, 1 facility SMS |
| 9bd6dd6 | WEB-3 | (workflow file; no Python test) the filter was run on sample bodies and printed only counts; both YAML files parse | — |
| 82ef16a | DEP-1, 2, 3 | see the dependency experiments above | passed on a clean venv with the new pins |
| 52e2a16 | DEP-6 | `npm audit`: 14 vulnerable (2 critical) | `npm audit`: 7 (0 critical); `npm test` 12/12; `npm run build` OK |
| 72cde93 | BASE-1, BASE-2 | 5 failures without `PYTHONUTF8` | passed without `PYTHONUTF8` |
| 3900721 | BASE-3 | MMS length test failed on a clean install | passed |
| 6921677 | TEL-4, TEL-5, EMG-1, 2, 3 | 0 SMS in each case | passed |
| fb47a1f | TEL-6, EMG-9 | 6 calls to one woman in a run | passed |
| 7fec667 | EMG-8 | the 10-minute job sent no reminder | passed |
| ec102fd | TEL-7 | 1 call counted as 2–3 attempts | passed |
| 703a759 | TEL-8, EMG-10 | session not visible from a second connection while ringing (`assert False is True`) | 363 passed |

**Two existing tests had their setup changed. Their assertions were not changed.**
- `tests/test_drivers.py::test_an_environment_key_makes_the_provider_ready` now also sets
  `WEBHOOK_TOKEN`. The readiness check now requires a token for the Africa's Talking provider, so the
  test needed it to describe a ready provider. This adds a requirement; nothing was relaxed.
- `tests/test_regressions.py::test_one_dropped_call_does_not_retire_an_antenatal_contact` now sets
  `contact.attempts = 3` instead of 2. The test places the call itself, bypassing the scheduler. With
  attempts counted once, at placement, the scheduler would already have counted this third call. The
  assertions (a dropped third call does not retire the contact) are unchanged. The reason is recorded
  in commit `ec102fd`.

**Attempts that were reverted or reworked before committing.**
- **EMG-5, first version.** The threaded script still showed two drivers offered, because the route
  called `offer_next_driver` whatever the outcome. Now `validate_emergency` returns `None` to the loser,
  and the route offers a driver only when it won.
- **TEL-6, first version** ("process only the latest contact; skip if an outreach call is open"). It
  broke two scheduler tests that rely on every due contact being processed. Replaced with: process every
  contact for bookkeeping, but place at most one call per woman per run.
- **An ordering problem between tests.** The offline-RED test opened an emergency for a seeded patient,
  which broke the outsider test's `== 0`. That test now compares counts before and after.

### Phase 7 (first part, during re-audit round 1)

| Commit | Finding | Before | After |
|---|---|---|---|
| f4789b3 | BASE-6 | the test asserted `... or True` | the test passes with the hash-based guard and fails when the guard is reverted to comparing sizes (checked by editing `conftest.py` temporarily, then `git checkout` of that file) |
| ea3030e | BASE-4 | `scripts/test.sh` on Windows: "Python was not found" (the `python3` Store placeholder) | on a scratch copy (`<scratch>/testsh`, made with `git ls-files` + tar), a fresh Python 3.12 venv, 363 backend tests passed, 12/12 frontend. 5,543 deprecation warnings came from the anyio that a fresh install resolves, used by Starlette's test client, not from the app. |
| cc1f285 | BASE-7 | README said 285 and 230 | 363 (updated again at the end) |
| 5d7cafe | SCHED-AUTH | a token for "no-such-user" placed 5 calls through run-due | 401; the full suite gave 366 passed |

### Phase 6: re-audit round 1

A fresh Opus agent reviewed `git diff main..audit/2026-12-17` (20 commits), with no access to my
reasoning or reports, and ran its own probes (`<scratch>/agents/reaudit/r_*.py`). It found RA-1 to
RA-9; see FINDINGS.md. It ran the suite: 363 passed.

Fixes, each with a test written to fail first and the full suite after:

| Commit | Finding | Suite after |
|---|---|---|
| 9f7880b | RA-1 (the agent's `r_3_contacts.py` rerun: the on-time woman is rung on run 1) | 368 passed |
| 8febd48 | RA-4 | 369 passed (+1 deliberately failing RA-3 test, kept out of this commit) |
| 905e7de | RA-3 | 370 passed |
| 6463eba | RA-2 (the agent's `r_1_sync_reraise.py` rerun: emergencies 1 → 1, no new SMS) | 371 passed |
| cbeac98 | RA-5 | 372 passed |
| 4b4a9d5 | RA-6 | 374 passed; frontend `npm test` 12/12, `npm run build` OK |
| 1bce264 | RA-7 payloads | 377 passed (+1 deliberately failing delivery test, kept out of this commit) |
| f8c24b1 | RA-7 delivery | 378 passed |
| 5c165dd | RA-8 logs | filter run on a sample body: nested counts shown, strings dropped; YAML parses |
| e12388e | RA-9 | probe on a scratch copy: key generated when unset, not when `.env` sets one |

To keep one fix per commit, a test for the next fix was moved out of the file, the commit made, and the
test put back with its fix. No test was removed from the final suite.

### LANG-2 independent check, and fix

- I reran `lang_pool.py` and `lang_pool2.py` and confirmed the 500s.
- My own probes (`<scratch>/agents/mine/held.py`, `held30.py`) located where the connections are held.
  - `/preview` holds one during the third-party call.
  - `/status` holds none during the call; its connections are held in `sync_catalogue`.
- I fixed `/preview` (`a28c0ad`). After the fix, `lang_pool2.py` gave: voice webhook 200 in 0.02 s
  with 15 slow previews in flight (before: 500 after 30.05 s). Suite: 379 passed.

### Phase 6: re-audit round 2

A second fresh agent reviewed the 15 commits after `703a759` (`<scratch>/agents/reaudit2/`). It found
R2-1 (High; a regression from `6463eba`) and R2-2 to R2-8.

| Commit | Finding | Result |
|---|---|---|
| 9e70c98 | R2-1, R2-2 | Suite 380 passed. The agent's `r2_sync.py` rerun gave: A (AMBER after a cancel) 0 open cases; B (bleed after a cancel) 1; C (after a refused case) 1; D (after care) 1. |
| af121bd | R2-5 | 381 passed |
| 03dc378 | R2-6 | Probed six cases on a scratch copy. The first probe exposed a bug in my own edit: with no `.env`, `sed` failed under `pipefail` and the script exited. Fixed before committing. That first probe also echoed two throwaway random keys it had generated in the scratch copy; they were never used anywhere. |

R2-3 (provider outage) and R2-4 (delivery has no effect) behave as on `main`. Each needs a decision:
see FINDINGS.md.

### Final baseline (re-run)

| Check | Command | Result |
|---|---|---|
| Backend dependency audit | `pip freeze` of the fresh venv built from the branch's `requirements.txt`, then `uvx pip-audit -r frozen-final.txt --no-deps --disable-pip` | 6 distinct advisories (pytest PYSEC-2026-1845; starlette PYSEC-2026-161, -248, -249, -2280, -2281), all needing major upgrades. The tool prints "12" because each appears twice. Baseline: 14. |
| npm audit | `npm audit` / `npm audit --omit=dev` | 7 (5 moderate, 2 high, 0 critical) / 2 (1 moderate, 1 high). Baseline: 14 (2 critical, 5 high) / 2. |

### Phase 6: re-audit round 3 (the last the rules allow)

A third fresh agent reviewed `a28c0ad`, `9e70c98`, `af121bd` and `03dc378`
(`<scratch>/agents/reaudit3/`). It found R3-1 (High; a regression from `9e70c98`) and R3-2 to R3-8.

| Commit | Finding | Result |
|---|---|---|
| 1f8dc41 | R3-1, R3-2, R3-3 | 3 new tests failed on the previous `app/` (checked with `git stash push -- app`) and pass after. Full suite: 384 passed. Rerun of the agent's `r3_sync.py`: P2, P2b, P3, P4 no longer reopen, and P6/P7 are unchanged. P1 still shows 1 case because that probe dates the re-report before the cancel, which the new rule treats as an old report; my test dates it after, and it opens. The R2-1 test's later events are now dated after the cancel (its assertions are unchanged). My first version of the old-report test was wrong: it expected a late bleed after a cancelled *arm* case not to raise. A sign the case never covered is new information, so the test was split, and now asserts that such a report does raise. |
| 9b680b5 | R3-6 | 385 passed |
| 5a28e2d | R3-5 | probed six layouts of `.env` on a scratch copy; each matches the app |
| 51fc087 | R2-7 | README says 385 |

Left open and recorded: R3-4 (thread pool, more than 40 previews), R3-7 (no "WORSE" for a sign added to an
open case, as on `main`), R3-8 (repeated folds).

### Final state

| Check | Result |
|---|---|
| Backend suite (`venv-new`, no UTF-8 mode) | 385 passed, 0 failed |
| Frontend `npm test` | 12/12 |
| Frontend `npm run build` | OK |
| `pip-audit` (fresh venv from `requirements.txt`) | 6 distinct advisories, all needing major upgrades |
| `npm audit` / `--omit=dev` | 7 (0 critical, 2 high) / 2 |
