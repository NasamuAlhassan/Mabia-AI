"""Emergency, transport and nurse routing.

The rule that governs this file: **no call is permitted to end without a health
worker being informed.** Routing a woman in a possible obstetric emergency to a
phone that rings out creates a duty of care, so every path -- driver queue
exhausted, no nurse on the roster, nobody picking up -- terminates in an alert
to her CHO and a RED on her record.
"""
import datetime as dt
from typing import List, Optional

from sqlalchemy.orm import Session

from . import events as ev
from . import prompts
from .engines.risk import labels_for
from .models import (CallSession, Dispatch, Driver, Emergency, Facility,
                     NurseShift, Patient, PatientState, User)
from .telephony import service as tel


# --------------------------------------------------------------- emergencies


def _failed(message) -> bool:
    """Whether an SMS we tried to send did not go.

    send_sms returns the Message ROW, whose field is `status`. The first
    attempt at this guard tested `getattr(message, "ok", True)` -- an attribute
    the row does not have -- so it was always True and the whole failure branch
    was unreachable. The test guarding it stubbed a fake object carrying `ok`,
    a shape the real function never returns, so it passed against dead code.
    Every alert-failure surface in this file depended on that branch.
    """
    return getattr(message, "status", None) == "failed"


def raise_emergency(db: Session, patient: Patient, reason_codes: List[str],
                    source: str = "ivr") -> Emergency:
    """Create an emergency and push an SMS to the CHO.

    SMS, not USSD: a USSD session can only be started by the person holding the
    handset, so it cannot be used to alert anyone. SMS pushes; USSD pulls.
    """
    open_already = (db.query(Emergency)
                      .filter(Emergency.patient_id == patient.id,
                              Emergency.status.notin_(["closed", "cancelled"]))
                      .first())
    if open_already:
        # She already has an emergency open -- but she has just reported
        # something new. Returning silently here meant a woman who reported
        # bleeding on a follow-up call generated no alert at all, because an
        # open RED forces every later classification to RED. Merge the new
        # reasons in and tell the CHO what changed.
        known = set(open_already.reason_codes or [])
        fresh = [c for c in reason_codes if c not in known and c != "emergency.open"]
        if fresh:
            open_already.reason_codes = list(known | set(fresh))
            db.flush()
            ev.record(db, patient_id=patient.id, actor_id="system",
                      event_type=ev.EMERGENCY_RAISED,
                      payload={"emergency_id": open_already.id,
                               "reasons": fresh, "escalation": True})
            # A woman reporting bleeding on top of an open case is the
            # highest-acuity event this system handles, and this was the one
            # branch with neither a failure check nor a fallback when no worker
            # is assigned. The fresh-RED branch below has both.
            body = "WORSE: {}, {}. Now also {}.".format(
                patient.name, patient.community, labels_for(fresh))
            cho = (db.get(User, patient.assigned_cho_id)
                   if patient.assigned_cho_id else None)
            if cho is None:
                _alert_any_cho(db, body, patient_id=patient.id)
                open_already.alert_failed = True
                open_already.alert_error = (
                    "No health worker is assigned to this patient.")
            else:
                sent = tel.send_sms(db, cho.phone, body, kind="red_alert",
                                    patient_id=patient.id)
                if _failed(sent):
                    open_already.alert_failed = True
                    open_already.alert_error = (sent.error or "")[:200]
            db.flush()
        return open_already

    emergency = Emergency(patient_id=patient.id, reason_codes=reason_codes,
                          source=source, facility_id=patient.facility_id)
    db.add(emergency)
    db.flush()

    ev.record(db, patient_id=patient.id, actor_id="system",
              event_type=ev.EMERGENCY_RAISED,
              payload={"emergency_id": emergency.id, "reasons": reason_codes,
                       "source": source})

    reason_text = labels_for(reason_codes) or "danger signs"
    body = "RED: {}, {}. {}. Open Mabia to confirm.".format(
        patient.name, patient.community, reason_text)
    cho = db.get(User, patient.assigned_cho_id) if patient.assigned_cho_id else None
    if cho is None:
        # No assigned worker, or her account is gone. _alert_cho already falls
        # back to any worker on duty; the RED path -- the one that matters most
        # -- had no else at all, so a danger sign for an unassigned household
        # reached nobody and the emergency sat waiting for a confirmation
        # nobody had been asked for.
        _alert_any_cho(db, body, patient_id=patient.id)
        emergency.alert_failed = True
        emergency.alert_error = "No health worker is assigned to this patient."
    if cho:
        sent = tel.send_sms(db, cho.phone, body, kind="red_alert",
                            patient_id=patient.id)
        # Nobody looked at this result. A provider that refuses -- no key, a
        # rotated key, quota exhausted, an account not enabled for live SMS --
        # produced an emergency that read everywhere as though the health
        # worker had been told, waiting for a confirmation she was never asked
        # for. This file opens by saying no call may end without a health
        # worker being informed; that rule needs to know when it failed.
        if _failed(sent):
            emergency.alert_failed = True
            emergency.alert_error = (sent.error or "")[:200]
            ev.record(db, patient_id=patient.id, actor_id="system",
                      event_type=ev.CALL_ATTEMPTED,
                      payload={"outcome": "alert_failed",
                               "channel": "sms", "to": cho.phone,
                               "error": emergency.alert_error,
                               "emergency_id": emergency.id})

    # The family is NOT told yet. validate_emergency is documented as the
    # human-in-the-loop gate, and that was true of transport and untrue of the
    # people whose reaction matters most: a mis-pressed 1 on the bleeding
    # question sent her husband "Amina needs to go to the health centre now"
    # with no clinician anywhere in the loop. A household that is alarmed twice
    # for nothing stops responding to the third message, which is the one that
    # counts. The health worker is told immediately, because judging this is her
    # job; the family is told the moment she confirms.
    return emergency


