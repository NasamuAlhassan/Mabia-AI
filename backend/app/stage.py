"""The demo stage: every handset in one emergency, on one screen.

Mabia's whole argument is a chain -- a call, a danger sign, a worker who
confirms, a family told, a driver rung, a facility warned -- and no single
person ever holds more than one link of it. A woman sees her own phone; her
husband sees one text; the driver hears one question. Shown one screen at a
time, the chain cannot be seen at all.

So this puts the four handsets side by side for one woman: hers, her family's,
her driver's and the worker's own. Nothing here is a mock. Every call on the
stage is a row the real webhook drives, every text is a row send_sms wrote,
and every step is taken by the same service function a real handset would
trigger. The stage only reads, and lays what it reads out by handset.

It works with the simulator provider and nothing else: with a real provider
selected, the "phones" would be real people's.
"""
import datetime as dt
import threading
import time
from typing import List, Optional

from sqlalchemy import or_

from . import events as ev
from . import phones as numbers
from . import prompts, services, voice_reports
from . import settings_store as store
from .config import demo_mode, public_demo
from .engines.risk import labels_for
from .language import warmup
from .models import (CallSession, CareCircleMember, Dispatch, Driver, Emergency,
                     Event, Facility, Message, Patient, PatientState, User)
from .security import can_reach, patient_in_reach, reach_clause
from .telephony import turns

SLOTS = ("mother", "family", "driver", "worker")
MAX_PATIENTS = 50
MAX_MESSAGES = 20
MAX_TIMELINE = 40

# The seeded health worker. Her presence is one of the three things that make
# a database a demo one -- see is_demo.
DEMO_WORKER_PHONE = "+233200000001"


def enabled(db) -> bool:
    return store.get(db, "telephony_provider") == store.SIMULATOR


def is_demo(db) -> bool:
    """Whether this database may be wiped back to the seeded caseload."""
    return why_not_a_demo(db) is None


def why_not_a_demo(db) -> Optional[str]:
    """The reason this database may not be reset, or None if it may.

    Five things, all of them, and the last two are the ones that count.

    The first three are what the deployment says about itself: DEMO_MODE is on
    (or, left unset, SEED_ON_START is); the provider in force is the
    simulator; and the seeded worker is here under her seeded id. None of
    those is proof. Seeding is on by default, so a programme that never
    touched a setting says "demo" too, and the provider is a setting any
    worker can change.

    The last two are facts about the data, which a real programme cannot pass
    by leaving its settings alone. Nobody works here except the four seeded
    workers: a programme has staff of its own. And nothing in this database
    was ever sent through a real provider: one call or one text that left the
    building means there are real people in these records, whatever the
    provider is set to today.
    """
    from .seed import SEEDED_WORKER_PHONES, seeded_id

    if not demo_mode():
        return "This deployment is not marked as a demo."
    if not enabled(db):
        return "A real telephony provider is selected."
    worker = db.get(User, seeded_id("user", DEMO_WORKER_PHONE))
    if worker is None or worker.phone != DEMO_WORKER_PHONE:
        return "The demo caseload was never seeded here."

    seeded = [seeded_id("user", phone) for phone in SEEDED_WORKER_PHONES]
    if db.query(User).filter(User.id.notin_(seeded)).count():
        return "There are workers here besides the demo's own."

    if real_people_here(db):
        return ("Calls or messages in this database went out through a "
                "real provider.")
    return None


def real_people_here(db) -> bool:
    """Whether a call or a text in this database ever left through a real
    provider. One is enough: there are real people in these records then,
    whatever the provider is set to today."""
    for model in (CallSession, Message):
        real = (db.query(model)
                  .filter(or_(model.provider.is_(None),
                              model.provider != "simulator")).count())
        if real:
            return True
    return False


# A reset rebuilds the whole database, and the stage of everyone else looking
# at the demo with it. Once is a button; in a loop it is a way to keep the
# demo unusable, and to keep SQLite's one write lock busy while doing it.
RESET_COOLDOWN_SECONDS = 20
_RESETTING = threading.Lock()
_LAST_RESET = {"at": None}


def reset_once(db) -> Optional[int]:
    """Reset, unless one has just been done. Returns the seconds to wait when
    it is refused, and None when the reset ran."""
    if not _RESETTING.acquire(blocking=False):
        return RESET_COOLDOWN_SECONDS
    try:
        last = _LAST_RESET["at"]
        if last is not None:
            waited = time.monotonic() - last
            if waited < RESET_COOLDOWN_SECONDS:
                return max(1, int(RESET_COOLDOWN_SECONDS - waited))
        _LAST_RESET["at"] = time.monotonic()
        reset(db)
        return None
    finally:
        _RESETTING.release()


