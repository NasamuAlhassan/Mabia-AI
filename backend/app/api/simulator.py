"""The simulator: ringing handsets on screen, and every message the platform sent.

The point is that this drives the *same* webhook as a real call. Nothing here is
a mock of the IVR -- it is the IVR, reached from a browser instead of a handset.
"""
import datetime as dt
import threading
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import settings_store as store
from .. import stage
from ..db import get_db
from ..language import pipeline, tekyerema, warmup
from ..models import CallbackRequest, CallSession, Message, Patient, Phrase, User
from ..security import can_reach, current_user, patient_in_reach
from ..telephony import service as tel
from ..telephony import simulator as sim
from ..telephony import turns

router = APIRouter(prefix="/api/simulator", tags=["simulator"])


class _Request:
    """The one thing the webhooks ask of a request: its form."""

    def __init__(self, data):
        self._data = data

    async def form(self):
        return self._data


def _call_in_reach(db: Session, session_id: str, user: User) -> CallSession:
    """A handset on this screen: a simulator call, about someone in reach.

    These routes drive the real webhook, so a session placed through Africa's
    Talking could otherwise be answered from a browser -- a danger sign entered
    on a woman's behalf in a call she is having on her own phone.

    404 for all three reasons, and a real one. It used to be a 200 carrying
    {"error": ...}, which every caller had to remember to look inside, and a
    page that forgot drew "silence" for a call that did not exist.
    """
    session = db.get(CallSession, session_id)
    patient = (db.get(Patient, session.patient_id)
               if session is not None and session.patient_id else None)
    if (session is None or session.provider != "simulator"
            or (patient is not None and not can_reach(patient, user))):
        raise HTTPException(404, "No such call")
    return session


def _note(session: CallSession, what: str, **more) -> None:
    """Write down something that happened on a handset and pressed no key.

    The transcript is the keys she pressed. Picking up and hanging up press
    none, so a screen replaying the call had no moment at which it began or
    ended. Simulator calls only: nothing a real provider sends is recorded
    through here.
    """
    entry = {"prompt": what, "pressed": None,
             "at": dt.datetime.utcnow().isoformat()}
    entry.update(more)
    session.transcript = list(session.transcript or []) + [entry]


def _stage_only(db: Session) -> None:
    """Refuse to ring anyone unless the handsets are the ones on screen."""
    if not stage.enabled(db):
        raise HTTPException(
            409, "The demo stage only rings its own on-screen phones. Switch "
                 "the telephony provider to Simulator in Setup first.")


