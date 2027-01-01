"""The simulator: ringing handsets on screen, and every message the platform sent.

The point is that this drives the *same* webhook as a real call. Nothing here is
a mock of the IVR -- it is the IVR, reached from a browser instead of a handset.
"""
import datetime as dt
import threading
import time
from typing import Dict, Literal, Optional

from fastapi import (APIRouter, Depends, File, Form, HTTPException, Request,
                     Response, UploadFile)
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import limits
from .. import settings_store as store
from .. import stage, voice_reports
from ..db import get_db
from ..ids import uuid7
from ..language import (listening, pipeline, samples, tekyerema, warmup, wav,
                        yesno)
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
    return await _key(db, session, body.digit)


async def _key(db: Session, session: CallSession, digit: Optional[str]) -> dict:
    """One key into the real voice webhook, and the turn that came back.

    The one way a call on the stage moves. A key pressed on screen comes
    through here, and so does an answer she gave aloud once it has been
    understood as a yes or a no: from this line on the two are the same
    event, which is why a spoken answer can do nothing a keypress could not.
    """
    from .telephony import voice

    session_id = session.id
    data = {"sessionId": session_id, "isActive": "1",
            "dtmfDigits": digit or "",
            "callerNumber": session.phone,
            "destinationNumber": session.phone,
            "direction": session.direction}
    response = await voice(_Request(data), db)
    xml = response.body.decode() if hasattr(response, "body") else ""

    refreshed = db.get(CallSession, session_id)
    if refreshed is not None and xml:
        # Kept so a page that reloads mid-call can redraw what is being said.
        refreshed.last_xml = xml
        db.commit()
    return _turn_now(db, session_id, refreshed, xml)


def _turn_now(db: Session, session_id: str, refreshed: Optional[CallSession],
              xml: str) -> dict:
    """What the page is sent after a step: the turn, every way it is read."""
    spoken, english = _render(db, refreshed_language(db, session_id), xml)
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


# ---------------------------------------------------------- her own voice
#
# Two things a woman can do aloud on the demo stage: answer a yes/no question
# of her call, and leave a message in her own words.
#
# **The demo stage only, and that is a privacy rule, not a convenience.** The
# recogniser is a hosted service. Nothing a patient says on a real call is
# ever sent to one: see the note at the top of language/tekyerema.py. On the
# stage the voice is the presenter's own, sent because they pressed a button.
# So both routes refuse, in a plain sentence, unless the telephony provider is
# the simulator -- and before spoken answers are used on real calls the
# recogniser has to run on the programme's own machine, with TEKYEREMA_URL
# pointed at a self-hosted copy.
#
# Both work on the public demo, and are bounded there as everywhere: WAV only,
# a few seconds long by our own measure of it (language/wav.py), a megabyte at
# most (and the 6 MB ceiling on every request body before that), a handful of
# tries per worker per five minutes, and every call to the language service
# through its few shared places and its deadlines.

SAY_MAX_SECONDS = 10.0
REPORT_MAX_SECONDS = 25.0
# The page records 16 kHz mono, which is 0.8 MB for the longest message.
VOICE_LIMIT_BYTES = 1024 * 1024

VOICE_WINDOW_SECONDS = 5 * 60
SAY_PER_WINDOW = 40
REPORTS_PER_WINDOW = 12

_VOICE_USES: Dict[tuple, list] = {}
_VOICE_USES_GUARD = threading.Lock()


def _voice_on_stage_only(db: Session) -> None:
    if not stage.enabled(db):
        raise HTTPException(
            409, "Speech is recognised on the demo stage only, where the "
                 "voice is the presenter's. The recogniser is a hosted "
                 "service, and nothing a patient says on a real call is sent "
                 "to one. Switch the telephony provider to Simulator in "
                 "Setup to use the stage.")
    if stage.real_people_here(db) and not tekyerema.self_hosted():
        # The provider being the simulator today is a setting. Calls or texts
        # that once left through a real one are a fact: these are people's
        # records, and a voice filed on one of them is not a demonstration.
        raise HTTPException(
            409, "Calls or texts from this database have gone out to real "
                 "phones, so these are real people's records. Speech is "
                 "not sent to a hosted recogniser from here. Run the "
                 "language service on the programme's own machine and set "
                 "TEKYEREMA_SELF_HOSTED=1 to use it.")


def _not_too_often(user: User, what: str, most: int,
                   request: Optional[Request] = None) -> None:
    """A few tries per worker per five minutes, then a wait.

    Each try is up to four calls to a language service that everyone on this
    deployment shares. Counted in memory, per signed-in worker, and on the
    public demo per caller as well, because the visitors there share a
    handful of accounts: see limits.py. The language bench has a count of its
    own (api/language.py), and the service client has a ceiling over all of
    them on the public demo (tekyerema.py).
    """
    limits.not_too_often(
        _VOICE_USES, _VOICE_USES_GUARD, user, what, most, request,
        message="That is a lot of recordings in a few minutes. Try again in "
                "{} seconds, or use the keypad.")


