"""Offline synchronisation.

The contract is one line long: **the server de-duplicates on the client's event
id.** A worker on a failing link can push the same batch as many times as she
likes and the result is identical, which is what makes an unreliable network
survivable rather than merely annoying.
"""
import datetime as dt
import math
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .. import events as ev
from ..data.foods import REGION_ZONES, UNKNOWN_REGION
from ..db import get_db
from ..models import Event, Patient, User
from ..security import can_reach, current_user, reach_clause
from .. import phones

router = APIRouter(prefix="/api/sync", tags=["sync"])


# The most one queued event may carry. An enrolment or a visit is a few
# hundred bytes; this is generous, and it is a ceiling where there was none --
# the payload is stored as it arrives.
MAX_EVENT_PAYLOAD = 16 * 1024


class EventIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=64)
    patient_id: Optional[str] = Field(default=None, max_length=64)
    event_type: str = Field(min_length=1, max_length=60)
    payload: Dict[str, Any] = {}
    occurred_at: dt.datetime
    recorded_at: Optional[dt.datetime] = None
    device_id: str = Field(default="web", max_length=64)
    seq: int = 0

    @field_validator("payload")
    @classmethod
    def _of_a_sane_size(cls, payload):
        import json
        try:
            size = len(json.dumps(payload, default=str))
        except (TypeError, ValueError):
            raise ValueError("An event's details must be plain data.")
        if size > MAX_EVENT_PAYLOAD:
            raise ValueError("An event's details are at most 16 kB.")
        return payload


class PushIn(BaseModel):
    events: List[EventIn]


def _materialise_enrolment(db: Session, item, user: User) -> Optional[str]:
    """Turn a queued offline enrolment into an actual patient.

    Without this the CHO was told "queued on this device and will sync", the
    badge cleared, the event was stored with no patient_id, and the woman never
    existed. Losing a whole household while reporting success is the worst
    failure this system could have, so it is handled explicitly.
    """
    import datetime as dt2

    from .. import services

    prior = db.get(Event, item.event_id)
    if prior is not None and prior.patient_id:
        return prior.patient_id

    body = item.payload or {}
    phone = (body.get("phone") or "").strip()
    name = (body.get("name") or "").strip()
    if not phone or not name:
        return None

    existing = (db.query(Patient)
                  .filter(Patient.phone == phones.normalise(phone),
                          Patient.status == "active").first())
    if existing is not None:
        return existing.id

    edd = body.get("edd")
    if isinstance(edd, str) and edd:
        try:
            edd = dt2.date.fromisoformat(edd[:10])
        except ValueError:
            edd = None
    else:
        edd = None

    patient = Patient(
        name=name, phone=phone,
        secondary_phone=body.get("secondary_phone") or None,
        language=body.get("language") or "dagbani",
        community=body.get("community") or (user.community or "Unknown"),
        # Not "Northern". A queued enrolment is a household that cannot be
        # asked again, so one without a usable region is kept -- but as
        # Unknown, which gets only nationally available foods and no seasonal
        # shift, rather than as a northern household it may not be.
        region=(body.get("region") if body.get("region") in REGION_ZONES
                else UNKNOWN_REGION),
        edd=edd,
        affordability=body.get("affordability") or "low",
        taboos=body.get("taboos") or [],
        minutes_to_facility=body.get("minutes_to_facility"),
        road_condition=body.get("road_condition") or "fair",
        consent=bool(body.get("consent")),
        consent_at=dt2.datetime.utcnow() if body.get("consent") else None,
        assigned_cho_id=user.id, facility_id=user.facility_id)
    db.add(patient)
    db.flush()
    # Enrolled when the worker filled the form in, not when this batch got
    # through: a contact that fell due in between was hers to have.
    services.build_contact_schedule(db, patient, enrolled=item.occurred_at)
    return patient.id


def _malformed(payload: dict) -> List[str]:
    """Fields the fold would choke on, named for the device to show.

    The log is append-only, so a value the fold cannot read is not a bad row to
    be cleaned up later: it breaks every later fold of that woman's record,
    including the one that would raise her next danger sign.
    """
    bad = []
    for key in ("signs", "denied", "unanswered"):
        if key in payload and not (isinstance(payload[key], list) and all(
                isinstance(x, str) for x in payload[key])):
            bad.append(key)
    # The diet recall: the fold takes len() of these and compares the score.
    for key in ("unknown", "missing"):
        if payload.get(key) is not None and not isinstance(payload[key], list):
            bad.append(key)
    for key in ("muac_mother", "muac_child", "value_cm", "score"):
        value = payload.get(key)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, (int, float))
                                  or not math.isfinite(value)):
            bad.append(key)
    return bad