def reset(db) -> None:
    """Back to the seeded caseload: no calls, no cases, no messages.

    The one place in this codebase that deletes from the event log, and the
    caller has already established that this is a demo database. Everything a
    showing writes goes; what took real effort to make stays. Settings stay,
    so the provider chosen in Setup is still chosen. The script's translations
    and clips stay too, and not only to save the work: a clip on disk whose
    row has been deleted is adopted afresh as audio that "shipped with the
    build", which would lift the review gate on every machine clip here.

    Seeded rows get the ids they had before -- they are derived from the phone
    number -- so a worker who is signed in stays signed in.
    """
    from .models import (CallbackRequest, Child, Contact, NurseShift, Phrase,
                         UssdSession)
    from .seed import seed, worker_pin_hashes

    # The slow part first, before anything is written. Hashing four PINs is a
    # deliberate half second of arithmetic, and done after the first delete it
    # was half a second with SQLite's write lock held and every keypress on
    # every call waiting behind it.
    pin_hashes = worker_pin_hashes()

    # A reviewed line points at the worker who reviewed it. The pointer is
    # lifted while the workers are rebuilt and put back after, so a database
    # that enforces the reference does not refuse the rebuild.
    reviewers = {phrase.id: phrase.reviewed_by
                 for phrase in db.query(Phrase)
                                 .filter(Phrase.reviewed_by.isnot(None)).all()}
    if reviewers:
        (db.query(Phrase).filter(Phrase.reviewed_by.isnot(None))
           .update({"reviewed_by": None}, synchronize_session=False))

    # Children before parents, for the same reason.
    for model in (Dispatch, Emergency, CallSession, Message, UssdSession,
                  CallbackRequest, Contact, Event, PatientState,
                  CareCircleMember, Child, Patient, Driver, NurseShift, User,
                  Facility):
        db.query(model).delete(synchronize_session=False)
    db.flush()
    # The session still holds the rows just deleted, under ids the seed is
    # about to use again.
    db.expunge_all()

    seed(db, pin_hashes)
    db.flush()

    # The recordings of the spoken messages just deleted. The sample clips
    # stay: they are a machine voice reading test sentences, and cost the
    # language service real time to make.
    voice_reports.forget_all()

    workers = {worker.id for worker in db.query(User).all()}
    for phrase_id, reviewer in reviewers.items():
        if reviewer in workers:
            (db.query(Phrase).filter(Phrase.id == phrase_id)
               .update({"reviewed_by": reviewer}, synchronize_session=False))
    db.commit()


# ---------------------------------------------------------------- the view


def view(db, user: User, patient_id: Optional[str] = None) -> dict:
    if not enabled(db):
        return {"enabled": False,
                "provider": store.get(db, "telephony_provider")}

    women = (db.query(Patient)
               .filter(Patient.status == "active", reach_clause(user))
               .order_by(Patient.name, Patient.id)
               .limit(MAX_PATIENTS).all())
    listed = [_listed(db, woman) for woman in women]

    if patient_id:
        patient = patient_in_reach(db, patient_id, user)
    else:
        # Someone with nothing open first: the story starts with a quiet
        # record and a routine call, not with a case already under way.
        quiet = [w for w, row in zip(women, listed)
                 if not row["has_open_emergency"]]
        patient = (quiet or women or [None])[0]

    if patient is None:
        return {"enabled": True, "demo": is_demo(db), "patients": [],
                "patient": None, "phones": [], "desk": _desk(db, user, None),
                "emergency": None, "timeline": [],
                "audio": warmup.progress(db, None)}

    emergency = open_emergency(db, patient)
    phones = _phones(db, user, patient, emergency)

    from .api.emergencies import _view as emergency_view
    return {
        "enabled": True,
        "demo": is_demo(db),
        # Anyone can sign in here, so a recording made on this stage can be
        # played by other visitors until it is let go. The page says so
        # before she speaks.
        "public_demo": public_demo(),
        "recordings_minutes": voice_reports.PUBLIC_DEMO_MINUTES,
        "patients": listed,
        "patient": {**_listed(db, patient), "phone": patient.phone},
        "phones": phones,
        "desk": _desk(db, user, patient),
        "emergency": emergency_view(db, emergency) if emergency else None,
        "timeline": _timeline(db, user, patient, phones),
        "audio": warmup.progress(db, patient),
    }


