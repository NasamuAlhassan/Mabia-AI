"""Telephony webhooks: voice, USSD, inbound SMS, delivery reports.

Africa's Talking POSTs here. The handlers are deliberately thin -- everything
expensive happens after the call ends, because a slow response here is a dropped
call, not a slow page.
"""
import datetime as dt
from typing import Optional

from fastapi import (APIRouter, Depends, Form, Header, HTTPException, Request,
                     Response)
from sqlalchemy.orm import Session

from .. import events as ev
from .. import prompts, services
from .. import settings_store as store
from ..db import get_db
from ..models import (CallbackRequest, CallSession, Dispatch, Emergency,
                      Patient, User, UssdSession)
from ..security import current_user, reach_clause
from ..telephony import ivr
from ..telephony import service as tel
from .. import phones

router = APIRouter(prefix="/api/telephony", tags=["telephony"])

XML = "application/xml"


def _xml(body: str) -> Response:
    return Response(content=body, media_type=XML)


def _from_provider(request: Request) -> None:
    """Refuse a webhook that does not carry the shared secret, when one is set.

    Nothing else identifies the sender of these requests. Without it anyone
    could post a keypress into a woman's open call -- report or erase a danger
    sign, accept a dispatch as a driver, hang the call up -- or read the RED
    list over USSD by posting a worker's phone number. The secret travels in
    the callback URL, which is the one thing only the provider is given.

    A dependency, not a check in the handler: the on-screen simulator calls
    the handler directly and is already behind sign-in.
    """
    import hmac
    expected = tel.webhook_token()
    if not expected:
        return
    supplied = request.query_params.get("token", "")
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(403, "Unknown caller")


def _find_session(db: Session, session_id: str, caller: str, destination: str,
                  direction: str) -> Optional[CallSession]:
    """Reconcile the provider's session id with ours.

    We mint our own id when placing a call, because the callback can arrive
    before the HTTP response carrying theirs. On the first callback we bind the
    two together by matching the handset number, and thereafter it is a lookup.
    """
    session = db.get(CallSession, session_id)
    if session:
        return session

    session = (db.query(CallSession)
                 .filter(CallSession.provider_session_id == session_id)
                 .first())
    if session:
        return session

    phone = destination if direction == "outbound" else caller
    if phone:
        # Only a session the provider has not yet named. Matching any open
        # session let a request with an invented id take over a call that was
        # already bound -- rebinding it, so the genuine provider's next
        # keypress got "could not be matched".
        session = (db.query(CallSession)
                     .filter(CallSession.phone == phone,
                             CallSession.direction == direction,
                             CallSession.provider_session_id.is_(None),
                             CallSession.ended_at.is_(None))
                     .order_by(CallSession.started_at.desc())
                     .first())
        if session:
            session.provider_session_id = session_id
            db.flush()
            return session
    return None