def alert_care_circle(db: Session, patient: Patient, reason_text: str,
                      emergency: Optional[Emergency] = None) -> int:
    """Tell the people who actually determine whether she leaves the compound.

    Alerting only the health worker assumes the woman decides for herself and
    that her phone is hers. In much of Northern Ghana neither is reliably true:
    a husband or a mother-in-law often holds the decision, and the handset is
    frequently his. A message that reaches the CHO and nobody else can still end
    with her sitting at home.

    The decision-maker is told plainly and without diagnosis -- that is not ours
    to give over SMS to a third party -- and the message says what to do rather
    than what is wrong.

    Called once, when the emergency opens. A later worsening re-alerts the
    health worker but deliberately not the family: a husband who receives a
    fresh alarming message every time a symptom is updated stops reading them,
    and the one that matters arrives among the ones that did not.
    """
    from .models import CareCircleMember

    members = (db.query(CareCircleMember)
                 .filter(CareCircleMember.patient_id == patient.id,
                         CareCircleMember.role.in_(["decision_maker", "emergency"]))
                 .all())
    sent, refused = 0, []
    for member in members:
        if not member.phone:
            continue
        message = tel.send_sms(
            db, member.phone,
            "Mabia: {} needs to go to the health centre now. A health worker "
            "has been told and transport is being arranged.".format(patient.name),
            kind="circle_alert", patient_id=patient.id)
        if _failed(message):
            refused.append(member.role.replace("_", " "))
        else:
            sent += 1

    # The family is the mechanism for the first delay, and a refused message to
    # them looked identical to a delivered one. If the worker is not told, she
    # believes the household has been reached and it has not.
    if refused and emergency is not None:
        emergency.alert_failed = True
        note = "Could not text: {}.".format(", ".join(refused))
        emergency.alert_error = ((emergency.alert_error or "") + " " + note).strip()[:200]
        db.flush()
    return sent


def validate_emergency(db: Session, emergency: Emergency,
                       user: User) -> Optional[Emergency]:
    """The human-in-the-loop gate. Nothing leaves this building before it.

    That now includes the family. Alerting them on an unreviewed keypress meant
    the one part of the system that cannot be retracted -- a message already on
    a husband's handset -- was the only part with no clinician in front of it.
    """
    # Idempotent here, not only in the HTTP handler. This is the function the
    # docstring calls the gate, and calling it twice sent the family a second
    # "she needs to go to the health centre now" -- the guard lived one layer
    # up, so anything else calling the gate directly bypassed it.
    if emergency.validated_at is not None:
        return emergency

    # Claimed in the database, not decided from this request's copy of the
    # row. Two confirms a fraction of a second apart -- a double tap on a slow
    # link, or two workers -- both read "unconfirmed" and both texted the
    # family and rang a driver. The conditional UPDATE lets exactly one win.
    now = dt.datetime.utcnow()
    claimed = (db.query(Emergency)
                 .filter(Emergency.id == emergency.id,
                         Emergency.validated_at.is_(None))
                 .update({"status": "validated", "validated_by": user.id,
                          "validated_at": now}, synchronize_session=False))
    db.refresh(emergency)
    if not claimed:
        return None     # another request confirmed it first; it does the rest
    ev.record(db, patient_id=emergency.patient_id, actor_id=user.id,
              event_type=ev.EMERGENCY_VALIDATED,
              payload={"emergency_id": emergency.id})

    patient = db.get(Patient, emergency.patient_id)
    if patient is not None:
        alert_care_circle(db, patient,
                          labels_for(emergency.reason_codes or []) or "danger signs",
                          emergency=emergency)
    return emergency


def close_emergency(db: Session, emergency: Emergency, user: User,
                    outcome: str, note: str = "") -> Emergency:
    """The only thing that clears an open RED.

    This is the differentiator: the loop stays open until a human records
    whether care was actually received, not merely whether a referral was made.
    """
    emergency.status = "closed"
    emergency.outcome = outcome
    emergency.outcome_note = note
    emergency.closed_by = user.id
    emergency.closed_at = dt.datetime.utcnow()
    db.flush()
    ev.record(db, patient_id=emergency.patient_id, actor_id=user.id,
              event_type=ev.REFERRAL_OUTCOME,
              payload={"emergency_id": emergency.id, "outcome": outcome,
                       "note": note})
    return emergency


# --------------------------------------------------------------- transport


