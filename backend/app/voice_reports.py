"""A message she left in her own words, and what becomes of it.

The keypad asks five questions and takes a 1 or a 2. A woman who wants to say
"my waters broke in the night and the baby has gone quiet" has no key for it.
On the demo stage she can say it: the recording is put into words in her
language and the words into English, and both are read for danger signs --
her own words from a table of words in her language (her_words.py), the
English by the rules in understanding.py. A sign found either way is named,
and each one says which way it was found. Her own words are read even when
the translation fails; the English is a gloss for her health worker and a
second chance of catching the sign, no more.

Four things hold whatever the machine makes of it.

**Her message always reaches her health worker.** With a sign, without one,
and when the recording could not be put into words at all. The recording is
written to disk before any service is asked anything, so a recogniser that is
down loses nothing: the worker is told there is a message and can listen to
it. "No danger sign was recognised" is a statement about the machine.

**A machine's reading is not a clinical fact.** The signs found are written on
the message, not into her record as an observation. A red sign raises an
emergency through the same function a keypad answer does, and that emergency
waits for a health worker's confirmation exactly as a keypad one waits:
nothing is sent to her family and no driver is rung until a person has
listened and agreed. If the worker cancels it, nothing of it stays in her
risk.

**The recording is hers.** It is kept beside the other machine audio, outside
the repository and outside the public /audio address, and served only to a
signed-in worker who can reach her record.

**The demo stage only.** The recogniser is a hosted service, and nothing a
patient says on a real call is ever sent to one (see the note at the top of
language/tekyerema.py). The route that calls this refuses unless the telephony
provider is the simulator, where the voice is the presenter's. Before spoken
messages are taken on real calls, the recogniser has to run on the programme's
own machine: TEKYEREMA_URL pointed at a self-hosted copy.
"""
import datetime as dt
import os
import re
import uuid
from pathlib import Path
from typing import List, Optional

from . import events as ev
from . import her_words, services, understanding
from .config import public_demo
from .language import pipeline
from .language.listening import Heard
from .models import Emergency, Event, Message, Patient

FOLDER = "_voice_reports"

# The stage keeps this many recordings and lets the oldest go. A public demo
# that anyone can speak into would otherwise fill its disk; a message whose
# recording has gone still shows its words, and says the sound is not kept.
MAX_KEPT = 50

# On the public demo the sign-in is published, so "a signed-in worker who can
# reach her record" is anybody. A recording made there is kept for a quarter
# of an hour, which is long enough to show a health worker listening to it
# and short enough that a visitor's voice is not left for the next visitors.
# The words stay on the message; the sound goes.
PUBLIC_DEMO_MINUTES = 15

TRANSCRIBED = "transcribed"
NOT_TRANSLATED = "not_translated"
NOT_TRANSCRIBED = "not_transcribed"

_EVENT_ID = re.compile(r"^[0-9a-fA-F-]{8,64}$")


# ------------------------------------------------------------ the recording


def folder() -> Path:
    return pipeline.machine_root() / FOLDER


def audio_path(event_id: str) -> Optional[Path]:
    """Where the recording for one message is kept, or None for an id that
    is not one of ours. The id is checked before it goes anywhere near a
    path: an event can arrive from a worker's device carrying any id."""
    if not event_id or not _EVENT_ID.match(str(event_id)):
        return None
    return folder() / "{}.wav".format(event_id)


def _too_old(path: Path) -> bool:
    """Whether a recording has outstayed the public demo's quarter hour."""
    if not public_demo():
        return False
    try:
        age = dt.datetime.now().timestamp() - path.stat().st_mtime
    except OSError:
        return False
    return age > PUBLIC_DEMO_MINUTES * 60


def kept_audio(event_id: str) -> Optional[Path]:
    """The recording for one message if it is still kept, or None. One that
    has outstayed its time on the public demo is deleted on the way."""
    path = audio_path(event_id)
    if path is None or not path.is_file():
        return None
    if _too_old(path):
        forget(event_id)
        return None
    return path


def forget(event_id: str) -> None:
    """Delete one recording: a message that was never filed, or one whose
    time on the public demo is up."""
    path = audio_path(event_id)
    try:
        if path is not None and path.is_file():
            path.unlink()
    except OSError:
        pass


