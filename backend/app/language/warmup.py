"""Getting her call's clips ready before the handset rings.

A clip takes a few seconds to make and a call does not wait: the line has to be
on disk before it is needed. For real calls that is the batch job, run by a
person on the Voice screen. For the demo stage it is this -- pick a woman, and
every line her check-in can say is prepared in the background, in her language
and for her week of pregnancy, in the order the call will reach them.

A couple at a time, and that is meant for the whole service, not for each
language. The Space is one small shared machine; a queue of forty requests from
an eager page would slow the very clips it is waiting for, and would do the
same to anyone else using the service. So one language is warmed at a time, by
one runner, two lines at once. A second language asked for meanwhile waits its
turn behind the first -- seven visitors each choosing a different language used
to be fourteen requests in flight, which is not "a couple".

The state kept here is which languages are waiting or being warmed and the last
thing that went wrong. It lives in memory and is lost on a restart, which is
fine: what is ready is read off the disk, never from here.
"""
import logging
import queue
import threading
from typing import Dict, List, Tuple

from .. import prompts
from ..db import SessionLocal
from . import pipeline

log = logging.getLogger("mabia.warmup")

WORKERS = 2

# language -> {"running": queued or being warmed, "error": the last failure}
_JOBS: Dict[str, dict] = {}
# The languages waiting their turn, oldest first, each with its missing lines.
_QUEUE: List[Tuple[str, List[str]]] = []
# Whether the one runner that works through the queue is alive.
_RUNNER = {"alive": False}
_GUARD = threading.Lock()

# What a visitor is told when something unexpected went wrong. The detail --
# which can be a line of SQL, or a path on this machine -- goes to the log and
# not onto a public page.
WENT_WRONG = ("Some of her clips could not be prepared. It has been noted; "
              "try again in a minute.")


def session_factory():
    """A database session of the job's own. Never the request's: that one is
    closed the moment the response is sent, and the job outlives it."""
    return SessionLocal()


def spawn(job) -> None:
    threading.Thread(target=job, daemon=True, name="mabia-warmup").start()


def lines_for(db, patient) -> List[str]:
    """Every line her check-in call can say, in the order it reaches them.

    Asked of the same functions the call asks, so this cannot prepare a
    question she will not be put -- fetal movement before twenty weeks -- or
    miss one she will. No diet block: the stage's call does not carry it.

    The three lines a driver hears are on the end. They are spoken in her
    language on his handset the moment a worker confirms, which is the part of
    the story with the least time to spare.
    """
    from ..telephony import ivr

    keys = ["greet_consent", "escape_hint"]
    keys += ["danger_" + key
             for key, _ in ivr.danger_questions_at(ivr.week_of(patient))]
    bkey, _ = prompts.BIRTH_PLAN_QUESTION
    keys += [bkey, "birth_plan_yes", "birth_plan_no", "next_visit_prefix",
             prompts.weeks_key(ivr.weeks_to_next_visit(db, patient.id)),
             "closing", "red_closing", "not_understood", "reschedule",
             "no_answer", "nurse_connecting", "nurse_unavailable",
             "driver_request", "driver_accepted", "driver_declined"]
    return keys


def progress(db, patient) -> dict:
    """How much of her call can be heard right now."""
    language = (patient.language or "english") if patient is not None else "english"
    keys = lines_for(db, patient) if patient is not None else []
    known = language in pipeline.ALL_LANGUAGES
    with _GUARD:
        job = dict(_JOBS.get(language) or {})
    return {
        "language": language,
        "ready": sum(1 for key in keys
                     if known and pipeline.clip_on_disk(language, key)),
        "total": len(keys),
        "warming": bool(job.get("running")),
        # Who would make a missing clip. "none" means nobody can: the page
        # falls back to reading the English aloud.
        "voice": pipeline.speaker_for(language) if known else "none",
        "error": job.get("error"),
    }


def start(db, patient) -> dict:
    """Begin preparing her call, unless that is already under way or queued."""
    language = patient.language or "english"
    if language in pipeline.ALL_LANGUAGES and pipeline.speaker_for(language) != "none":
        missing = [key for key in lines_for(db, patient)
                   if pipeline.clip_on_disk(language, key) is None]
        launch = False
        with _GUARD:
            job = _JOBS.get(language)
            if missing and not (job and job.get("running")):
                _JOBS[language] = {"running": True, "error": None}
                _QUEUE.append((language, missing))
                if not _RUNNER["alive"]:
                    _RUNNER["alive"] = True
                    launch = True
        if launch:
            try:
                spawn(_drain)
            except Exception:
                # The runner never started, so nothing will ever work through
                # the queue. Say so, and do not leave the languages in it
                # marked as being warmed for the rest of the process's life.
                log.exception("the warm-up runner could not be started")
                _abandon_queue()
    return progress(db, patient)


def _abandon_queue() -> None:
    with _GUARD:
        _RUNNER["alive"] = False
        for language, _ in _QUEUE:
            _JOBS[language] = {"running": False, "error": WENT_WRONG}
        del _QUEUE[:]


def _drain() -> None:
    """The one runner: each waiting language in turn, until none is left."""
    while True:
        with _GUARD:
            if not _QUEUE:
                _RUNNER["alive"] = False
                return
            language, keys = _QUEUE.pop(0)
        try:
            _run(language, keys)
        except Exception:
            log.exception("warming %s failed", language)
            _failed(language, WENT_WRONG)
        finally:
            with _GUARD:
                _JOBS.setdefault(language, {})["running"] = False


def _run(language: str, keys: List[str]) -> None:
    pending: "queue.Queue[str]" = queue.Queue()
    for key in keys:
        pending.put(key)
    gave_up = threading.Event()

    def work():
        db = session_factory()
        try:
            while not gave_up.is_set():
                try:
                    key = pending.get_nowait()
                except queue.Empty:
                    return
                try:
                    pipeline.prepare_clip(db, language, key)
                except pipeline.ClipError as exc:
                    # These are sentences written to be read: which service,
                    # and what it said.
                    _failed(language, str(exc))
                    # A service that is down is down for every remaining line.
                    # Asking forty more times costs forty timeouts.
                    if "unavailable" in str(exc).lower():
                        gave_up.set()
                except Exception:               # never let a job die silently
                    db.rollback()
                    log.exception("preparing %s/%s failed", language, key)
                    _failed(language, WENT_WRONG)
        finally:
            db.close()

    if WORKERS <= 1:
        work()
        return
    threads = []
    for _ in range(WORKERS):
        thread = threading.Thread(target=work, daemon=True,
                                  name="mabia-warmup-line")
        try:
            thread.start()
        except RuntimeError:
            # No thread to be had. One worker, or this runner itself, will do.
            log.exception("a warm-up worker could not be started")
            break
        threads.append(thread)
    if not threads:
        work()
    for thread in threads:
        thread.join()


def _failed(language: str, reason: str) -> None:
    with _GUARD:
        _JOBS.setdefault(language, {})["error"] = reason