def _listed(db, patient: Patient) -> dict:
    from .api.worklist import weeks_pregnant

    state = db.get(PatientState, patient.id)
    return {
        "id": patient.id,
        "name": patient.name,
        "village": patient.community,
        "weeks": weeks_pregnant(patient),
        "language": patient.language,
        "language_label": prompts.language_label(patient.language),
        "risk": state.risk_level if state else "green",
        "has_open_emergency": open_emergency(db, patient) is not None,
    }


def open_emergency(db, patient: Patient) -> Optional[Emergency]:
    return (db.query(Emergency)
              .filter(Emergency.patient_id == patient.id,
                      Emergency.status.in_(services.OPEN_STATES))
              .order_by(Emergency.created_at.desc()).first())


def live_call(db, phone: Optional[str]) -> Optional[CallSession]:
    """The simulator call ringing or in progress on this number, if any."""
    if not phone:
        return None
    return (db.query(CallSession)
              .filter(CallSession.provider == "simulator",
                      CallSession.phone == numbers.normalise(phone),
                      CallSession.ended_at.is_(None))
              .order_by(CallSession.started_at.desc(), CallSession.id.desc())
              .first())


# ---------------------------------------------------------------- handsets


def _phones(db, user: User, patient: Patient,
            emergency: Optional[Emergency]) -> List[dict]:
    from .api.worklist import weeks_pregnant

    weeks = weeks_pregnant(patient)
    mother = _phone(
        db, user, "mother", patient.name,
        ", ".join(part for part in (
            patient.community,
            "{} weeks".format(weeks) if weeks is not None else None) if part),
        patient.phone, patient.language, about=patient)

    member = _family(db, patient)
    if member is None:
        family = _phone(db, user, "family", None,
                        "No family contact recorded", None, patient.language)
    else:
        role = ("decides" if member.role == "decision_maker"
                else "emergency contact")
        family = _phone(
            db, user, "family", member.name,
            ", ".join(part for part in (member.detail, role) if part),
            member.phone, patient.language, about=patient)

    driver = stage_driver(db, patient, emergency)
    if driver is None:
        wheels = _phone(db, user, "driver", None,
                        "No driver registered", None, patient.language)
    else:
        wheels = _phone(
            db, user, "driver", driver.name,
            "{}, {}".format((driver.vehicle_type or "vehicle").capitalize(),
                            driver.community),
            driver.phone, patient.language, about=patient)

    worker = _phone(db, user, "worker", user.name, _job(user), user.phone,
                    user.language or patient.language)
    return [mother, family, wheels, worker]


def _job(user: User) -> str:
    return {"cho": "CHPS worker", "nurse": "Nurse",
            "nutrition_officer": "Nutrition officer",
            "admin": "Administrator"}.get(user.role, "Health worker")


def _family(db, patient: Patient) -> Optional[CareCircleMember]:
    """Who decides whether she goes: the decision-maker, else the person rung
    when she cannot be reached. The same two roles the family alert texts."""
    rows = {m.role: m for m in db.query(CareCircleMember).filter(
        CareCircleMember.patient_id == patient.id,
        CareCircleMember.role.in_(["decision_maker", "emergency"])).all()}
    return rows.get("decision_maker") or rows.get("emergency")


def stage_driver(db, patient: Patient,
                 emergency: Optional[Emergency]) -> Optional[Driver]:
    """Whose handset the driver's phone is, right now.

    It changes hands as the cascade moves: whoever is being rung for her, then
    whoever accepted, and before any of that the man who would be rung first.
    """
    if emergency is not None:
        ringing = (db.query(CallSession)
                     .filter(CallSession.provider == "simulator",
                             CallSession.purpose == "driver",
                             CallSession.emergency_id == emergency.id,
                             CallSession.ended_at.is_(None))
                     .order_by(CallSession.started_at.desc(),
                               CallSession.id.desc()).first())
        if ringing is not None and ringing.driver_id:
            driver = db.get(Driver, ringing.driver_id)
            if driver is not None:
                return driver
        accepted = (db.query(Dispatch)
                      .filter(Dispatch.emergency_id == emergency.id,
                              Dispatch.status == "accepted").first())
        if accepted is not None:
            driver = db.get(Driver, accepted.driver_id)
            if driver is not None:
                return driver
    ranked = services.rank_drivers(db, patient)
    return ranked[0] if ranked else None