def _red_codes(db: Session, patient_id: str) -> set:
    """Her RED reasons as the log stands now (AMBER ones left out)."""
    from ..engines.risk import RED, classify
    verdict = classify(ev.fold(db, patient_id), db.get(Patient, patient_id))
    return {r.code for r in verdict.reasons if r.severity == RED}


def _reported(event_type: str, payload: dict) -> set:
    """Clinical findings this event itself reports: a danger sign said yes to,
    or an arm measured below the engine's thresholds. Whether they still stand
    is for the fold to say."""
    from ..engines import risk
    codes = {"sign." + s for s in payload.get("signs") or []}
    if event_type == "visit_recorded":
        mother, child = payload.get("muac_mother"), payload.get("muac_child")
    elif event_type == ev.MUAC:
        value = payload.get("value_cm")
        mother = value if payload.get("subject") == "mother" else None
        child = value if payload.get("subject") == "child" else None
    else:
        mother = child = None
    if mother is not None and mother < risk.MOTHER_MUAC_UNDERNUTRITION:
        codes.add("muac.mother_low")
    if child is not None and child < risk.CHILD_MUAC_SEVERE:
        codes.add("muac.child_severe")
    elif child is not None and child < risk.CHILD_MUAC_MODERATE:
        codes.add("muac.child_moderate")
    return codes


def _last_closed(db: Session, patient_id: str):
    """When her most recent emergency was closed or cancelled, if ever."""
    from sqlalchemy import func
    from ..models import Emergency
    return (db.query(func.max(Emergency.closed_at))
              .filter(Emergency.patient_id == patient_id).scalar())


def _expand_visit(db: Session, item, patient_id: str, user: User) -> None:
    body = item.payload or {}
    when = item.occurred_at
    base = item.event_id

    def child(suffix: str, event_type: str, payload: dict) -> None:
        ev.append(db, patient_id=patient_id, actor_id=user.id,
                  event_type=event_type, payload=payload,
                  event_id="{}:{}".format(base, suffix),   # still idempotent
                  occurred_at=when, recorded_at=item.recorded_at or when,
                  device_id=item.device_id, seq=item.seq)

    if body.get("signs") or body.get("denied"):
        child("signs", ev.DANGER_SIGNS,
              {"signs": body.get("signs", []), "denied": body.get("denied", []),
               "source": "visit"})
    if body.get("muac_mother") is not None:
        child("muacm", ev.MUAC,
              {"subject": "mother", "value_cm": body["muac_mother"]})
    if body.get("muac_child") is not None:
        child("muacc", ev.MUAC,
              {"subject": "child", "value_cm": body["muac_child"]})
    if body.get("ifa_adherent") is not None:
        child("ifa", ev.IFA, {"adherent": body["ifa_adherent"]})


# Facts only the server can establish. A device pushing "referral_outcome:
# care_received" cleared a woman's danger signs while her emergency still sat
# unconfirmed; "emergency_raised" marked her RED with no emergency to close.
# A delivery is not on this list: it is something a worker reports, and sync
# is the only way to record one.
#
# A voice message is on it. What she said, and what was heard in it, is what
# her health worker reads before confirming or cancelling an emergency: a
# device that could write one could put words in her mouth.
SERVER_ONLY = {ev.CALL_ATTEMPTED, ev.CALL_COMPLETED, ev.EMERGENCY_RAISED,
               ev.EMERGENCY_VALIDATED, ev.REFERRAL_OUTCOME, ev.NURSE_ROUTED,
               ev.TRANSPORT_REQUESTED, ev.RED_CLOSED, ev.VOICE_REPORT}