def rank_drivers(db: Session, patient: Patient) -> List[Driver]:
    """Ranked by community, not matched by coordinates.

    Riders in villages are on feature phones; there is no live position to
    match on, and pretending otherwise would be a demo that cannot survive
    contact with a real road. Her own community comes first -- but it orders
    the queue rather than limiting it, because a queue that excludes the next
    village stops with a vehicle unasked.
    """
    from .models import CareCircleMember

    # Everyone available, ranked. Her own community first, but not exclusively:
    # the list used to be filtered to her village and only widened when that
    # village had NO drivers at all -- never when they had all declined. So the
    # cascade could stop with "no driver accepted, assign transport manually"
    # while a vehicle sat unasked one village over. It also meant a man she
    # named herself was skipped if he happened to be registered under a
    # neighbouring community, which is common: drivers register where they
    # live, and she names who she trusts.
    drivers = db.query(Driver).filter(Driver.available.is_(True)).all()

    # A driver she has already agreed with beats the best-ranked stranger.
    named = (db.query(CareCircleMember)
               .filter(CareCircleMember.patient_id == patient.id,
                       CareCircleMember.role == "driver").first())

    # The preference has to live IN the sort key. A pre-sort followed by a
    # second sorted() on different keys silently discarded it, so the man she
    # named and trusts was ranked as a stranger by response rate.
    named_phone = named.phone if named and named.phone else None
    vehicle_rank = {"ambulance": 0, "car": 1, "motorking": 2, "motorbike": 3}
    return sorted(drivers, key=lambda d: (
        0 if named_phone and d.phone == named_phone else 1,
        0 if d.community == patient.community else 1,
        vehicle_rank.get(d.vehicle_type, 4),
        -d.response_rate,
        d.name))


DIRECT_DIAL_DEPTH = 3


def direct_transport(db: Session, patient: Patient) -> List[str]:
    """The numbers to put her straight through to, in order.

    This is the other half of Delay 2, and the half nothing in the product used
    to do. The cascade rings drivers on the platform's initiative, after a
    health worker has confirmed a case -- which is right, because that is the
    platform telling a man to leave his house at two in the morning on its own
    judgement.

    A woman asking to be connected is not that. She is making a call she could
    make herself, and the only reason she cannot is that it is two in the
    morning and his number is written on a wall at home. So this decides
    nothing: no dispatch is recorded, no cascade starts, nobody's family is
    messaged. It hands her a line.

    Ranked by the same function the cascade uses -- the man she named first,
    then her own community -- so the voice path and the screen never disagree
    about who her driver is.

    Three deep. The provider rings them in order within the one call, and a
    fourth means she has been listening to a ringing tone for well over a
    minute with something wrong; at that point a nurse is the better answer
    than a fourth motorbike.
    """
    seen, numbers = set(), []
    for driver in rank_drivers(db, patient):
        # By handset, not by row: two rows can carry one number -- a household
        # naming a man already on the roster under a different spelling -- and
        # a sequential dial down a list with a repeat in it burns one of the
        # three attempts ringing a phone that is already ringing.
        if not driver.phone or driver.phone in seen:
            continue
        seen.add(driver.phone)
        numbers.append(driver.phone)
        if len(numbers) >= DIRECT_DIAL_DEPTH:
            break
    return numbers


def transport_requested(db: Session, patient: Patient,
                        numbers: List[str]) -> None:
    """Record it, and tell a person.

    A woman ringing at night to ask for a vehicle is a clinical signal whether
    or not the ride works out, and she may well not ring anyone again once she
    is in it. So her health worker hears about it now, rather than from the
    facility tomorrow.
    """
    first = (db.query(Driver).filter(Driver.phone == numbers[0]).first()
             if numbers else None)
    ev.append(db, patient_id=patient.id, actor_id="system",
              event_type=ev.TRANSPORT_REQUESTED,
              payload={"numbers": numbers,
                       "driver": first.name if first else None,
                       "community": patient.community})
    if numbers:
        _alert_cho(db, patient,
                   "{} asked for transport just now. Calling {} in {}. "
                   "Check on her.".format(
                       patient.name, first.name if first else numbers[0],
                       patient.community))
    else:
        # The village has nobody. This is the fact the coverage map exists to
        # surface in advance, arriving the expensive way instead.
        _alert_cho(db, patient,
                   "{} asked for transport and there is no driver for {}. "
                   "She is being put through to a nurse. Arrange a vehicle."
                   .format(patient.name, patient.community))


def _nobody_is_coming(db: Session, emergency: Emergency) -> bool:
    """Whether this case still needs a vehicle found for it."""
    if emergency.status in ("transporting", "arrived", "closed", "cancelled"):
        return False
    return not (db.query(Dispatch)
                  .filter(Dispatch.emergency_id == emergency.id,
                          Dispatch.status == "accepted").count())