@router.get("/handsets")
def handsets(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = []
    for session in sim.pending_handsets(db):
        patient = db.get(Patient, session.patient_id) if session.patient_id else None
        # Her transcript is her record: what she answered about bleeding is
        # on this screen, so it follows the record's scoping.
        if patient is not None and not can_reach(patient, user):
            continue
        # Whose handset is this? For a dispatch it is the driver's, not the
        # patient's -- showing her name on his phone was confusing.
        who = patient.name if patient else session.phone
        if session.purpose == "driver" and session.driver_id:
            from ..models import Driver
            driver = db.get(Driver, session.driver_id)
            if driver:
                who = "{} (driver)".format(driver.name)
        elif session.purpose == "nurse":
            who = "{} (nurse)".format(session.phone)
        rows.append({
            "session_id": session.id, "phone": session.phone,
            "purpose": session.purpose, "ringing": bool(session.ringing),
            "state": session.state, "language": session.language,
            "who": who,
            "about": patient.name if patient else None,
            "transcript": session.transcript or [],
            "started_at": session.started_at})
    return {"handsets": rows}


@router.get("/messages")
def messages(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = []
    for message in sim.recent_messages(db):
        # Alerts name the patient and her danger sign. Messages about someone
        # outside this worker's reach are not hers to read.
        patient = db.get(Patient, message.patient_id) if message.patient_id else None
        if patient is not None and not can_reach(patient, user):
            continue
        rows.append({"id": message.id, "to": message.to_phone,
                     "body": message.body, "kind": message.kind,
                     "status": message.status, "error": message.error,
                     "provider": message.provider, "at": message.created_at})
    return {"messages": rows}


class PressIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    # One key of a handset, or nothing at all to answer. It goes into her
    # call's transcript as it arrives, so "anything" was a way to write
    # whatever one liked into a patient's record.
    digit: Optional[str] = Field(default=None, pattern=r"^[0-9*#]$")


@router.post("/press")
async def press(body: PressIn, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    """Answer, or press a key. Routes straight into the real voice webhook."""
    from .telephony import voice

    # Checked on every key, not only when the call was placed. A call left
    # open on screen while the provider was switched would otherwise have its
    # next step -- a text to her family, a driver rung -- go out through the
    # real one.
    _stage_only(db)
    session = _call_in_reach(db, body.session_id, user)
    if session.ringing:
        sim.answer(db, session.id)
        _note(session, "answered")
        db.commit()

    data = {"sessionId": session.id, "isActive": "1",
            "dtmfDigits": body.digit or "",
            "callerNumber": session.phone,
            "destinationNumber": session.phone,
            "direction": session.direction}
    response = await voice(_Request(data), db)
    xml = response.body.decode() if hasattr(response, "body") else ""

    refreshed = db.get(CallSession, body.session_id)
    if refreshed is not None and xml:
        # Kept so a page that reloads mid-call can redraw what is being said.
        refreshed.last_xml = xml
        db.commit()
    spoken, english = _render(db, refreshed_language(db, body.session_id), xml)
    return {"xml": xml, "spoken": spoken, "english": english,
            "options": _options(refreshed, xml),
            "connecting": _connecting(db, xml),
            "state": refreshed.state if refreshed else None,
            "ended": bool(refreshed.ended_at) if refreshed else True,
            "outcome": refreshed.outcome if refreshed else None,
            # The same turn, line by line, with what each line means and the
            # clip to play for it. Everything above is kept for the old panel.
            "turn": turns.turn(db, refreshed, xml) if refreshed else None}


def _connecting(db, xml: str):
    """Who the call is being handed to, for whoever is watching.

    A <Dial> is the one thing that happens in a call and says nothing: it plays
    no audio, so the panel showed "please hold" and then a blank screen. On the
    transport path that is the whole event -- the numbers being rung in order
    are what there is to see.
    """
    import re
    from ..models import Driver

    found = re.search(r'<Dial phoneNumbers="(.*?)"', xml)
    if not found:
        return []
    out = []
    for position, number in enumerate(found.group(1).split(","), 1):
        driver = db.query(Driver).filter(Driver.phone == number.strip()).first()
        out.append({"position": position, "phone": number.strip(),
                    "name": driver.name if driver else None,
                    "vehicle": driver.vehicle_type if driver else None,
                    "community": driver.community if driver else None})
    return out


def refreshed_language(db, session_id):
    s = db.get(CallSession, session_id)
    return s.language if s else "english"


def _render(db, language: str, xml: str):
    """What she actually hears, and the English for whoever is watching.

    Two different things, and the panel used to conflate them. A <Play> is a
    recording in her language, so she hears the translated wording -- which is
    on screen only if we look up the clip's key. A <Say> is the provider's
    English voice, so she hears English and there is nothing to translate.

    Rendering them the same way is what made the coverage number abstract: on
    this screen you can see, line by line, which parts of the call reached her
    in her own language and which did not.
    """
    import re
    from ..models import Phrase

    heard, english = [], []
    for say, url in re.findall(r"<Say>(.*?)</Say>|<Play url=\"(.*?)\"", xml, re.S):
        if say:
            heard.append(say.strip())
            english.append(say.strip())
            continue
        key = url.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        row = (db.query(Phrase)
                 .filter(Phrase.language == language, Phrase.key == key).first())
        heard.append((row.translated_text if row and row.translated_text
                      else "[recording: {}]".format(key)))
        english.append((row.source_text if row and row.source_text
                        else "[recording: {}]".format(key)))

    spoken = " ".join(h for h in heard if h)
    gloss = " ".join(e for e in english if e)
    return spoken, ("" if gloss == spoken else gloss)


def _options(session, xml: str):
    """The keys that do something at this step.

    It answered 1, 2 and 9 for every question on every call, so a driver --
    who can only accept or decline -- was offered a nurse. The meaning of each
    key is in the turn; this is the bare list the old panel reads.
    """
    if session is None:
        return []
    return [digit for digit, _ in turns.options(session, xml)]


# ------------------------------------------------------------ the demo stage


@router.get("/stage")
def stage_view(patient_id: Optional[str] = None,
               db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    """Every handset in one woman's story, and what has happened so far."""
    return stage.view(db, user, patient_id)


class PatientIn(BaseModel):
    patient_id: str = Field(min_length=1, max_length=64)


# One call is placed at a time. "Is her phone free" and "ring it" are two
# steps, and two requests arriving together both saw a free phone and both
# rang it: two live calls on one handset, each answering the other's keys.
_RINGING = threading.Lock()


class CallIn(BaseModel):
    patient_id: str = Field(min_length=1, max_length=64)
    # One purpose, and it is spelt out so that a caller cannot ask this route
    # for a driver call or a hotline call with none of what goes with them.
    purpose: Literal["outreach"] = "outreach"
    include_diet: bool = False


def _may_be_rung(db: Session, patient: Patient) -> None:
    # The rules the scheduler keeps, kept here too: nobody is rung who has
    # not agreed to be, or whose pregnancy this programme is no longer
    # following.
    if patient.status != "active":
        raise HTTPException(409, "She is no longer on the active caseload.")
    if not patient.consent:
        raise HTTPException(
            409, "She has not agreed to be called. Record her consent first.")
    if stage.live_call(db, patient.phone) is not None:
        raise HTTPException(
            409, "Her phone already has a call on it. Finish or end that one "
                 "first.")


@router.post("/call")
def place_call(body: CallIn, db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    """Ring one woman now, for her check-in.

    The scheduler rings everyone who is due, which is right for a morning run
    and no use for showing one call: five handsets ring at once, each on its
    oldest overdue contact. This rings the one chosen. It is not one of her
    scheduled contacts and does not use one up.
    """
    _stage_only(db)
    patient = patient_in_reach(db, body.patient_id, user)
    with _RINGING:
        _may_be_rung(db, patient)
        session, result = tel.start_call(
            db, phone=patient.phone, patient_id=patient.id, purpose="outreach",
            language=patient.language or store.get(db, "default_language"),
            include_diet=body.include_diet)
        db.commit()
    if not result.ok:
        raise HTTPException(502, result.error or "The call could not be placed.")
    return {"session_id": session.id}


@router.post("/flash")
def flash(body: PatientIn, db: Session = Depends(get_db),
          user: User = Depends(current_user)):
    """She rings the hotline and hangs up; Mabia rings her straight back.

    On a real network the call-back waits for the ten-minute tick. Here it is
    placed at once, by the same function that tick uses, because the point is
    to see what she is asked when the handset rings.
    """
    from .telephony import place_callback

    _stage_only(db)
    patient = patient_in_reach(db, body.patient_id, user)
    with _RINGING:
        if stage.live_call(db, patient.phone) is not None:
            raise HTTPException(
                409, "Her phone already has a call on it. Finish or end that "
                     "one first.")
        owed = (db.query(CallbackRequest)
                  .filter(CallbackRequest.phone == patient.phone,
                          CallbackRequest.status == "pending").first())
        if owed is None:
            owed = CallbackRequest(phone=patient.phone, patient_id=patient.id)
            db.add(owed)
            db.flush()
        session, result = place_callback(db, owed)
        db.commit()
    if not result.ok:
        raise HTTPException(502, result.error or "The call could not be placed.")
    return {"session_id": session.id}


class HangupIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    reason: Literal["declined", "hung_up", "no_answer"] = "hung_up"
    # After she has been put through to a nurse or a driver: whether the
    # person rung picked up. Written into the story and nothing else -- the
    # platform cannot hear the far end of a dialled call, so what it does when
    # that call ends is the same either way.
    answered: Optional[bool] = None


@router.post("/hangup")
async def hangup(body: HangupIn, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    """The call ends without another key: ring-out, a decline, a hang-up.

    A network reports all three the same way -- the call is no longer active
    -- and this sends exactly that to the real webhook. So a driver who does
    not pick up is recorded as no answer and the next one rings, a check-in
    she never answered counts as an attempt, and anything she had already
    said before hanging up is kept and acted on.
    """
    from .telephony import voice

    _stage_only(db)         # as for a keypress: see press
    session = _call_in_reach(db, body.session_id, user)
    if session.ended_at is not None:
        return {"ok": True, "outcome": session.outcome}

    session.ringing = False
    _note(session, "hangup", reason=body.reason, answered=body.answered)
    db.commit()

    await voice(_Request({"sessionId": session.id, "isActive": "0",
                          "dtmfDigits": "",
                          "callerNumber": session.phone,
                          "destinationNumber": session.phone,
                          "direction": session.direction}), db)
    refreshed = db.get(CallSession, body.session_id)
    return {"ok": True, "outcome": refreshed.outcome if refreshed else None}


class UssdIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    # Everything typed so far, joined by stars, the way a network sends it:
    # "" for the first screen, then "1", then "1*2".
    text: str = Field(default="", max_length=64)


@router.post("/ussd")
async def ussd_screen(body: UssdIn, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    """The worker's own handset, dialling the USSD code.

    The real handler, asked as the signed-in worker's own number, so what
    comes back is her caseload and nobody else's. The CON and END a network
    uses to say whether the session goes on are turned into a flag.
    """
    from .telephony import ussd

    response = await ussd(_Request({"sessionId": "stage-" + body.session_id,
                                    "phoneNumber": user.phone,
                                    "text": body.text}), db)
    raw = response.body.decode()
    text = raw[4:] if raw[:4] in ("CON ", "END ") else raw
    return {"text": text, "ended": not raw.startswith("CON")}


# ------------------------------------------------------------------ voice


_MEDIA = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg"}


@router.get("/audio/{language}/{key}")
def clip(language: str, key: str, db: Session = Depends(get_db),
         user: User = Depends(current_user)):
    """The clip for one line of the script, made on the spot if need be.

    Behind sign-in, unlike /audio. That mount is public because a telephone
    network has to fetch from it, and it serves only what a real call may
    play. This one also serves clips a real call would hold back -- it is the
    only address an unreviewed machine clip has -- so it is for the page of a
    signed-in worker and nobody else.

    Only lines of the script, only languages this platform speaks: both are
    looked up, never built into a path.
    """
    try:
        path = pipeline.prepare_clip(db, language, key,
                                     timeout=tekyerema.INTERACTIVE_TIMEOUT)
    except pipeline.ClipError as exc:
        # 404 when there is nothing to wait for; 503 when a service was asked
        # and did not deliver, so the page knows a retry is worth making.
        raise HTTPException(404 if exc.missing else 503, str(exc))
    phrase = (db.query(Phrase)
                .filter(Phrase.language == language, Phrase.key == key).first())
    voice = turns.clip_voice(phrase, path)
    # The database's part is over. Give the connection back before reading the
    # file and sending it, which is the slow part and needs no database.
    db.commit()
    return Response(
        content=path.read_bytes(),
        media_type=_MEDIA.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=60",
                 "X-Mabia-Voice": voice})


@router.post("/warm")
def warm(body: PatientIn, db: Session = Depends(get_db),
         user: User = Depends(current_user)):
    """Start getting her call's clips ready. Safe to call as often as liked."""
    patient = patient_in_reach(db, body.patient_id, user)
    return warmup.start(db, patient)


# ------------------------------------------------------------------ reset


@router.post("/reset")
def reset(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Put the demo back to its first page, so the story can be told again.

    Refused anywhere that is not a demo. This deletes every patient, every
    call and every message and rebuilds the seeded caseload, which is the
    right thing to do between two showings and the worst thing that could be
    done to a programme's records. See stage.is_demo for how the two are told
    apart.
    """
    refusal = stage.why_not_a_demo(db)
    if refusal is not None:
        raise HTTPException(
            403, "This is not a demo database, so it cannot be reset. "
                 + refusal)
    wait = stage.reset_once(db)
    if wait is not None:
        raise HTTPException(
            429, "The demo was reset a moment ago. Try again in {} seconds."
                 .format(wait), headers={"Retry-After": str(wait)})
    return {"ok": True}