def audio_url(event_id: str) -> Optional[str]:
    """Where a signed-in worker's page fetches the recording, if it is kept."""
    if kept_audio(event_id) is None:
        return None
    return "/api/voice-reports/{}/audio".format(event_id)


def save_audio(event_id: str, data: bytes) -> Path:
    """Write the recording down, whole or not at all, before anything else."""
    path = audio_path(event_id)
    if path is None:
        raise ValueError("not a voice report id")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name("{}.{}{}".format(path.name, uuid.uuid4().hex[:8],
                                              pipeline.PARTIAL))
    try:
        partial.write_bytes(data)
        os.replace(str(partial), str(path))
    finally:
        if partial.exists():
            try:
                partial.unlink()
            except OSError:
                pass
    _let_the_oldest_go()
    return path


def _let_the_oldest_go() -> None:
    try:
        kept = sorted(folder().glob("*.wav"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    going = list(kept[:-MAX_KEPT]) if len(kept) > MAX_KEPT else []
    going += [path for path in kept if path not in going and _too_old(path)]
    for path in going:
        try:
            path.unlink()
        except OSError:
            pass


def forget_all() -> int:
    """Delete every kept recording. For the demo's reset, which has just
    deleted the messages they belong to."""
    gone = 0
    try:
        paths = list(folder().glob("*.wav"))
    except OSError:
        return 0
    for path in paths:
        try:
            path.unlink()
            gone += 1
        except OSError:
            pass
    return gone


# ------------------------------------------------------------ filing it


def _alerts_about(db, patient: Patient) -> int:
    return (db.query(Message)
              .filter(Message.patient_id == patient.id,
                      Message.kind.in_(["red_alert", "alert"])).count())


def file(db, patient: Patient, event_id: str, heard: Heard, *,
         seconds: Optional[float] = None, sample: Optional[str] = None,
         said: Optional[str] = None, actor_id: str = "system",
         received_at: Optional[dt.datetime] = None) -> dict:
    """Put one message on her record and make sure her worker knows.

    `heard` is whatever listening managed: all of it, the words without the
    English, or nothing. The recording is already on disk under `event_id`.
    Returns the message as the worker will see it (see view()).

    Nothing is committed here; the caller owns the transaction, so the
    message, the emergency and the texts land together or not at all.
    """
    # Her own words first, then the English of them; a sign named either way
    # is named. With no English at all her words are still read.
    signs = understanding.read_message(heard.text, heard.language,
                                       heard.english)
    # A danger word heard right after a word for "not". Nothing is raised
    # for it, and the worker is shown it, so a denial read wrongly is seen.
    denied = understanding.said_with_not(heard.text, heard.language, signs)
    if heard.english:
        status = TRANSCRIBED
    elif heard.text:
        status = NOT_TRANSLATED
    else:
        status = NOT_TRANSCRIBED

    alerts_before = _alerts_about(db, patient)
    emergency = None
    red = understanding.red_signs(signs)
    if red:
        # Red first, then whatever else she mentioned, so the worker's text
        # names the sign that made it urgent.
        codes = ["sign." + code for code in red] + [
            "sign." + s["code"] for s in signs if s["code"] not in red]
        emergency = services.raise_emergency(db, patient, codes,
                                             source="voice")

    # Her worker is told about every message. If the emergency above already
    # texted her -- a new case, or a new sign on an open one -- that is the
    # telling. Otherwise say so now: nothing recognised, an amber sign only,
    # a sign her open case already names, or a recording with no words.
    notified = _alerts_about(db, patient) > alerts_before
    if not notified:
        notified = services.voice_message_left(
            db, patient, [s["code"] for s in signs],
            transcribed=status != NOT_TRANSCRIBED)

    payload = {
        "heard": heard.text,
        "english": heard.english,
        "language": heard.language,
        "signs": signs,
        # Not "denied": on a keypad answer that key is a list of codes.
        "denied_words": denied,
        # Written here so her record's own timeline can play it. Every other
        # screen is given the address worked out afresh: see view().
        "audio_url": audio_url(event_id),
        "status": status,
        "error": heard.error,
        "provider": heard.provider,
        "ms": {"hear": heard.hear_ms, "translate": heard.translate_ms,
               "total": heard.ms},
        "audio_seconds": round(seconds, 2) if seconds is not None else None,
        "source": "sample" if sample else "recording",
        "sample": sample,
        "said": said,
        "emergency_id": emergency.id if emergency is not None else None,
        "worker_notified": bool(notified),
        "rules_version": understanding.RULES_VERSION,
        "words_version": her_words.version(),
    }
    # append, not record: this event is not part of the fold, so there is no
    # state to refresh, and raise_emergency has refreshed it already if it
    # changed anything.
    #
    # Stamped with when the recording arrived, not when the service finished
    # with it, so that her record reads in the order things happened: she
    # spoke, and then an emergency was raised.
    event = ev.append(db, patient_id=patient.id, actor_id=actor_id,
                      event_type=ev.VOICE_REPORT, payload=payload,
                      event_id=event_id, occurred_at=received_at)
    db.flush()
    return view(event)


# ------------------------------------------------------------ reading it back


def view(event: Event) -> dict:
    """One message as a worker's page is given it.

    The first five fields are the ones every screen shows -- what was heard,
    what it means, in which language, which signs, and where to listen. The
    address is worked out from the event's id here and never read from the
    payload, so a payload written somewhere else cannot point a page at it.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}

    def words(value):
        # Only ever text. Every screen prints these two as they are, and a
        # payload that held anything else once took the whole page down.
        return value if isinstance(value, str) else None
    # `via` says which reading found the sign. A message filed before her own
    # words were read has none, and was found in the English.
    signs = [{"code": s.get("code"), "label": s.get("label"),
              "severity": s.get("severity"), "matched": s.get("matched"),
              "via": s.get("via") or understanding.ENGLISH,
              "word": s.get("word"), "means": s.get("means"),
              "english_matched": s.get("english_matched")}
             for s in (payload.get("signs") or []) if isinstance(s, dict)]
    stored = payload.get("denied_words")
    denied = [{"code": d.get("code"), "label": d.get("label"),
               "word": d.get("word"), "means": d.get("means"),
               "denied_by": d.get("denied_by")}
              for d in (stored if isinstance(stored, list) else [])
              if isinstance(d, dict) and isinstance(d.get("word"), str)
              and isinstance(d.get("denied_by"), str)]
    return {
        "heard": words(payload.get("heard")),
        "english": words(payload.get("english")),
        "language": words(payload.get("language")),
        "signs": signs,
        "denied_words": denied,
        "audio_url": audio_url(event.event_id),
        "event_id": event.event_id,
        "at": event.occurred_at,
        "status": payload.get("status") or (
            TRANSCRIBED if payload.get("english") else NOT_TRANSCRIBED),
        "error": payload.get("error"),
        "provider": payload.get("provider"),
        "ms": payload.get("ms"),
        "audio_seconds": payload.get("audio_seconds"),
        "source": payload.get("source"),
        "sample": payload.get("sample"),
        "emergency_id": payload.get("emergency_id"),
        "worker_notified": payload.get("worker_notified"),
    }


def for_patient(db, patient_id: str, limit: int = 20) -> List[dict]:
    """Her spoken messages, newest first."""
    rows = (db.query(Event)
              .filter(Event.patient_id == patient_id,
                      Event.event_type == ev.VOICE_REPORT)
              .order_by(Event.occurred_at.desc(), Event.event_id.desc())
              .limit(limit).all())
    return [view(row) for row in rows]


def for_emergency(db, emergency: Emergency) -> List[dict]:
    """The spoken messages behind one emergency, newest first: the one that
    raised it, and any she left while it was open that named a red sign."""
    if emergency is None:
        return []
    return [row for row in for_patient(db, emergency.patient_id, limit=50)
            if row.get("emergency_id") == emergency.id]


def event_for(db, event_id: str) -> Optional[Event]:
    """The message with this id, or None if it is not a voice message."""
    if audio_path(event_id) is None:
        return None
    event = db.get(Event, event_id)
    if event is None or event.event_type != ev.VOICE_REPORT:
        return None
    return event
