"""Emergencies: validation, dispatch, and the outcome that closes the loop."""
import datetime as dt
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..models import Dispatch, Driver, Emergency, Patient, User
from ..security import current_user, patient_in_reach

router = APIRouter(prefix="/api/emergencies", tags=["emergencies"])


@router.get("")
def list_emergencies(db: Session = Depends(get_db),
                     user: User = Depends(current_user),
                     open_only: bool = True):
    # The same rule as patient_in_reach, not a narrower one. Filtering on
    # facility alone hid REDs for the worker's OWN assigned patients whenever
    # the patient sat at another facility (a referral) or at none -- so a case
    # she is responsible for never appeared on the list she works from, while
    # being perfectly openable by its URL.
    query = (db.query(Emergency).outerjoin(Patient, Emergency.patient_id == Patient.id)
               .filter(or_(Patient.assigned_cho_id == user.id,
                           Patient.facility_id == user.facility_id
                           if user.facility_id else False,
                           Patient.assigned_cho_id.is_(None)
                           & Patient.facility_id.is_(None))))
    if open_only:
        query = query.filter(Emergency.status.notin_(["closed", "cancelled"]))
    return [_view(db, e) for e in query.order_by(Emergency.created_at.desc()).all()]


def _reachable(db, emergency_id: str, user: User) -> Emergency:
    """The emergency, if this worker has any business with it.

    Locking /api/circle was not enough: this endpoint reads the same care
    circle through _payer, and /validate fires the family SMS that was
    deliberately moved behind a clinician. An outsider could therefore read a
    household's family names and numbers, and put "she needs to go to the
    health centre now" on their handsets, without ever touching the endpoint
    that was secured.
    """
    emergency = db.get(Emergency, emergency_id)
    if not emergency:
        raise HTTPException(404, "No such emergency")
    patient_in_reach(db, emergency.patient_id, user)
    return emergency


@router.get("/{emergency_id}")
def get_emergency(emergency_id: str, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    return _view(db, _reachable(db, emergency_id, user))


@router.post("/{emergency_id}/validate")
def validate(emergency_id: str, db: Session = Depends(get_db),
             user: User = Depends(current_user)):
    """The human gate. Dispatch begins only after a person confirms."""
    emergency = _reachable(db, emergency_id, user)
    # Idempotent: a second tap on a slow link returns the same state rather
    # than dispatching a second vehicle.
    if emergency.status != "pending_validation":
        return _view(db, emergency)
    # Only the request that actually confirmed it rings a driver. The loser of
    # two simultaneous confirms used to ring a second one.
    if services.validate_emergency(db, emergency, user) is not None:
        services.offer_next_driver(db, emergency)
    db.commit()
    return _view(db, emergency)


class OutcomeIn(BaseModel):
    # care_received | not_reached | refused | other
    outcome: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)