def offer_next_driver(db: Session, emergency: Emergency) -> Optional[Dispatch]:
    """Ring the next driver in the cascade. Acceptance happens in the call.

    Never before a human has confirmed the case, and never after it closes.
    "Nothing dispatches before a human confirms" is the rule this whole
    product is built on, and the endpoint that calls this had no status guard:
    a driver could be rung and texted with no clinician anywhere in the loop,
    validated_by left empty so the audit trail showed no human, and /validate
    then short-circuited -- so the family alert could never fire for that case
    at all.
    """
    if emergency.status == "pending_validation":
        return None
    if not is_open(emergency):
        return None
    patient = db.get(Patient, emergency.patient_id)
    if patient is None:
        emergency.status = "cancelled"
        db.flush()
        return None
    # Deduped by handset, not by row. Two rows can carry one number -- a
    # household naming a driver already on the roster under a different
    # spelling, or a migration normalising both into agreement -- and this
    # cascade then rang the same man twice, telling the health worker it had
    # moved on to the next driver while burning a position in a queue that
    # exists for a bleeding woman.
    # Queried, not read off the relationship: emergency.dispatches is stale
    # immediately after a flush, so the second call in a cascade saw an empty
    # list and happily rang the same man again.
    offered = (db.query(Dispatch)
                 .filter(Dispatch.emergency_id == emergency.id).all())
    already = {d.driver_id for d in offered}
    tried_numbers = {db.get(Driver, d.driver_id).phone
                     for d in offered
                     if db.get(Driver, d.driver_id) is not None}
    for driver in rank_drivers(db, patient):
        if driver.id in already or driver.phone in tried_numbers:
            continue
        already.add(driver.id)
        dispatch = Dispatch(emergency_id=emergency.id, driver_id=driver.id,
                            position=len(already), status="offered")
        db.add(dispatch)
        driver.offered_count = (driver.offered_count or 0) + 1
        emergency.status = "dispatching"
        db.flush()

        session, result = tel.start_call(
            db, phone=driver.phone, patient_id=patient.id, purpose="driver",
            language=patient.language or "dagbani",
            emergency_id=emergency.id, driver_id=driver.id)

        if not result.ok:
            # Could not even place the call: treat as no answer and move on,
            # rather than leaving the emergency sitting on a silent driver.
            dispatch.status = "no_answer"
            dispatch.responded_at = dt.datetime.utcnow()
            db.flush()
            continue

        tel.send_sms(db, driver.phone,
                     "Mabia: urgent transport needed at {}. We are calling you.".format(
                         patient.community),
                     kind="dispatch", patient_id=patient.id)
        return dispatch

    # Queue exhausted. This does not go quiet -- it goes to a person.
    emergency.status = "no_transport"
    db.flush()
    _alert_cho(db, patient,
               "No driver accepted for {}. Assign transport manually.".format(patient.name))
    return None


OPEN_STATES = ("pending_validation", "validated", "dispatching",
               "transporting", "no_transport", "arrived")


def is_open(emergency) -> bool:
    """Whether this case is still live. Closed and cancelled are not."""
    return bool(emergency) and emergency.status in OPEN_STATES


def _claim_the_ride(db: Session, emergency: Emergency) -> bool:
    """Make this the one accept that counts, in the database.

    The check above reads this request's view of the dispatches; two drivers
    pressing 1 together both saw none accepted, and the woman got two
    vehicles and the facility two alerts. Only one UPDATE can move the case
    out of the states a driver can still accept from.
    """
    claimed = (db.query(Emergency)
                 .filter(Emergency.id == emergency.id,
                         Emergency.status.in_(["validated", "dispatching",
                                               "no_transport"]))
                 .update({"status": "transporting"}, synchronize_session=False))
    db.refresh(emergency)
    return bool(claimed)


def driver_responded(db: Session, dispatch: Dispatch, accepted: bool) -> Dispatch:
    # Two drivers both pressing 1 used to give one woman two vehicles and the
    # facility two alerts, with the UI showing whichever the ORM returned first.
    if dispatch.status != "offered":
        return dispatch
    emergency = db.get(Emergency, dispatch.emergency_id)

    # A driver who presses 1 after the case is closed must not reopen it. It
    # used to: the case went back to "transporting", the facility was told to
    # prepare for a woman already at home, and -- worst -- raise_emergency then
    # saw an open case for her, found no NEW reason code, and returned having
    # sent nothing and logged nothing. Her next danger sign vanished, and
    # /validate refused her because the status was no longer awaiting one.
    if not is_open(emergency):
        dispatch.status = "cancelled"
        dispatch.responded_at = dt.datetime.utcnow()
        db.flush()
        return dispatch
    if accepted and emergency and (
            any(d.status == "accepted" for d in emergency.dispatches)
            or not _claim_the_ride(db, emergency)):
        dispatch.status = "cancelled"
        dispatch.responded_at = dt.datetime.utcnow()
        db.flush()
        return dispatch

    dispatch.status = "accepted" if accepted else "declined"
    dispatch.responded_at = dt.datetime.utcnow()
    driver = db.get(Driver, dispatch.driver_id)
    if driver is None:
        db.flush()
        return dispatch
    if accepted:
        driver.accepted_count = (driver.accepted_count or 0) + 1
        emergency.status = "transporting"
        db.flush()
        notify_facility(db, emergency)
    else:
        db.flush()
        # Only if nobody is already coming. The gate added last commit closed
        # the accept direction and left this one open: a LOSING driver pressing
        # 2 after another had accepted rewound the case from transporting back
        # to dispatching, rang and paid a second vehicle, and -- if he was the
        # last in the queue -- flipped it to no_transport and texted the health
        # worker that nobody had accepted, while a driver was on the road. It
        # would even un-mark an arrival.
        if _nobody_is_coming(db, emergency):
            offer_next_driver(db, emergency)
    return dispatch