def _phone(db, user: User, slot: str, name: Optional[str], detail: str,
           phone: Optional[str], language: Optional[str],
           about: Optional[Patient] = None) -> dict:
    live, last = None, None
    if phone:
        query = db.query(CallSession).filter(
            CallSession.provider == "simulator",
            CallSession.phone == numbers.normalise(phone))
        # Her calls, and the calls made about her. A driver's handset shows
        # the dispatch for this woman and not one for somebody else's.
        if about is not None:
            query = query.filter(CallSession.patient_id == about.id)
        rows = (query.order_by(CallSession.started_at.desc(),
                               CallSession.id.desc()).limit(8).all())
        live = next((s for s in rows if s.ended_at is None), None)
        last = next((s for s in rows if s.ended_at is not None), None)
    return {
        "slot": slot,
        "name": name,
        "detail": detail,
        "phone": phone,
        "language": language,
        "call": None if live is None else {
            "session_id": live.id,
            "purpose": live.purpose,
            "ringing": bool(live.ringing),
            "state": live.state,
            "started_at": live.started_at,
            "caller": "Mabia",
            "turn": turns.turn(db, live),
        },
        "last_call": None if last is None else {
            "session_id": last.id,
            "purpose": last.purpose,
            "outcome": last.outcome,
            "ended_at": last.ended_at,
        },
        "messages": inbox(db, user, phone),
    }


def inbox(db, user: User, phone: Optional[str]) -> List[dict]:
    """The texts that reached this number, newest first.

    Only what was sent. A message the provider refused never arrived, and
    showing it on the handset would say that it had.
    """
    if not phone:
        return []
    rows = (db.query(Message)
              .filter(Message.to_phone == numbers.normalise(phone),
                      Message.status == "sent")
              .order_by(Message.created_at.desc(), Message.id.desc())
              .limit(MAX_MESSAGES * 3).all())
    out = []
    for message in rows:
        # An alert names a patient and her danger sign. One about a woman
        # outside this worker's reach is not hers to read, on any handset.
        about = db.get(Patient, message.patient_id) if message.patient_id else None
        if about is not None and not can_reach(about, user):
            continue
        out.append({"id": message.id, "body": message.body,
                    "kind": message.kind, "at": message.created_at})
        if len(out) >= MAX_MESSAGES:
            break
    return out


def _desk(db, user: User, patient: Optional[Patient]) -> dict:
    """The facility line. Nobody holds it up, but its texts are part of the
    story: this is where "prepare now" lands."""
    facility = (db.get(Facility, patient.facility_id)
                if patient is not None and patient.facility_id else None)
    if facility is None:
        return {"name": None, "phone": None, "messages": []}
    return {"name": facility.name, "phone": facility.phone,
            "messages": inbox(db, user, facility.phone)}


# ---------------------------------------------------------------- timeline


_SIGNS = {
    "bleeding": "bleeding",
    "severe_headache": "a bad headache or blurred vision",
    "convulsions": "fits or convulsions",
    "fever": "fever",
    "reduced_fetal_movement": "the baby moving less",
}

_OUTCOMES = {
    "care_received": "she received care",
    "not_reached": "she did not reach care",
    "refused": "care was refused",
}


def _when(raw) -> Optional[dt.datetime]:
    if isinstance(raw, dt.datetime):
        return raw
    try:
        return dt.datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None