@router.post("/{emergency_id}/outcome")
def record_outcome(emergency_id: str, body: OutcomeIn,
                   db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """Proof of care, not just advice. This is the only thing that clears a RED."""
    emergency = _reachable(db, emergency_id, user)

    # A brand-new RED could be retired with two taps, before anyone confirmed
    # it, before a driver was called, before the family was told -- and the
    # patient screen showed the form for every status except closed, so the
    # button was right there. An outcome is a record of what happened, and
    # nothing has happened yet on a case awaiting confirmation.
    if emergency.status == "pending_validation":
        raise HTTPException(
            409, "Confirm this emergency first. There is no outcome to record "
                 "until something has been done about it.")
    if emergency.status in ("closed", "cancelled"):
        # Recording twice silently overwrote the first answer.
        raise HTTPException(409, "This case is already closed.")

    services.close_emergency(db, emergency, user, body.outcome, body.note)
    db.commit()
    return _view(db, emergency)


class CancelIn(BaseModel):
    reason: str = Field(default="", max_length=200)


@router.post("/{emergency_id}/cancel")
def cancel(emergency_id: str, body: CancelIn, db: Session = Depends(get_db),
           user: User = Depends(current_user)):
    """Dismiss a case nobody has acted on yet. A mis-pressed key, mostly.

    Refusing /outcome on an unconfirmed emergency was right -- there is no
    outcome before anything is done -- but it left no exit at all. The only way
    out was to CONFIRM the false alarm, which texts the family the one message
    this codebase calls unretractable and rings a driver, purely to earn the
    right to write "false alarm" afterwards. Meanwhile the open case forced her
    to RED and swallowed any repeat of the same danger sign.

    Only before confirmation. Once a human has acted, the case has a history
    and is closed with an outcome instead.
    """
    emergency = _reachable(db, emergency_id, user)
    if emergency.status != "pending_validation":
        raise HTTPException(
            409, "This emergency has already been confirmed. Record what "
                 "happened instead of cancelling it.")

    emergency.status = "cancelled"
    emergency.outcome = "cancelled"
    emergency.outcome_note = (body.reason or "").strip()[:200]
    emergency.closed_at = dt.datetime.utcnow()
    services.ev.record(db, patient_id=emergency.patient_id, actor_id=user.id,
                       event_type=services.ev.RED_CLOSED,
                       payload={"emergency_id": emergency.id,
                                "outcome": "cancelled",
                                "note": emergency.outcome_note})
    services.ev.refresh_state(db, emergency.patient_id)
    db.commit()
    return _view(db, emergency)


class LocationIn(BaseModel):
    note: str = Field(max_length=200)


@router.post("/dispatches/{dispatch_id}/location")
def log_location(dispatch_id: str, body: LocationIn,
                 db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    dispatch = db.get(Dispatch, dispatch_id)
    if not dispatch:
        raise HTTPException(404, "No such dispatch")
    # Reached through its emergency, so the same scoping applies.
    _reachable(db, dispatch.emergency_id, user)
    services.log_driver_location(db, dispatch, body.note)
    db.commit()
    return {"ok": True, "location_note": dispatch.location_note,
            "at": dispatch.location_at}


@router.post("/dispatches/{dispatch_id}/respond")
def respond(dispatch_id: str, accepted: bool, db: Session = Depends(get_db),
            user: User = Depends(current_user)):
    """Manual override, for when the CHO reaches a driver another way."""
    dispatch = db.get(Dispatch, dispatch_id)
    if not dispatch:
        raise HTTPException(404, "No such dispatch")
    _reachable(db, dispatch.emergency_id, user)
    services.driver_responded(db, dispatch, accepted)
    db.commit()
    return {"ok": True, "status": dispatch.status}


@router.post("/{emergency_id}/next-driver")
def next_driver(emergency_id: str, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    emergency = _reachable(db, emergency_id, user)
    dispatch = services.offer_next_driver(db, emergency)
    db.commit()
    return {"ok": dispatch is not None,
            "status": emergency.status,
            "note": ("Queue exhausted — the CHO has been alerted to assign "
                     "manually." if dispatch is None else "Driver called.")}


def _payer(db: Session, patient_id: str):
    """Who settles the bill, surfaced where the decision is made.

    This role was collected at enrolment and then read by nothing. Money is the
    third delay -- a woman can be detected, confirmed, driven to the facility
    and still not treated -- and "is she insured, and who is bringing the money"
    is the question the facility asks on arrival. Answering it before she
    arrives is most of what this field was for.
    """
    from ..models import CareCircleMember

    row = (db.query(CareCircleMember)
             .filter(CareCircleMember.patient_id == patient_id,
                     CareCircleMember.role == "payer").first())
    if row is None:
        return {"known": False,
                "note": "No one is recorded as paying. Ask before she travels."}
    return {"known": True, "name": row.name, "phone": row.phone,
            "nhis": row.detail, "confirmed": bool(row.confirmed),
            "note": None if row.detail else
                    "No NHIS number recorded — she may be asked to pay cash."}


def voice_of(db: Session, emergency: Emergency) -> dict:
    """What she said aloud, when this emergency came from a spoken message.

    A keypad emergency rests on a key she pressed. This one rests on what a
    recogniser wrote and a rule matched, so the worker asked to confirm it is
    shown all of it -- her words, the English, the phrase that matched -- and
    given the recording, which is the only part that is certainly hers.

    `voice` is the latest such message, or None; `voice_reports` is all of
    them, newest first, for a case she spoke about more than once.
    """
    from .. import voice_reports

    reports = voice_reports.for_emergency(db, emergency)
    return {"voice": reports[0] if reports else None,
            "voice_reports": reports}


def spoken_messages(db: Session, patient_id: str) -> list:
    """Every message she has left in her own words, newest first: the ones
    that raised an emergency and the ones in which nothing was recognised."""
    from .. import voice_reports

    return voice_reports.for_patient(db, patient_id)


def _view(db: Session, emergency: Emergency):
    patient = db.get(Patient, emergency.patient_id)
    return {
        **voice_of(db, emergency),
        "id": emergency.id, "status": emergency.status,
        "reasons": emergency.reason_codes or [], "source": emergency.source,
        "created_at": emergency.created_at,
        "validated_at": emergency.validated_at,
        "facility_notified_at": emergency.facility_notified_at,
        "outcome": emergency.outcome, "outcome_note": emergency.outcome_note,
        "alert_failed": bool(emergency.alert_failed),
        "alert_error": emergency.alert_error,
        "patient": {"id": patient.id, "name": patient.name,
                    "phone": patient.phone, "community": patient.community,
                    "language": patient.language} if patient else None,
        "payer": _payer(db, emergency.patient_id),
        "dispatches": dispatch_rows(emergency),
        "queue_remaining": remaining_queue(db, emergency, patient),
    }


def dispatch_rows(emergency: Emergency):
    """Who has been rung, in the order they were rung."""
    return [{
        "id": d.id, "status": d.status, "position": d.position,
        "offered_at": d.offered_at, "responded_at": d.responded_at,
        "location_note": d.location_note, "location_at": d.location_at,
        "driver": {"id": d.driver.id, "name": d.driver.name,
                   "phone": d.driver.phone, "community": d.driver.community,
                   "vehicle": d.driver.vehicle_type} if d.driver else None}
        for d in sorted(emergency.dispatches, key=lambda x: x.position or 0)]


def remaining_queue(db: Session, emergency: Emergency, patient):
    """Who has not been tried yet, in the order they would be.

    Without this the screen showed two declines and stopped, which reads as
    "that was everyone" -- and that is the reading a worker acts on. Whether
    there are two more men to ring or nobody left decides whether she waits or
    starts arranging a vehicle herself, and it was the one thing the cascade
    knew and never said out loud.
    """
    if patient is None or emergency.status in ("closed", "cancelled", "arrived"):
        return []
    # By handset, matching the cascade's own dedupe: two rows can carry one
    # number, and listing a man as "still to try" when he has already declined
    # is worse than not listing him at all.
    tried = {driver.phone for driver in
             (db.get(Driver, d.driver_id) for d in emergency.dispatches)
             if driver is not None}
    out = []
    for driver in services.rank_drivers(db, patient):
        if driver.phone in tried:
            continue
        tried.add(driver.phone)
        out.append({"id": driver.id, "name": driver.name,
                    "phone": driver.phone, "community": driver.community,
                    "vehicle": driver.vehicle_type})
    return out