async def _recording(file: UploadFile, longest: float):
    """The uploaded recording, if it is a WAV of a sensible length.

    Read in pieces and stopped at the limit, then measured by its own header
    before a byte of it is sent anywhere or kept.
    """
    chunks, total = [], 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > VOICE_LIMIT_BYTES:
            raise HTTPException(
                400, "That recording is too large. Keep it under {} seconds."
                     .format(int(longest)))
        chunks.append(chunk)
    data = b"".join(chunks)
    clip = wav.describe(data)
    if clip is None:
        raise HTTPException(
            400, "The recording has to be a WAV file. A browser's own "
                 "recorder makes webm; convert it to WAV before sending.")
    if clip.seconds <= 0:
        raise HTTPException(400, "The recording is empty.")
    if clip.seconds > longest:
        raise HTTPException(
            400, "That recording is {} seconds long. Keep it under {}."
                 .format(int(round(clip.seconds)), int(longest)))
    # Only what was measured is kept or sent on: a header can describe one
    # second of sound and be followed by minutes of it.
    return wav.only_the_clip(data, clip), clip


def _one_of(file: Optional[UploadFile], sample: Optional[str]) -> None:
    if (file is None) == (not sample):
        raise HTTPException(
            400, "Send either a recording (file) or the name of a sample, "
                 "not both and not neither.")


async def _sample(language: str, name: str):
    """A sample clip in her language: (bytes, what is known about it)."""
    try:
        path, about = await run_in_threadpool(samples.prepare, language, name)
    except samples.SampleError as exc:
        raise HTTPException(exc.status, str(exc))
    return path.read_bytes(), about


def _language_name(language: str) -> str:
    return (language or "").replace("_", " ").title()


def _must_hear(language: str) -> None:
    """Refuse, plainly, when there is no recogniser to send her voice to."""
    if not tekyerema.supports(language):
        raise HTTPException(
            409, "The language service has no recogniser for {} yet. Use the "
                 "keypad.".format(_language_name(language)))
    if not tekyerema.hears(language):
        raise HTTPException(
            409, "The language service does not write down {} reliably yet, "
                 "so Mabia does not listen in it. Use the keypad.".format(
                     _language_name(language)))
    if not tekyerema.configured():
        raise HTTPException(
            503, "No language service is configured here, so speech cannot "
                 "be recognised. Use the keypad.")


@router.post("/say")
async def say(request: Request,
              session_id: str = Form(..., min_length=1, max_length=64),
              file: Optional[UploadFile] = File(default=None),
              sample: Optional[str] = Form(default=None, max_length=8),
              db: Session = Depends(get_db),
              user: User = Depends(current_user)):
    """She answers a yes/no question of her call aloud instead of pressing.

    The recording is recognised in the call's language, and if it is plainly
    a yes or plainly a no the call moves on exactly as the matching key would
    have moved it -- through the same function a keypress goes through. If it
    is not plain, nothing moves: the same turn comes back with
    heard.understood null, and the phone says it did not understand and she
    presses 1 or 2. A machine's guess is never recorded as her answer.

    `sample` ("yes" or "no") is for a hall with no microphone: the word from
    this platform's own table is spoken by the language service and that clip
    takes the very same path. See language/samples.py.
    """
    _voice_on_stage_only(db)
    session = _call_in_reach(db, session_id, user)
    if session.ended_at is not None:
        raise HTTPException(409, "That call has ended.")
    if session.ringing:
        raise HTTPException(409, "Her phone is still ringing. Answer it first.")
    if not turns.yes_no(session, session.last_xml):
        raise HTTPException(
            409, "This step of the call is not a yes or no question, so it "
                 "cannot be answered aloud. Use the keypad.")
    language = session.language or "english"
    _must_hear(language)
    _one_of(file, sample)
    if sample and sample not in samples.ANSWERS:
        raise HTTPException(400, "A sample answer is \"yes\" or \"no\".")

    # A recording that is refused for what it is does not use up a try:
    # looking at one costs next to nothing (a megabyte at most, and a header
    # of a few dozen chunks at most). A try is what reaches the service.
    about = None
    if file is not None:
        audio, _ = await _recording(file, SAY_MAX_SECONDS)
        _not_too_often(user, "say", SAY_PER_WINDOW, request)
    else:
        _not_too_often(user, "say", SAY_PER_WINDOW, request)
        audio, about = await _sample(language, sample)

    # The question she is answering, so that an answer which arrives after
    # the call has moved on is not given to a different question.
    asked = session.last_xml
    # Nothing is written while the service listens; do not hold a connection.
    db.commit()
    heard = await run_in_threadpool(listening.listen, audio, language)
    if heard.failed:
        raise HTTPException(listening.status_for(heard.error),
                            heard.error or "The recording could not be heard.")

    decision = yesno.decide(heard.text or "", language, heard.english)
    said = heard.to_dict()
    said.update({
        "understood": decision.understood,
        "evidence": decision.evidence(),
        "sample": about is not None,
        # Her own recording is already on the page that sent it. A sample is
        # fetched, so the page can play it before showing what was heard.
        "audio_url": (samples_path(language, sample) if about is not None
                      else None),
        "said": about.get("text") if about is not None else None,
    })

    session = _call_in_reach(db, session_id, user)
    if (session.ended_at is not None or session.last_xml != asked
            or not stage.enabled(db)):
        raise HTTPException(
            409, "The call moved on while the answer was being recognised, "
                 "so it was not used.")

    _note(session, "spoken", understood=decision.understood,
          text=heard.text, english=heard.english, language=language,
          sample=about is not None)
    db.commit()
    if decision.digit is None:
        body = _turn_now(db, session_id, session, session.last_xml or "")
    else:
        body = await _key(db, session, decision.digit)
    body["heard"] = said
    return body