def _timeline(db, user: User, patient: Patient, phones: List[dict]) -> List[dict]:
    """What has happened to her, newest first, as sentences.

    Read from the same rows everything else reads -- calls, the event log,
    messages, dispatches -- and written for someone who has never seen the
    product: what she answered is given as what it meant, not as a key.
    """
    first = (patient.name or "She").split()[0]
    slot_of = {numbers.normalise(p["phone"]): p["slot"]
               for p in reversed(phones) if p["phone"]}
    items: List[dict] = []

    def add(at, kind: str, text: str, slot: Optional[str] = None,
            voice: Optional[dict] = None) -> None:
        at = _when(at)
        if at is not None:
            items.append({"at": at, "kind": kind, "text": text, "slot": slot,
                          "voice": voice, "_n": len(items)})

    def who(phone: Optional[str]) -> str:
        return _owner(db, patient, phone)

    # --- calls -------------------------------------------------------------
    calls = (db.query(CallSession)
               .filter(CallSession.provider == "simulator",
                       CallSession.patient_id == patient.id)
               .order_by(CallSession.started_at.desc(), CallSession.id.desc())
               .limit(12).all())
    for call in calls:
        driver = (db.get(Driver, call.driver_id)
                  if call.purpose == "driver" and call.driver_id else None)
        slot = "driver" if call.purpose == "driver" else "mother"
        name = driver.name if driver is not None else first
        if call.purpose == "driver":
            add(call.started_at, "call",
                "Mabia rang {}, a driver, to ask for transport.".format(name), slot)
        elif call.purpose == "hotline":
            add(call.started_at, "call",
                "{} flashed the hotline and Mabia rang her straight back, "
                "so the call costs her nothing.".format(first), slot)
        else:
            add(call.started_at, "call",
                "Mabia rang {} for her check-in.".format(first), slot)

        hung_up = None
        for entry in call.transcript or []:
            prompt = entry.get("prompt") if isinstance(entry, dict) else None
            if not prompt:
                continue
            if prompt == "hangup":
                hung_up = entry
                continue
            if prompt == "spoken":
                # An answer she gave aloud. What it was taken to mean is the
                # keypress that follows it, told by the next entry as usual.
                add(entry.get("at"), "voice", _spoken(entry), slot,
                    voice={"kind": "answer",
                           "heard": entry.get("text"),
                           "english": entry.get("english"),
                           "language": entry.get("language"),
                           "understood": entry.get("understood"),
                           "sample": bool(entry.get("sample")),
                           "signs": [], "audio_url": None})
                continue
            text = _said(prompt, entry.get("pressed"), name,
                         call.purpose == "driver")
            if text:
                add(entry.get("at"), "call" if prompt == "answered" else "answer",
                    text, slot)

        if call.ended_at is not None:
            add(call.ended_at, "call", _ended(call, hung_up, name), slot)

    # --- the event log -----------------------------------------------------
    kinds = (ev.EMERGENCY_RAISED, ev.EMERGENCY_VALIDATED, ev.REFERRAL_OUTCOME,
             ev.RED_CLOSED, ev.NURSE_ROUTED, ev.TRANSPORT_REQUESTED)
    events = (db.query(Event)
                .filter(Event.patient_id == patient.id,
                        Event.event_type.in_(kinds))
                .order_by(Event.occurred_at.desc()).limit(MAX_TIMELINE).all())
    for event in events:
        payload = event.payload or {}
        if event.event_type == ev.EMERGENCY_RAISED:
            reasons = labels_for(payload.get("reasons") or [], limit=3) or "danger signs"
            add(event.occurred_at, "emergency",
                ("The emergency got worse: now also {}.".format(reasons)
                 if payload.get("escalation")
                 else "Emergency raised for {}: {}. Nothing is sent to her "
                      "family or a driver until a health worker confirms."
                      .format(first, reasons)))
        elif event.event_type == ev.EMERGENCY_VALIDATED:
            actor = db.get(User, event.actor_id) if event.actor_id else None
            add(event.occurred_at, "emergency",
                "{} confirmed the emergency.".format(
                    actor.name if actor else "A health worker"), "worker")
        elif event.event_type == ev.REFERRAL_OUTCOME:
            outcome = payload.get("outcome") or ""
            add(event.occurred_at, "outcome",
                "Outcome recorded: {}. The case is closed.".format(
                    _OUTCOMES.get(outcome, outcome.replace("_", " ") or "noted")),
                "worker")
        elif event.event_type == ev.RED_CLOSED:
            add(event.occurred_at, "outcome",
                "The emergency was cancelled before anyone was sent.", "worker")
        elif event.event_type == ev.NURSE_ROUTED:
            add(event.occurred_at, "call",
                "{} asked for a nurse; Mabia is ringing {}.".format(
                    first, who(payload.get("to"))), "mother")
        elif event.event_type == ev.TRANSPORT_REQUESTED:
            add(event.occurred_at, "call",
                ("{} asked for transport; Mabia is ringing {}.".format(
                    first, payload.get("driver") or "her driver")
                 if payload.get("numbers")
                 else "{} asked for transport and no driver is registered "
                      "for her village.".format(first)), "mother")

    # --- what she said in her own words ------------------------------------
    for report in voice_reports.for_patient(db, patient.id, limit=12):
        add(report["at"], "voice", _message(first, report), "mother",
            voice={"kind": "message", **report})

    # --- texts -------------------------------------------------------------
    texts = (db.query(Message)
               .filter(Message.patient_id == patient.id)
               .order_by(Message.created_at.desc(), Message.id.desc())
               .limit(MAX_TIMELINE).all())
    for message in texts:
        slot = slot_of.get(message.to_phone)
        if message.status == "sent":
            add(message.created_at, "sms",
                "Text to {}: {}".format(who(message.to_phone), message.body), slot)
        else:
            add(message.created_at, "sms",
                "A text to {} could not be sent.".format(who(message.to_phone)),
                slot)

    # --- dispatch and arrival ----------------------------------------------
    cases = (db.query(Emergency)
               .filter(Emergency.patient_id == patient.id)
               .order_by(Emergency.created_at.desc()).limit(4).all())
    for case in cases:
        facility = db.get(Facility, case.facility_id) if case.facility_id else None
        place = facility.name if facility else "The facility"
        for dispatch in (db.query(Dispatch)
                           .filter(Dispatch.emergency_id == case.id).all()):
            driver = db.get(Driver, dispatch.driver_id)
            name = driver.name if driver else "A driver"
            sentence = {
                "accepted": "{} accepted and is on the way.",
                "declined": "{} cannot come, so the next driver is being rung.",
                "no_answer": "{} did not answer, so the next driver is being rung.",
                "cancelled": "{} answered after the trip was already taken.",
            }.get(dispatch.status)
            if sentence and dispatch.responded_at:
                add(dispatch.responded_at, "driver", sentence.format(name),
                    "driver")
        if case.facility_notified_at:
            add(case.facility_notified_at, "facility",
                "{} was told she is coming, so it is ready before she "
                "arrives.".format(place))
        if case.arrived_at:
            add(case.arrived_at, "facility",
                "{} arrived at {}.".format(first, place))

    items.sort(key=lambda item: (item["at"], item["_n"]), reverse=True)
    out = []
    for item in items[:MAX_TIMELINE]:
        row = {"at": item["at"], "kind": item["kind"], "text": item["text"],
               "slot": item["slot"]}
        # Only on the entries that are something she said aloud: what was
        # heard, what it means in English, and what was made of it.
        if item["voice"] is not None:
            row["voice"] = item["voice"]
        out.append(row)
    return out