def log_driver_location(db: Session, dispatch: Dispatch, note: str) -> Dispatch:
    """As verbally reported, and only while a dispatch is active.

    There is no automated tracking here by design -- see the data-protection
    section. A nurse writes down what the driver says on the phone.
    """
    dispatch.location_note = note
    dispatch.location_at = dt.datetime.utcnow()
    db.flush()
    return dispatch


def notify_facility(db: Session, emergency: Emergency) -> None:
    """Delay 3: the facility should not learn of a case at the door."""
    facility = db.get(Facility, emergency.facility_id) if emergency.facility_id else None
    patient = db.get(Patient, emergency.patient_id)
    emergency.facility_notified_at = dt.datetime.utcnow()
    db.flush()
    if facility and facility.phone:
        reasons = labels_for(emergency.reason_codes) or "emergency"
        tel.send_sms(db, facility.phone,
                     "Mabia: incoming from {} — {}. {}. Prepare now.".format(
                         patient.community, patient.name, reasons),
                     kind="facility", patient_id=patient.id)


# --------------------------------------------------------------- nurse routing


def on_call_nurses(db: Session, patient: Optional[Patient]) -> List[NurseShift]:
    query = db.query(NurseShift).filter(NurseShift.on_call.is_(True))
    shifts = query.all()
    if patient and patient.facility_id:
        shifts.sort(key=lambda s: (0 if s.facility_id == patient.facility_id else 1,
                                   s.position or 99))
    else:
        shifts.sort(key=lambda s: s.position or 99)
    return shifts


def nurse_target(db: Session, session: CallSession) -> Optional[str]:
    """The next number to try in the cascade: nurse 1, nurse 2, facility line."""
    patient = db.get(Patient, session.patient_id) if session.patient_id else None
    shifts = on_call_nurses(db, patient)
    attempt = session.nurse_attempt or 0

    if attempt < len(shifts):
        nurse = db.get(User, shifts[attempt].user_id)
        return nurse.phone if nurse else None

    if attempt == len(shifts) and patient and patient.facility_id:
        facility = db.get(Facility, patient.facility_id)
        if facility and facility.phone:
            return facility.phone
    return None


def terminal_fallback(db: Session, session: CallSession) -> str:
    """Nobody answered. The call still ends with a human being told.

    This is the path that must never be skipped, and it is the one the
    verification suite tests by emptying the roster on purpose.
    """
    patient = db.get(Patient, session.patient_id) if session.patient_id else None
    session.outcome = "nurse_unreachable"
    db.flush()

    if patient:
        state = db.get(PatientState, patient.id)
        reasons = list(state.reason_codes or []) if state else []
        reasons.append("hotline.nurse_unreachable")
        raise_emergency(db, patient, reasons, source="hotline")
        # Unconditionally, not only when raise_emergency finds a new reason.
        # The second time she rang, "nurse_unreachable" was already on the open
        # case, so raise_emergency returned early having sent nothing -- and
        # she was told her health worker had been informed. This function's own
        # docstring calls this the path that must never be skipped.
        _alert_cho(db, patient,
                   "{} rang the hotline again and no nurse answered. "
                   "Call her: {}".format(patient.name, patient.phone))
    elif session.purpose == "hotline":
        # Not the Setup test call: no patient, not the hotline, nobody to tell.
        _alert_any_cho(db, "A caller could not reach a nurse on the hotline. "
                           "Number: {}".format(session.phone))
    return prompts.line("nurse_unavailable")


def call_ended_after_routing(db: Session, session: CallSession) -> bool:
    """A call that was put through to a nurse has ended: the hotline, or a
    check-in call where she pressed 9.

    The next nurse, the facility line and terminal_fallback were reached only
    by another keypress, and none comes after a <Dial>: if nurse one did not
    pick up, the call simply ended, logged as "unreachable", with nobody told.
    Whether the nurse answered is not something this service can see, so it
    errs towards a person checking.
    """
    patient = db.get(Patient, session.patient_id) if session.patient_id else None
    signs = affirmed_signs(session)
    said = (" She reported: {}.".format(
        labels_for(["sign." + s for s in signs]) or ", ".join(signs))
        if signs else "")
    how = ("rang the hotline" if session.purpose == "hotline"
           else "asked for a nurse on her check-in call")
    if patient:
        return _alert_cho(db, patient,
                          "{} {} and was put through to a nurse.{} "
                          "The call has ended; check she was reached: {}".format(
                              patient.name, how, said, patient.phone))
    return _alert_any_cho(db, "A hotline caller was put through to a nurse.{} The "
                              "call has ended; check they were reached. "
                              "Number: {}".format(said, session.phone))