@router.post("/voice", dependencies=[Depends(_from_provider)])
async def voice(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    session_id = (form.get("sessionId") or "").strip()
    is_active = str(form.get("isActive") or "1").strip()
    dtmf = (form.get("dtmfDigits") or "").strip() or None
    # Normalised before anything is looked up with it. A caller ID that does
    # not match the number she was enrolled under means she is rung back as an
    # anonymous stranger: no record, no language, no pregnancy, no history.
    caller = phones.normalise(form.get("callerNumber")) or ""
    destination = phones.normalise(form.get("destinationNumber")) or ""
    direction = (form.get("direction") or "outbound").strip().lower()

    base = tel.base_url(db)
    callback = tel.callback_url(db)

    # ---- inbound: reject and call back, so she pays nothing ---------------
    if direction == "inbound":
        session = _find_session(db, session_id, caller, destination, direction)
        if session is None:
            patient = db.query(Patient).filter(Patient.phone == caller).first()
            existing = (db.query(CallbackRequest)
                          .filter(CallbackRequest.phone == caller,
                                  CallbackRequest.status == "pending").first())
            if existing is None:
                db.add(CallbackRequest(phone=caller,
                                       patient_id=patient.id if patient else None))
            db.commit()
            # Rejecting means the call is never answered, so she is never
            # charged. The platform rings her straight back.
            return _xml("<Response><Reject/></Response>")

    # ---- call ended -------------------------------------------------------
    if is_active == "0":
        session = _find_session(db, session_id, caller, destination, direction)
        if session and session.ended_at is None:
            session.ended_at = dt.datetime.utcnow()
            if not session.outcome:
                session.outcome = "dropped"
            db.flush()
            if session.purpose == "driver":
                # He never answered, or hung up without pressing anything. The
                # emergency must move on rather than sit on a silent phone --
                # this is the path that used to strand a bleeding woman in
                # "dispatching" with nobody told.
                _driver_no_answer(db, session)
            else:
                _after_call(db, session)
                # Put through to a nurse and then over: the rest of the
                # cascade needed another keypress that never comes after a
                # <Dial>, so this ended with nobody told. A check-in call
                # offers the same 9-for-a-nurse, so it is covered too; the
                # Setup test call (no patient, not the hotline) is not.
                if (session.nurse_attempt or 0) > 0 and (
                        session.patient_id or session.purpose == "hotline"):
                    services.call_ended_after_routing(db, session)
        db.commit()
        return Response(status_code=200)

    session = _find_session(db, session_id, caller, destination, direction)
    if session is None:
        db.commit()
        return _xml("<Response><Say>Sorry, this call could not be matched. "
                    "Goodbye.</Say></Response>")

    # The call is over. A late keypress, or a provider retry of the last
    # webhook, must not walk the state machine again -- that used to duplicate
    # the entire call into the event log.
    if session.ended_at is not None:
        db.commit()
        return _xml(ivr.tell(db, base, session.language, "closing",
                             prompts.line("closing")))

    # ---- driver dispatch: one question, one key --------------------------
    if session.purpose == "driver":
        return _driver_turn(db, session, dtmf, base, callback)

    # ---- outreach and hotline --------------------------------------------
    turn = ivr.advance(db, session, dtmf, base, callback)

    if turn.note == "transport":
        xml = _transport_turn(db, session, base)
        db.commit()
        return _xml(xml)

    if turn.note == "nurse":
        # Fold what she has already said into the log BEFORE routing her. She
        # may have just reported bleeding and then asked for a person; losing
        # that on the way to the nurse is the worst possible moment to lose it.
        _after_call(db, session, keep_open=True)
        xml = _nurse_turn(db, session, base)
        db.commit()
        return _xml(xml)

    if turn.finished:
        session.ended_at = dt.datetime.utcnow()
        if not session.outcome:
            session.outcome = turn.note or "completed"
        db.flush()
        _after_call(db, session)
    db.commit()
    return _xml(turn.xml)


def _driver_no_answer(db: Session, session: CallSession) -> None:
    dispatch = (db.query(Dispatch)
                  .filter(Dispatch.emergency_id == session.emergency_id,
                          Dispatch.driver_id == session.driver_id,
                          Dispatch.status == "offered")
                  .first())
    if dispatch is None:
        return
    dispatch.status = "no_answer"
    dispatch.responded_at = dt.datetime.utcnow()
    db.flush()
    emergency = db.get(Emergency, session.emergency_id)
    if emergency and emergency.status in ("dispatching", "validated"):
        services.offer_next_driver(db, emergency)


def _driver_turn(db: Session, session: CallSession, dtmf, base, callback) -> Response:
    dispatch = (db.query(Dispatch)
                  .filter(Dispatch.emergency_id == session.emergency_id,
                          Dispatch.driver_id == session.driver_id,
                          Dispatch.status == "offered")
                  .first())
    if dtmf is None:
        db.commit()
        return _xml(ivr.ask(db, base, session.language, "driver_request",
                            prompts.line("driver_request"), callback))

    if dtmf not in ("1", "2"):
        db.commit()
        return _xml(ivr.ask(db, base, session.language, "driver_request",
                            prompts.line("not_understood") + " " +
                            prompts.line("driver_request"), callback))
    accepted = dtmf == "1"
    if dispatch:
        services.driver_responded(db, dispatch, accepted)
    session.state = "done"
    session.outcome = "accepted" if accepted else "declined"
    session.ended_at = dt.datetime.utcnow()
    db.flush()
    db.commit()
    key = "driver_accepted" if accepted else "driver_declined"
    return _xml(ivr.tell(db, base, session.language, key, prompts.line(key)))


def _transport_turn(db: Session, session: CallSession, base: str) -> str:
    """She asked for a vehicle. Put her through to one.

    The call is not ended here. `<Dial sequential>` hands the leg to the driver
    and the provider closes it when they hang up, so marking the session done
    now would make the end-of-call webhook walk a finished state machine.

    If the village has nobody she is not told "goodbye" -- she goes to the nurse
    by the same path as any other dead end in this file. A woman who rings at
    night asking for transport and is answered with silence is the exact
    failure this product exists to stop.
    """
    patient = db.get(Patient, session.patient_id) if session.patient_id else None
    if patient is None:
        # An unrecognised caller has no community, so there is no queue to
        # rank. A person is the only useful answer.
        return _nurse_turn(db, session, base)

    numbers = services.direct_transport(db, patient)
    services.transport_requested(db, patient, numbers)

    if not numbers:
        session.escalated_to_nurse = True
        db.flush()
        xml = _nurse_turn(db, session, base)
        # Said first, so she knows why the line changed rather than hearing a
        # nurse greeting after asking for a car.
        return xml.replace(
            "<Response>",
            "<Response>" + ivr.speak(db, base, session.language, "driver_none",
                                     prompts.line("driver_none")), 1)

    # Deliberately not logged as a nurse routing as well. transport_requested
    # has already written the event; counting this under NURSE_ROUTED too would
    # inflate the one number a supervisor reads to find out how often the nurse
    # line is actually being leaned on.
    return ivr.dial(db, ",".join(numbers), prompts.line("driver_connecting"),
                    base, session.language, key="driver_connecting")


def _nurse_turn(db: Session, session: CallSession, base: str) -> str:
    """Cascade: nurse one, nurse two, then the facility line.

    If every step is exhausted the call still ends with her CHO being told. That
    is the rule this whole file exists to keep.
    """
    target = services.nurse_target(db, session)
    if target:
        session.nurse_attempt = (session.nurse_attempt or 0) + 1
        db.flush()
        if session.patient_id:
            ev.append(db, patient_id=session.patient_id, actor_id="system",
                      event_type=ev.NURSE_ROUTED,
                      payload={"attempt": session.nurse_attempt, "to": target})
        return ivr.dial(db, target, prompts.line("nurse_connecting"), base,
                        session.language)

    message = services.terminal_fallback(db, session)
    session.ended_at = dt.datetime.utcnow()
    db.flush()
    return ivr.tell(db, base, session.language, "nurse_unavailable", message)


def _settle_contact(db: Session, session: CallSession) -> None:
    """Where a scheduled contact stands after one attempt at it.

    Only a completed call retires it. Anything else counts an attempt and
    leaves it pending until the three tries are used, at which point it stops
    being a phone problem and becomes a visit. Marking it missed on the first
    dropped call permanently retired that WHO antenatal contact, because
    due_contacts only ever selects "pending" -- so nobody rang her again for
    it and she appeared on no list.
    """
    if not session.contact_id:
        return
    from ..models import Contact

    contact = db.get(Contact, session.contact_id)
    if contact is None or contact.status in ("done", "no_consent", "not_due"):
        return

    if session.outcome == "completed":
        contact.status = "done"
        contact.completed_at = dt.datetime.utcnow()
        return

    # Not incremented here. The attempt was counted when the call was placed;
    # counting it again at the end (and a third time below, when she had
    # answered something) retired a contact after one "call me later".
    contact.status = "missed" if (contact.attempts or 0) >= 3 else "pending"


def _after_call(db: Session, session: CallSession, keep_open: bool = False) -> None:
    """Everything expensive, once, off the call's critical path."""
    if session.purpose not in ("outreach", "hotline"):
        return
    # A call that answered nothing is an attempt, and nothing more. But a call
    # that ended badly AFTER she told us something is not: the guard used to
    # cover both, so a woman who pressed 1 for bleeding and then went quiet had
    # her answer discarded and no emergency raised. Whether anything was
    # collected decides this, not how the call ended.
    #
    # "incomplete" has to be tested here too. It was added for a call that gave
    # up, and because it is not in this tuple it ran full finalisation on a call
    # in which nothing was said -- which re-derives risk from history and so
    # opened a fresh RED, with an SMS naming a danger sign from a previous
    # contact, every time a worker closed the last one. A call that collected
    # nothing is an attempt however it ended.
    collected = bool((session.answers or {}).get("danger")
                     or (session.answers or {}).get("diet"))
    if (session.outcome in ("failed", "no_input", "incomplete", "dropped")
            and not collected):
        if session.patient_id:
            ev.record(db, patient_id=session.patient_id, actor_id="system",
                      event_type=ev.CALL_ATTEMPTED,
                      payload={"outcome": "unreachable", "session": session.id})
        # The contact still has to move, or an attempt that reached nobody
        # never counts against the three tries and the woman is either rung
        # forever or -- as it was -- retired after one.
        _settle_contact(db, session)
        return

    alerts_before = _alerts_about(db, session)
    level, reasons = ivr.finalise(db, session)
    if session.contact_id:
        from ..models import Contact
        contact = db.get(Contact, session.contact_id)
        if contact:
            # A contact is only retired when it was actually completed, or
            # when we have run out of attempts. Marking it "missed" on the
            # first dropped call permanently retired that WHO antenatal
            # contact -- due_contacts only ever selects "pending", so nobody
            # ever rang her again for it and she appeared on no list.
            _settle_contact(db, session)
            db.flush()

    if level == "red" and session.patient_id:
        patient = db.get(Patient, session.patient_id)
        if patient:
            services.raise_emergency(db, patient, reasons, source=session.purpose)

    # She was told on the hotline that her health worker is being told. If
    # nothing above actually sent -- no record, an AMBER sign, or the same
    # sign on a case already open -- say it now. A call routed to a nurse is
    # reported when it ends instead, so it is not texted twice.
    signs = services.affirmed_signs(session)
    if (session.purpose == "hotline" and signs and not keep_open
            and not (session.nurse_attempt or 0)
            and _alerts_about(db, session) == alerts_before):
        services.hotline_signs_reported(db, session, signs)


def _alerts_about(db: Session, session: CallSession) -> int:
    """How many alerts about this caller's record exist so far."""
    if not session.patient_id:
        return 0
    from ..models import Message
    return (db.query(Message)
              .filter(Message.patient_id == session.patient_id,
                      Message.kind.in_(["red_alert", "alert"])).count())


# ------------------------------------------------------------------ USSD


@router.post("/ussd", dependencies=[Depends(_from_provider)])
async def ussd(request: Request, db: Session = Depends(get_db)):
    """USSD pulls; it cannot push.

    A session is only ever started by the person holding the handset, which is
    why alerts go by SMS and this screen exists for retrieval. Each screen is
    kept well inside the ~182 character budget.
    """
    form = await request.form()
    session_id = (form.get("sessionId") or "").strip()
    phone = (form.get("phoneNumber") or "").strip()
    text = (form.get("text") or "").strip()

    # Every spelling, as the sign-in screen does. A row the startup migration
    # could not rewrite -- because normalising it would have collided with
    # another -- keeps its original form, and looking only for the canonical
    # one told a registered worker she was not registered.
    user = (db.query(User)
              .filter(User.phone.in_(phones.variants(phone)))
              .first())
    if not user:
        db.commit()
        return Response("END This number is not registered with Mabia.",
                        media_type="text/plain")

    if db.get(UssdSession, session_id) is None:
        db.add(UssdSession(id=session_id, phone=phone, user_id=user.id))
        db.flush()

    steps = [s for s in text.split("*") if s != ""]
    body = _ussd_screen(db, user, steps)
    db.commit()
    return Response(body, media_type="text/plain")


def _ussd_screen(db: Session, user: User, steps) -> str:
    from ..models import PatientState
    if not steps:
        return ("CON Mabia\n1. Red cases\n2. Amber cases\n3. My next visits")

    choice = steps[0]
    if choice in ("1", "2"):
        level = "red" if choice == "1" else "amber"
        # Her own caseload, as on every other screen, and in a stable order
        # so "2" on the detail screen is the woman who was second on the list.
        rows = (db.query(Patient, PatientState)
                  .join(PatientState, PatientState.patient_id == Patient.id)
                  .filter(PatientState.risk_level == level,
                          Patient.status == "active", reach_clause(user))
                  .order_by(Patient.name, Patient.id)
                  .limit(4).all())
        if not rows:
            return "END No {} cases right now.".format(level)
        if len(steps) == 1:
            lines = ["CON {} cases:".format(level.upper())]
            for index, (patient, _) in enumerate(rows, start=1):
                lines.append("{}. {} ({})".format(index, patient.name[:14],
                                                  patient.community[:8]))
            return "\n".join(lines)[:180]
        try:
            index = int(steps[1])
            if index < 1:
                raise IndexError(index)   # 0 and -1 used to pick from the end
            patient, state = rows[index - 1]
        except (ValueError, IndexError):
            return "END Not a valid choice."
        from ..engines.risk import labels_for
        reasons = labels_for(state.reason_codes) or "no reasons recorded"
        # Shown the way it is written here, as everywhere else. A worker
        # reading a number off a USSD screen to dial it should not have to
        # convert E.164 in her head at two in the morning.
        return "END {}: {}. Call {}.".format(
            patient.name[:16], reasons[:90],
            phones.display(patient.phone))[:180]

    if choice == "3":
        from ..models import Contact
        today = dt.date.today()
        rows = (db.query(Contact, Patient)
                  .join(Patient, Patient.id == Contact.patient_id)
                  .filter(Contact.status == "pending",
                          Patient.assigned_cho_id == user.id)
                  .order_by(Contact.due_date.asc()).limit(4).all())
        if not rows:
            return "END No visits scheduled."
        lines = ["END Next visits:"]
        for contact, patient in rows:
            lines.append("{} {} wk{}".format(
                contact.due_date.strftime("%d/%m"), patient.name[:12], contact.week))
        return "\n".join(lines)[:180]

    return "END Not a valid choice."


# ------------------------------------------------------------ callbacks


@router.post("/run-callbacks")
def run_callbacks(db: Session = Depends(get_db),
                  x_cron_token: str = Header(default=""),
                  authorization: str = Header(default="")):
    """Ring back everyone who flashed us. She spends nothing.

    A signed-in worker OR the cron's shared secret, and the second one is the
    point. This only ever ran when a human pressed "Run call-backs" on a screen
    -- so a woman who flashed the hotline at two in the morning sat in a pending
    row until somebody opened the console. The one path in this product she
    reaches for herself, in the hours she is most likely to need it, waited on
    office hours. The 08:00 tick places scheduled antenatal contacts and has
    never touched this queue.
    """
    from .contacts import _authorise
    _authorise(x_cron_token, authorization, db)

    pending = (db.query(CallbackRequest)
                 .filter(CallbackRequest.status == "pending").limit(10).all())
    placed = []
    for request_row in pending:
        patient = (db.get(Patient, request_row.patient_id)
                   if request_row.patient_id else None)
        session, result = tel.start_call(
            db, phone=request_row.phone,
            patient_id=patient.id if patient else None,
            purpose="hotline",
            language=(patient.language if patient else
                      store.get(db, "default_language")))
        request_row.status = "called" if result.ok else "failed"
        request_row.called_at = dt.datetime.utcnow()
        placed.append({"phone": request_row.phone, "ok": result.ok,
                       "error": result.error, "session_id": session.id})
    # The stuck-case reminder rode only on the daily 08:00 run, so "two hours
    # without anyone moving this on" was in practice up to a day. This job
    # runs every ten minutes; the reminder still fires once per case per
    # STALE_AFTER_HOURS, because it stamps nudged_at.
    stale = services.nudge_stale_emergencies(db)
    db.commit()
    return {"placed": placed, "count": len(placed), "stale_emergencies": stale}


@router.post("/flash")
def simulate_flash(phone: str, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """Stand-in for a missed call, so the call-back path is demonstrable."""
    patient = db.query(Patient).filter(Patient.phone == phones.normalise(phone)).first()
    db.add(CallbackRequest(phone=phone, patient_id=patient.id if patient else None))
    db.commit()
    return {"ok": True, "phone": phone,
            "note": "Queued. Run callbacks to ring back."}