@router.post("/push")
def push(body: PushIn, db: Session = Depends(get_db),
         user: User = Depends(current_user)):
    accepted, duplicates, touched, rejected = 0, 0, set(), []
    red_before, reported, closed = {}, {}, {}
    for item in body.events:
        patient_id = item.patient_id

        if item.event_type in SERVER_ONLY:
            rejected.append({"event_id": item.event_id,
                             "reason": "recorded by the server, not a device"})
            continue

        if item.event_type == "enrolment" and not patient_id:
            patient_id = _materialise_enrolment(db, item, user)
            if patient_id is None:
                rejected.append({"event_id": item.event_id,
                                 "reason": "enrolment missing name or phone"})
                continue

        # An event for a patient who does not exist used to create a stray
        # PatientState row, inflating every metric denominator. One outside
        # this worker's reach is answered the same way, so the reply does not
        # say whether she exists.
        target = db.get(Patient, patient_id) if patient_id else None
        if patient_id and (target is None or not can_reach(target, user)):
            rejected.append({"event_id": item.event_id,
                             "reason": "unknown patient"})
            continue

        # A string where a list belongs used to be accepted and then iterated
        # character by character, silently discarding the danger sign and
        # leaving the patient green. Checked BEFORE a visit is expanded: the
        # check used to run after, so a rejected visit had already written its
        # child events, and a null list among them made every later fold of
        # her record raise.
        payload = item.payload or {}
        malformed = _malformed(payload)
        if malformed:
            rejected.append({"event_id": item.event_id,
                             "reason": "malformed " + ", ".join(malformed)})
            continue

        # A visit queued offline carries the whole form. Expanding it here into
        # the same events the online path writes is what stops the arm
        # measurement, the iron answer and the note from being silently dropped
        # while the CHO is told her visit was saved.
        if patient_id and patient_id not in red_before:
            red_before[patient_id] = _red_codes(db, patient_id)
            closed[patient_id] = _last_closed(db, patient_id)

        if item.event_type == "visit_recorded" and patient_id:
            _expand_visit(db, item, patient_id, user)

        existed = db.get(Event, item.event_id) is not None
        ev.append(db, patient_id=patient_id, actor_id=user.id,
                  event_type=item.event_type, payload=item.payload,
                  event_id=item.event_id, occurred_at=item.occurred_at,
                  recorded_at=item.recorded_at or item.occurred_at,
                  device_id=item.device_id, seq=item.seq)
        if existed:
            duplicates += 1
        else:
            accepted += 1
            # A report made before her last case was closed was part of what
            # a person has already dealt with, however late it arrives.
            #
            # Before, strictly. A report stamped with the very instant the
            # case closed is not an old one, and on a clock that ticks every
            # millisecond or so -- Windows, and some containers -- "the same
            # instant" is what a report made straight after the close looks
            # like. Dropping those lost real reports at random.
            stored = db.get(Event, item.event_id) if patient_id else None
            if stored is not None and (closed[patient_id] is None
                                       or stored.occurred_at >= closed[patient_id]):
                reported.setdefault(patient_id, set()).update(
                    _reported(item.event_type, payload))
        if patient_id:
            touched.add(patient_id)

    # Re-fold once per patient, not once per event: a late batch lands in the
    # right place in history and the projection is rebuilt from the whole log.
    #
    # And a synced RED opens an emergency, exactly as the online visit does.
    # Without this a danger sign recorded with no signal -- the case offline
    # sync exists for -- turned her RED with nothing to confirm, no SMS to her
    # health worker and no driver, until some later contact re-raised it.
    #
    # Only for something this push reports: a RED reason she did not have
    # before, or a finding reported again in a new event, since her last case
    # closed, that makes her RED now -- a RED sign itself, or any clinical
    # finding when distance makes it RED. Not for a note, an AMBER finding,
    # an old report arriving late, or a retried batch: each of those reopened
    # a false alarm a worker had cancelled and texted her worker.
    from .. import services
    for patient_id in touched:
        state = ev.refresh_state(db, patient_id)
        if state is None or state.risk_level != "red" or state.red_open:
            continue
        red_now = _red_codes(db, patient_id)
        new = reported.get(patient_id, set())
        clinical_now = {c for c in (state.reason_codes or [])
                        if c.startswith(("sign.", "muac."))}
        if (red_now - red_before.get(patient_id, set())
                or red_now & new
                or ("access.remote" in red_now and new & clinical_now)):
            services.raise_emergency(db, db.get(Patient, patient_id),
                                     state.reason_codes or [], source="visit")
    db.commit()
    return {"accepted": accepted, "duplicates": duplicates,
            "rejected": rejected, "patients_refolded": len(touched)}


@router.get("/pull")
def pull(since: Optional[dt.datetime] = None, limit: int = 500,
         db: Session = Depends(get_db), user: User = Depends(current_user)):
    # Her own caseload only. This returned the whole log -- every household's
    # danger signs, care-circle phone numbers and queued enrolment forms -- to
    # any account, while the record endpoint refused the same data one at a time.
    limit = max(1, min(limit, 1000))
    query = (db.query(Event).join(Patient, Event.patient_id == Patient.id)
               .filter(reach_clause(user)))
    if since:
        query = query.filter(Event.server_received_at > since)
    rows = query.order_by(Event.server_received_at.asc()).limit(limit).all()
    return {"events": [{"event_id": e.event_id, "patient_id": e.patient_id,
                        "event_type": e.event_type, "payload": e.payload,
                        "occurred_at": e.occurred_at,
                        "recorded_at": e.recorded_at,
                        "server_received_at": e.server_received_at,
                        "device_id": e.device_id, "seq": e.seq} for e in rows],
            "count": len(rows),
            "cursor": rows[-1].server_received_at if rows else since}