def affirmed_signs(session: CallSession) -> List[str]:
    """The danger signs she said yes to in this call."""
    danger = (session.answers or {}).get("danger") or {}
    return [sign for sign, answer in danger.items() if answer is True]


def signs_reported(db: Session, session: CallSession,
                   signs: List[str]) -> bool:
    """Danger signs she reported on a call that no other alert carried.

    She is told her health worker is being told. That was true only when the
    call raised a NEW emergency: a caller with no record, an AMBER-only sign,
    or a sign repeated while her case was open reached nobody.

    The wording says how it reached us, because the two are not the same
    event to the person reading it. A woman who rang the hotline chose to
    ring. One who said yes on a check-in call was asked.
    """
    named = labels_for(["sign." + s for s in signs]) or ", ".join(signs)
    patient = db.get(Patient, session.patient_id) if session.patient_id else None
    if patient:
        open_case = (db.query(Emergency)
                       .filter(Emergency.patient_id == patient.id,
                               Emergency.status.in_(OPEN_STATES)).first())
        how = ("rang the hotline and reported"
               if session.purpose == "hotline"
               else "reported on her check-in call")
        return _alert_cho(db, patient,
                          "{} {}: {}.{} Call her: {}"
                          .format(patient.name, how, named,
                                  " Her case is still {}.".format(
                                      open_case.status.replace("_", " "))
                                  if open_case else "", patient.phone))
    if session.purpose != "hotline":
        return False        # the Setup test call: nobody's signs to pass on
    return _alert_any_cho(db, "A caller with no record rang the hotline and "
                              "reported: {}. Call back: {}".format(
                                  named, session.phone))


# The name this had when it served the hotline alone.
hotline_signs_reported = signs_reported


def voice_message_left(db: Session, patient: Patient, signs: List[str],
                       transcribed: bool) -> bool:
    """She left a message in her own words: tell her health worker it is there.

    Sent whenever no other alert carried the message -- nothing was recognised
    in it, only an amber sign was, the sign is one her open case already
    names, or the recording could not be put into words at all. A message
    nobody is told about is a message nobody hears, and "no danger sign was
    recognised" is a statement about the machine, not about her.
    """
    open_case = (db.query(Emergency)
                   .filter(Emergency.patient_id == patient.id,
                           Emergency.status.in_(OPEN_STATES)).first())
    if not transcribed:
        what = "left a spoken message that could not be transcribed"
    elif signs:
        what = "left a spoken message that mentions: {}".format(
            labels_for(["sign." + s for s in signs], limit=3)
            or ", ".join(signs))
    else:
        # Said as what the machine did, not as what is true of her.
        what = "left a spoken message. No danger sign was recognised in it"
    return _alert_cho(db, patient,
                      "{} {}.{} Listen to it in Mabia. Call her: {}".format(
                          patient.name, what,
                          " Her case is still {}.".format(
                              open_case.status.replace("_", " "))
                          if open_case else "", patient.phone))


def _alert_cho(db: Session, patient: Patient, body: str) -> bool:
    """Tell the worker responsible for her. Returns whether it actually sent."""
    cho = db.get(User, patient.assigned_cho_id) if patient.assigned_cho_id else None
    if cho:
        message = tel.send_sms(db, cho.phone, "Mabia: " + body, kind="alert",
                               patient_id=patient.id)
        return not _failed(message)
    return _alert_any_cho(db, body, patient_id=patient.id)


def _alert_any_cho(db: Session, body: str,
                   patient_id: Optional[str] = None) -> bool:
    """Anyone on duty, when nobody is assigned. Returns whether it sent.

    The last link in every fallback chain. If a deployment has no worker at
    all this does nothing and says so, rather than returning as though someone
    had been told. An alert about a known patient carries her id, like any
    other alert about her, so a later check can see she has been reported.
    """
    cho = db.query(User).filter(User.role == "cho").first()
    if cho is None:
        return False
    return not _failed(tel.send_sms(db, cho.phone, "Mabia: " + body,
                                    kind="alert", patient_id=patient_id))


def send_visit_reminder(db: Session, session: CallSession):
    """The text the closing line promises her: when her next visit is.

    "We will send the date by message" has been the last thing a woman hears
    on every completed call, and no message was ever sent -- the one promise
    the platform makes to her directly, broken every time. The spoken line can
    only say "in three weeks", from a fixed set of clips; this is where the
    actual day goes.

    Plain, and about her and nobody else. It carries no result and no danger
    sign: her phone is often not hers alone.

    Once per call. The marker lives on the call, so a provider retrying its
    last webhook cannot text her twice.
    """
    if not session.patient_id:
        return None            # the Setup test call: nobody's visit to give
    answers = dict(session.answers or {})
    if answers.get("reminder_sent"):
        return None
    patient = db.get(Patient, session.patient_id)
    if patient is None or not patient.phone:
        return None

    from .telephony import ivr
    nxt = ivr.next_visit(db, patient.id)
    if nxt is not None:
        when = "Your next visit is on {} {} {}.".format(
            nxt.due_date.strftime("%A"), nxt.due_date.day,
            nxt.due_date.strftime("%B"))
    else:
        # No date on the schedule, so none is invented. The call said "in four
        # weeks", and this says the same and who will fix the day.
        when = ("Your next visit is in about four weeks. Your health worker "
                "will tell you the day.")
    body = ("Mabia: thank you for talking with us today. {} If you feel "
            "unwell before then, tell your health worker.".format(when))

    message = tel.send_sms(db, patient.phone, body, kind="visit_reminder",
                           patient_id=patient.id)
    answers["reminder_sent"] = True
    session.answers = answers
    db.flush()
    return message