def _quoted(text: Optional[str], most: int = 160) -> str:
    """Her words in quotation marks, as the end of a sentence: a full stop
    is added unless what she said already ends in one."""
    text = " ".join((text or "").split())
    if len(text) > most:
        text = text[:most - 1].rstrip() + "\u2026"
    return '"{}"{}'.format(text, "" if text[-1:] in ".!?\u2026" else ".")


def _spoken(entry: dict) -> str:
    """An answer she gave aloud during a call, as a sentence."""
    heard, english = entry.get("text"), entry.get("english")
    understood = entry.get("understood")
    if not heard:
        return ("She answered aloud and no words could be made out, so "
                "nothing was recorded and she is asked to press a key.")
    said = "She said: {}".format(_quoted(heard))
    if understood in ("yes", "no"):
        # A yes or a no is decided from her own word, against the word table.
        # The service's translation of one short word is often wrong ("ane",
        # a Twi yes, came back as "I don't know"), and printing it beside the
        # answer that was taken makes the right answer look like a mistake.
        return "{} Heard as: {}.".format(said, understood)
    if english and english.strip().lower() != heard.strip().lower():
        said += " In English: {}".format(_quoted(english))
    return ("{} Heard as: neither a yes nor a no, so nothing was recorded "
            "and she is asked to press a key.".format(said))


def _message(first: str, report: dict) -> str:
    """A message she left in her own words, as a sentence."""
    heard, english = report.get("heard"), report.get("english")
    if not heard:
        return ("{} left a spoken message that could not be transcribed. "
                "The recording went to her health worker to listen to."
                .format(first))
    said = "{} left a spoken message. She said: {}".format(
        first, _quoted(heard))
    labels = [s.get("label") or s.get("code") for s in report.get("signs") or []]
    if not english:
        if labels:
            # Her own words are read even when they cannot be translated.
            return ("{} It could not be translated. Heard in her own words "
                    "as: {}. The recording went to her health worker to "
                    "listen to.".format(said, ", ".join(labels)))
        return ("{} It could not be translated, so the recording went to her "
                "health worker to listen to.".format(said))
    if english.strip().lower() != heard.strip().lower():
        said += " In English: {}".format(_quoted(english))
    if labels:
        return "{} Heard as: {}.".format(said, ", ".join(labels))
    return ("{} Heard as: no danger sign. Her health worker is told all the "
            "same.".format(said))