def samples_path(language: str, name: str) -> str:
    return "/api/simulator/samples/{}/{}".format(language, name)


@router.get("/voice-samples")
def voice_samples(language: Optional[str] = None,
                  user: User = Depends(current_user)):
    """The sample messages the stage can play in place of a recording. Given
    a language, none where there is no voice to read them in it, and none
    where Mabia does not listen in it: a sample nobody writes down shows
    nothing."""
    if language and not (tekyerema.has_voice(language)
                         and tekyerema.hears(language)):
        return []
    return samples.messages()


@router.get("/samples/{language}/{name}")
def sample_clip(language: str, name: str,
                user: User = Depends(current_user)):
    """A sample clip that has already been made: the machine voice saying a
    sample answer or message in one language. Behind sign-in like every other
    clip a real call would not play. Never makes one: that is what the two
    routes above do, within their limits."""
    path = samples.clip_path(language, name)
    if path is None:
        raise HTTPException(404, "No such sample")
    return Response(content=path.read_bytes(), media_type="audio/wav",
                    headers={"Cache-Control": "private, max-age=60",
                             "X-Content-Type-Options": "nosniff",
                             "X-Mabia-Voice": "machine"})


@router.post("/voice-report")
async def voice_report(request: Request,
                       patient_id: str = Form(..., min_length=1, max_length=64),
                       file: Optional[UploadFile] = File(default=None),
                       sample: Optional[str] = Form(default=None,
                                                    max_length=40),
                       db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    """She leaves a message in her own words.

    Recognised in her language, translated into English, read for danger
    signs by rules anyone can read (understanding.py) -- and delivered to her
    health worker whatever comes of that. A red sign raises an emergency that
    waits for the worker's confirmation, like a keypad report. No sign, or a
    recording that could not be put into words, is still on her record and
    her worker is still told. See voice_reports.py.
    """
    _voice_on_stage_only(db)
    patient = patient_in_reach(db, patient_id, user)
    _one_of(file, sample)
    language = patient.language or store.get(db, "default_language") or "english"

    about, key = None, None
    if file is None:
        key = sample
        if samples.message(key) is None:
            raise HTTPException(404, "There is no sample message by that name.")
    if file is not None:
        audio, clip = await _recording(file, REPORT_MAX_SECONDS)
        _not_too_often(user, "voice-report", REPORTS_PER_WINDOW, request)
    else:
        _not_too_often(user, "voice-report", REPORTS_PER_WINDOW, request)
        audio, about = await _sample(language, key)
        clip = wav.describe(audio)

    # On disk before anything else is tried, so that nothing after this line
    # can lose what she said.
    event_id = uuid7()
    received_at = dt.datetime.utcnow()
    await run_in_threadpool(voice_reports.save_audio, event_id, audio)

    patient_id = patient.id
    # Which database this is, before the wait. "Start again" rebuilds it, and
    # the seeded women keep their ids, so without this a message recognised
    # across a reset would be filed on the fresh copy of her record.
    before = store.epoch(db)
    db.commit()
    heard = await run_in_threadpool(listening.listen, audio, language)

    if store.epoch(db) != before:
        await run_in_threadpool(voice_reports.forget, event_id)
        raise HTTPException(
            409, "The demo was put back to the start while the message was "
                 "being recognised, so it was not kept.")
    patient = patient_in_reach(db, patient_id, user)
    if not stage.enabled(db):
        # The provider was switched while the service listened. The texts
        # this is about to send would go out through the real one.
        await run_in_threadpool(voice_reports.forget, event_id)
        raise HTTPException(
            409, "The telephony provider was changed while the message was "
                 "being recognised, so it was not delivered.")
    report = voice_reports.file(
        db, patient, event_id, heard,
        seconds=clip.seconds if clip is not None else None,
        sample=key, said=about.get("text") if about is not None else None,
        actor_id=user.id, received_at=received_at)
    db.commit()

    said = heard.to_dict()
    said.update({"sample": about is not None,
                 "audio_url": report["audio_url"],
                 "said": about.get("text") if about is not None else None})
    return {"heard": said,
            "signs": report["signs"],
            "denied_words": report["denied_words"],
            "emergency_id": report["emergency_id"],
            "event_id": event_id,
            "audio_url": report["audio_url"],
            "status": report["status"],
            "worker_notified": report["worker_notified"]}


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
    # The rebuilt database has a new id (the seed gives it one), so a browser
    # holding the old caseload offline can tell it is from before the reset.
    return {"ok": True, "epoch": store.epoch(db)}