# --------------------------------------------------------------- scheduling


# The WHO eight-contact model. The diet block rotates rather than running every
# call: MDD-W is ten questions on top of five danger signs, and a call that long
# does not get finished on a rural line.
WHO_CONTACT_WEEKS = [12, 20, 26, 30, 34, 36, 38, 40]
DIET_CONTACT_WEEKS = {12, 26, 34, 38}


# A scheduled contact that fell due before she joined the programme. The WHO
# schedule is counted from conception, so a woman enrolled at 36 weeks is
# given contacts at 12, 20, 26, 30 and 34 weeks that nobody could have made.
# They used to be "pending" like any other, which made every one of them
# overdue by months on the day she was enrolled: she was rung for each in
# turn, the visits list opened on "Week 12 contact, overdue by 6 months", and
# the completion figure counted five failures against a programme that had
# not met her yet. They stay on her schedule, because it is drawn from all
# eight, and they are never due, never rung and never counted as missed.
BEFORE_ENROLMENT = "before_enrolment"


def _as_day(when) -> Optional[dt.date]:
    """A date from a date or a time, read in UTC, and never after today."""
    if when is None:
        return None
    if isinstance(when, dt.datetime):
        if when.tzinfo is not None:
            when = when.astimezone(dt.timezone.utc).replace(tzinfo=None)
        when = when.date()
    # A handset set to next month must not retire the contacts due this week.
    return min(when, dt.date.today())


def enrolled_on(db: Session, patient: Patient) -> dt.date:
    """The day she joined the programme.

    Her enrolment event first, because it says when she was enrolled and not
    when the server heard: a worker with no signal enrols her on Monday and
    syncs on Friday, and the contact that fell due on Wednesday was hers to
    have. Then the moment her consent was recorded, then the record itself. A
    record with none of the three is being written now.
    """
    from .models import Event
    first = (db.query(Event.occurred_at)
               .filter(Event.patient_id == patient.id,
                       Event.event_type == ev.ENROLMENT)
               .order_by(Event.occurred_at.asc()).first())
    when = (first[0] if first else None) or patient.consent_at or patient.created_at
    return _as_day(when) or dt.date.today()


def build_contact_schedule(db: Session, patient: Patient,
                           enrolled=None) -> List:
    """Her eight contacts, with the ones from before she joined set aside.

    `enrolled` is for a caller that knows the day and has not written it down
    yet: an enrolment queued offline builds the schedule before its event is
    stored. Left out, it is read from her record.
    """
    from .models import Contact
    if not patient.edd:
        return []
    conception = patient.edd - dt.timedelta(weeks=40)
    joined = _as_day(enrolled) or enrolled_on(db, patient)
    already = {week for (week,) in
               db.query(Contact.week)
                 .filter(Contact.patient_id == patient.id,
                         Contact.kind == "anc").all()}
    created = []
    for week in WHO_CONTACT_WEEKS:
        if week in already:
            continue
        due = conception + dt.timedelta(weeks=week)
        contact = Contact(patient_id=patient.id, week=week, due_date=due,
                          kind="anc", include_diet=week in DIET_CONTACT_WEEKS,
                          status=BEFORE_ENROLMENT if due < joined else "pending")
        db.add(contact)
        created.append(contact)
    db.flush()
    return created


def settle_contacts_before_enrolment(db: Session) -> int:
    """Apply the rule above to schedules built before there was one.

    Run at startup. A database that was enrolling women before this rule
    holds their early contacts as "pending", or as "missed" once the scheduler
    had rung three times for a visit that was never owed. Contacts already
    made are left as made: she was spoken to, whatever the week was called.

    Two queries however many women there are, and one once nothing is left to
    change: startup is the one place a slow loop stops the service existing
    rather than merely being slow.
    """
    from sqlalchemy import func
    from .models import Contact, Event

    today = dt.date.today()
    stale = (db.query(Contact, Patient.consent_at, Patient.created_at)
               .join(Patient, Patient.id == Contact.patient_id)
               .filter(Contact.kind == "anc",
                       Contact.status.in_(("pending", "missed")),
                       Contact.due_date < today).all())
    if not stale:
        return 0
    first_event = dict(db.query(Event.patient_id, func.min(Event.occurred_at))
                         .filter(Event.event_type == ev.ENROLMENT)
                         .group_by(Event.patient_id).all())
    changed = 0
    for contact, consent_at, created_at in stale:
        joined = _as_day(first_event.get(contact.patient_id)
                         or consent_at or created_at)
        if joined is not None and contact.due_date < joined:
            contact.status = BEFORE_ENROLMENT
            changed += 1
    db.flush()
    return changed