def _owner(db, patient: Patient, phone: Optional[str]) -> str:
    """Whose number this is, as a viewer would say it."""
    number = numbers.normalise(phone)
    if not number:
        return "an unknown number"
    if number == patient.phone:
        return patient.name
    member = (db.query(CareCircleMember)
                .filter(CareCircleMember.patient_id == patient.id,
                        CareCircleMember.phone == number,
                        CareCircleMember.role.in_(["decision_maker",
                                                   "emergency"])).first())
    if member is not None:
        return "{} ({})".format(member.name,
                                (member.detail or "family").lower())
    worker = db.query(User).filter(User.phone == number).first()
    if worker is not None:
        return "{}, her health worker".format(worker.name) \
            if worker.role == "cho" else worker.name
    driver = db.query(Driver).filter(Driver.phone == number).first()
    if driver is not None:
        return "{}, the driver".format(driver.name)
    facility = db.query(Facility).filter(Facility.phone == number).first()
    if facility is not None:
        return facility.name
    return numbers.display(number)


def _said(prompt: str, pressed, name: str, is_driver: bool) -> Optional[str]:
    """One keypress, as what it meant."""
    if prompt == "answered":
        return "{} answered.".format(name)
    if is_driver:
        return None           # his answer is told by the dispatch, once
    if prompt == "consent":
        return ("She agreed to talk." if pressed == "1"
                else "She asked to be rung another time.")
    if prompt == "hotline_menu":
        return {"1": "She said this is an emergency.",
                "2": "She asked for transport."}.get(
                    pressed, "She pressed a key the menu does not use.")
    if prompt.startswith("danger_"):
        topic = _SIGNS.get(prompt[7:], prompt[7:].replace("_", " "))
        if pressed == "1":
            return "She said yes to {}.".format(topic)
        if pressed == "2":
            return "She said no to {}.".format(topic)
        if pressed is None:
            return "She gave no answer about {}, so it is asked again, " \
                   "not taken as a no.".format(topic)
        return "She pressed a wrong key about {}, so it is asked again, " \
               "not taken as a no.".format(topic)
    if prompt == "birth_plan":
        return {"1": "She said money, transport and a blood donor are arranged.",
                "2": "She said her birth plan is not ready yet."}.get(
                    pressed, "She gave no answer about her birth plan.")
    if prompt.startswith("diet_"):
        food = prompt[5:].replace("_", " ")
        return {"1": "She said yes to eating {} yesterday.".format(food),
                "2": "She said no to eating {} yesterday.".format(food)}.get(pressed)
    return None


def _ended(call: CallSession, hung_up, name: str) -> str:
    reason = (hung_up or {}).get("reason")
    if call.outcome == "dropped" or (hung_up and not call.outcome):
        # After she was put through to somebody: whether they picked up, as
        # the person running the stage said. The platform itself cannot hear
        # the far end of a dialled call, which is why her health worker is
        # asked to check either way. These read as their own sentences: "she
        # did not answer" is not what happened when it was the nurse who did
        # not pick up.
        answered = (hung_up or {}).get("answered")
        if answered is True:
            return "{} was put through and they spoke. The call has ended.".format(name)
        if answered is False:
            return ("Nobody picked up when {} was put through. "
                    "The call has ended.").format(name)
        return {"no_answer": "{} did not answer.",
                "declined": "{} declined the call.",
                "hung_up": "{} hung up."}.get(
                    reason, "The call to {} was cut off.").format(name)
    return {
        "completed": "The check-in call with {} ended.",
        "rescheduled": "The call ended. {} will be rung another time.",
        "no_input": "The call ended: {} pressed nothing.",
        "incomplete": "The call ended early: {}'s keys could not be read.",
        "accepted": "The call to {} ended: the trip is accepted.",
        "declined": "The call to {} ended: the trip is declined.",
        "nurse_unreachable": "The call with {} ended: no nurse could be reached.",
        "failed": "The call to {} could not be placed.",
    }.get(call.outcome, "The call with {} ended.").format(name)