# How long an emergency may sit before somebody is reminded it exists. Chosen
# against the clinical clock, not a convenient round number: an obstetric
# emergency that has not moved in two hours has stopped being a dispatch
# problem and become a visit.
STALE_AFTER_HOURS = 2


def nudge_stale_emergencies(db: Session, limit: int = 25) -> dict:
    """Re-alert on cases that have stopped moving.

    Nothing anywhere queried an emergency by age. A driver call where the
    provider never sends the hang-up callback leaves a case in "dispatching"
    for ever, with no re-alert and no escalation -- and the only place it
    appears is a list a worker has to think to open. A RED nobody looks at is
    the same as a RED nobody raised.
    """
    cutoff = dt.datetime.utcnow() - dt.timedelta(hours=STALE_AFTER_HOURS)
    stuck = (db.query(Emergency)
               .filter(Emergency.status.in_(
                   ["pending_validation", "validated", "dispatching",
                    "transporting", "no_transport"]),
                       Emergency.created_at < cutoff)
               .order_by(Emergency.created_at).limit(limit).all())

    nudged = []
    for emergency in stuck:
        # Once every STALE_AFTER_HOURS, not on every cron tick.
        last = emergency.nudged_at or emergency.created_at
        if last > cutoff:
            continue
        patient = db.get(Patient, emergency.patient_id)
        if patient is None:
            continue

        hours = int((dt.datetime.utcnow() - emergency.created_at)
                    .total_seconds() // 3600)
        delivered = _alert_cho(
            db, patient,
            "STILL OPEN after {} hours: {}, {}. Status: {}. "
            "Nobody has moved this on.".format(
                hours, patient.name, patient.community,
                emergency.status.replace("_", " ")))

        # Only a reminder that actually left the building counts. Stamping the
        # time regardless meant a nudge refused by the provider was recorded as
        # delivered and never tried again -- the whole point of this function
        # is that a stuck case gets looked at, and that would have made the
        # reminder itself the thing that goes quiet.
        if delivered:
            emergency.nudged_at = dt.datetime.utcnow()
            nudged.append(emergency.id)
        else:
            emergency.alert_failed = True

    db.flush()
    return {"nudged": len(nudged), "checked": len(stuck)}


def run_due_contacts(db: Session, limit: int = 25) -> dict:
    """Place the calls that are due. This is the loop the product is named for.

    Called by a cron hitting POST /api/contacts/run-due. Deliberately an
    endpoint rather than an in-process timer: a free web dyno sleeps, and a
    thread that stops when the dyno idles is a scheduler that quietly does
    nothing -- which is worse than not having one.
    """
    from .telephony import service as tel_service

    placed, failed, skipped = [], [], []
    # One call per woman per run. Every overdue contact was its own call, so
    # a woman enrolled late was rung six times at once, and the end of one of
    # those calls closed another on the same handset, so her answers landed in
    # the wrong call. Her other due contacts wait for a later run.
    # The limit is on women rung, not on contacts read: counted in contacts,
    # one late enrollee's backlog filled the batch and the women behind her
    # were passed over on every run.
    rung = set()
    for contact in due_contacts(db):
        if len(rung) >= limit:
            break
        patient = db.get(Patient, contact.patient_id)
        # Never called and unreachable are different facts, and both were
        # written as "missed". A woman enrolled without consent, or already
        # delivered, showed up on a worker's screen as a contact that failed --
        # so the response is to try the phone again, when the actual problem is
        # that nobody may ring her at all until she has agreed.
        if patient is None or patient.status != "active":
            contact.status = "not_due"
            skipped.append(contact.id)
            continue
        if not patient.consent:
            contact.status = "no_consent"
            skipped.append(contact.id)
            continue

        # Three tries across the day, then it stops being a phone problem and
        # becomes a visit.
        if (contact.attempts or 0) >= 3:
            contact.status = "missed"
            ev.record(db, patient_id=patient.id, actor_id="system",
                      event_type=ev.CALL_ATTEMPTED,
                      payload={"outcome": "unreachable", "contact": contact.id,
                               "note": "three attempts — needs a physical visit"})
            skipped.append(contact.id)
            continue

        if patient.id in rung:
            continue
        rung.add(patient.id)
        # Counted once here, whether or not the provider accepts the call. A
        # refusal that was not counted (a number it rejects) kept the contact
        # at the head of the queue for ever, and was never escalated to a visit.
        contact.attempts = (contact.attempts or 0) + 1
        session, result = tel_service.outreach_call(db, patient, contact)
        if result.ok:
            placed.append({"patient": patient.name, "week": contact.week,
                           "session_id": session.id})
        else:
            failed.append({"patient": patient.name, "error": result.error})
        db.flush()

    return {"placed": placed, "failed": failed, "skipped": len(skipped),
            "remaining": len(due_contacts(db))}


def due_contacts(db: Session, on: Optional[dt.date] = None) -> List:
    from .models import Contact
    on = on or dt.date.today()
    return (db.query(Contact)
              .filter(Contact.status == "pending", Contact.due_date <= on)
              .order_by(Contact.due_date.asc())
              .all())
