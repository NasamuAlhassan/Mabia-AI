"""Tɛkyerɛma — our own language service. Translation and speech.

This is a Hugging Face Space we run ourselves
(PrinceAlhassanNasamu/tekyerema-lang), so unlike Khaya it has no quota that
replenishes in weeks, no key to lose, and no upstream we cannot fix. It is the
first route the pipeline tries; Khaya and MMS stay behind it as fallbacks.

What it serves, checked against the live Space rather than assumed:

  translate  eng <-> twi ewe hau kus dag      NLLB-600M fine-tune
  tts        twi ewe hau kus dag eng          VITS voices (Dagbani: female only)
  asr        twi ewe hau kus dag eng          the Voice bench and the demo
                                              stage only -- see below

Not covered: Frafra (Gurune) and Gonja. Those stay on Khaya and on a human
voice, exactly as before.

It is a Gradio app, so the REST shape is Gradio's: POST /gradio_api/call/<name>
returns an event id, and GET on that id returns a server-sent-event body whose
`complete` event carries the result. The Space is on shared hardware and can be
slow to wake, so the timeouts here are long on purpose -- these calls happen in
the preparation pipeline, never inside a phone call.

**Opt-in.** Nothing is called until TEKYEREMA_URL is set. There is no default
URL in code: a test run, or a developer's laptop, must never reach out to a
shared service by accident, and "unset" must keep meaning "behaves as it did".

**What is sent.** Only catalogue text -- the fixed sentences the platform says.
Never a patient's name, number or answers.

**Speech recognition is never used on a real call.** That would mean sending
a caller's voice to a third-party host, which is a consent and data-protection
decision and not a plumbing one. The keypad path stands alone without it.
asr() and to_english() exist for two things, and in both the voice belongs to
the person who pressed the button: a signed-in worker trying the service on
the Voice screen, and the demo stage, where the "woman" speaking into an
on-screen phone is the presenter. The stage's spoken answers and voice reports
(api/simulator.py) refuse to run unless the telephony provider is the
simulator, so no route exists by which a telephone call reaches this host.
And once a call or a text has left a database through a real provider, both
of those refuse too unless the operator has said the service runs on the
programme's own machine (TEKYEREMA_SELF_HOSTED=1): see self_hosted() below.

Before spoken answers are used on real calls, the recogniser has to run on
the programme's own machine: TEKYEREMA_URL pointed at a self-hosted copy of
the Space, inside the same walls as the patient records. Pointing a real
deployment at the shared hosted Space would send patients' voices to a third
party, and nothing in this file should ever make that the easy thing to do.

**Two patiences.** A batch job preparing a hundred lines can wait three
minutes for a Space that is waking up. A person who has just pressed a button
cannot, so anything interactive passes the shorter timeout and is told plainly
when the service is slow.

**Two ceilings.** Neither patience is a limit unless something enforces it,
and for a while nothing did. The result arrives as an event stream that sends
a heartbeat every few seconds, and a read timeout starts again with every
byte: a Space that only ever sent heartbeats held a caller for ever. So each
exchange has a deadline on the clock, and stops at it whatever the stream is
doing. And only a few exchanges run at once, in the whole process, because
each one occupies a worker thread: forty people pressing "say it" together
would otherwise take every thread this service has, the health check's
included. Somebody waiting at a screen is told "busy" within a couple of
seconds; a job nobody is watching waits its turn.

Quality is not guaranteed by being ours. One probe left an English word
("bloody") in a Twi sentence. Every output goes through the same validation as
Khaya's, and a speaker still has to read it before it is trusted with a patient.
"""
import base64
import json
import os
import threading
import time
from contextlib import contextmanager
from typing import Optional

import httpx

from .khaya import LanguageResult

# What the product calls a language -> what the Space calls it. Frafra and
# Gonja are absent because the Space has no model for them.
TK_CODE = {
    "dagbani": "dag",
    "kusaal": "kus",
    "twi": "twi",
    "ewe": "ewe",
    "hausa": "hau",
    "english": "eng",
}

# Long, because the Space is on shared hardware and may be waking up.
CALL_TIMEOUT = 180.0
# Short, for one line while somebody is looking at a screen. Both are for the
# whole exchange -- the request, the wait for the result, and fetching the
# clip -- measured on the clock.
INTERACTIVE_TIMEOUT = 40.0
HEALTH_TIMEOUT = 10.0
# How many exchanges with the Space this process has open at once, and how
# long somebody at a screen waits for one of those places before being told it
# is busy.
MAX_CONCURRENT = 4
BUSY_WAIT = 2.0
MAX_TEXT_CHARS = 2000      # the Space refuses TTS input longer than this
MAX_AUDIO_BYTES = 6 * 1024 * 1024   # about three minutes of telephone-rate WAV
DEFAULT_VOICE = "Female"   # Dagbani has no male voice; one choice, everywhere
DEFAULT_SPEED = 1.0

# Phrases the pipeline matches on to decide a provider is down for the whole
# batch rather than failing on one line. Kept in the messages below.
UNAVAILABLE = "Tekyerema is unavailable"
# Deliberately not "unavailable": a full queue is this service's own doing and
# clears in seconds, so it must not make a batch give the Space up for dead.
BUSY = "The language service is busy"
BUSY_MESSAGE = BUSY + " with other requests. Try again in a few seconds."

_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT)

# On the public demo anyone can sign in, and the Space is a free one that
# everything of ours shares. The limits on each route (limits.py) bound what
# one visitor can ask; this is the ceiling over all of them together, so that
# no number of visitors, and no route somebody forgot to limit, can spend the
# whole service on one demo. Off everywhere else: a programme's own batch of
# lines, and the evaluation script, are not a crowd.
PUBLIC_DEMO_HOURLY_CEILING = 1500
OVER_CEILING = BUSY + (": this demo has used its share of it for the hour. "
                       "The keypad still works. Try speech again later.")
_HOUR = 60 * 60
_RECENT_CALLS: list = []
_RECENT_GUARD = threading.Lock()


def hourly_ceiling() -> int:
    """How many exchanges an hour this process may have, or 0 for no limit."""
    raw = os.getenv("TEKYEREMA_HOURLY_CEILING", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    from ..config import public_demo
    return PUBLIC_DEMO_HOURLY_CEILING if public_demo() else 0


def _count_one() -> bool:
    """Count an exchange against the hour. False when the hour is spent."""
    ceiling = hourly_ceiling()
    if not ceiling:
        return True
    now = time.monotonic()
    with _RECENT_GUARD:
        while _RECENT_CALLS and now - _RECENT_CALLS[0] >= _HOUR:
            _RECENT_CALLS.pop(0)
        if len(_RECENT_CALLS) >= ceiling:
            return False
        _RECENT_CALLS.append(now)
        return True


class _NoSlot(Exception):
    """Every place at the Space is taken and this caller cannot wait, or the
    hour's share is spent. The message says which."""


def is_busy(error: Optional[str]) -> bool:
    """Whether a failure was "too many at once", not the Space's own."""
    return bool(error) and str(error).startswith(BUSY)


def _waiting_at_a_screen(timeout: Optional[float]) -> bool:
    """Whether the caller is a person, as opposed to a job.

    Told apart by the patience they asked for: anything at or under the
    interactive timeout is somebody watching, and gets the short queue.
    """
    return timeout is not None and timeout <= INTERACTIVE_TIMEOUT


@contextmanager
def _slot(timeout: Optional[float]):
    """One of the few places at the Space, for one exchange."""
    if not _count_one():
        raise _NoSlot(OVER_CEILING)
    if _waiting_at_a_screen(timeout):
        taken = _SLOTS.acquire(timeout=BUSY_WAIT)
    else:
        taken = _SLOTS.acquire()
    if not taken:
        raise _NoSlot()
    try:
        yield
    finally:
        _SLOTS.release()


def base_url() -> str:
    return os.getenv("TEKYEREMA_URL", "").strip().rstrip("/")


def configured() -> bool:
    return bool(base_url())


def supports(language: str) -> bool:
    return language in TK_CODE


# The service's English voice is our own model, like its other voices, and
# Mabia uses it. A deployment that would rather not can switch it off with
# TEKYEREMA_ENGLISH_VOICE=0. English is not silent without it: a real call is
# read by the phone network's own English voice, and the demo phones use the
# browser's.
ENGLISH_VOICE_OFF = (
    "The English voice of the language service is switched off for this "
    "deployment (TEKYEREMA_ENGLISH_VOICE=0). English is read by the phone "
    "network's own voice instead.")


def self_hosted() -> bool:
    """Whether the operator has said that TEKYEREMA_URL points at a copy of
    the service on the programme's own machine. Nothing checks the address:
    it is a statement by whoever runs the deployment, and it is what allows
    speech to be recognised where there are real people's records."""
    return os.getenv("TEKYEREMA_SELF_HOSTED", "").strip().lower() in (
        "1", "true", "yes", "on")


def english_voice_allowed() -> bool:
    """On unless the deployment says no."""
    return os.getenv("TEKYEREMA_ENGLISH_VOICE", "").strip().lower() not in (
        "0", "false", "no", "off")


def has_voice(language: str) -> bool:
    """Whether Mabia will ask the service to speak this language."""
    if language == "english":
        return english_voice_allowed()
    return language in TK_CODE


# The service's English recogniser does not yet write down what was said. In
# our evaluation it returned something else for every one of 58 English
# clips, and a plain "I am bleeding" still comes back as a single bracket. So
# Mabia does not listen in English: an English answer is pressed on the
# keypad, and an English voice message reaches her worker as a recording with
# no words beside it. TEKYEREMA_ENGLISH_HEARING=1 turns listening on once the
# recogniser is fixed. The Language screen still sends English to it, so
# whoever is fixing it can see what it returns.
ENGLISH_HEARING_OFF = (
    "The language service does not write down English reliably yet, so this "
    "recording was not put into words.")


def english_hearing_allowed() -> bool:
    return os.getenv("TEKYEREMA_ENGLISH_HEARING", "").strip().lower() in (
        "1", "true", "yes", "on")


def hears(language: str) -> bool:
    """Whether Mabia will ask the service to write down speech in this
    language."""
    if language == "english":
        return english_hearing_allowed()
    return language in TK_CODE


def _left(deadline: float) -> float:
    """Seconds until the deadline. Raises once it has passed."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise httpx.ReadTimeout("deadline passed")
    return remaining


def _send(method: str, url: str, timeout: float, **kwargs):
    """One request, tried a second time if the connection drops.

    The Space sits behind a shared proxy that resets idle connections, so the
    first request after a quiet spell quite often fails for no reason that has
    anything to do with the Space. Once more is enough to tell that apart from
    a service that is really down. A timeout is not retried: the wait was the
    answer, and doubling it helps nobody.
    """
    send = httpx.post if method == "post" else httpx.get
    try:
        return send(url, timeout=timeout, **kwargs)
    except httpx.TimeoutException:
        raise
    except Exception:
        return send(url, timeout=timeout, **kwargs)


def _read_events(url: str, deadline: float):
    """The event stream for one call, read until it settles or time is up.

    Returns (status, text). Raises a timeout at the deadline, and that is the
    point of reading it this way: the stream sends a heartbeat every few
    seconds, a read timeout starts afresh with each one, and so a plain GET
    with "timeout=40" waited as long as the Space cared to keep it waiting.

    The reading happens on a thread of its own so that the caller can stop
    waiting at the deadline and not merely the next time a byte arrives. The
    response is closed from here when that happens, which ends the read.
    """
    box = {"lines": [], "status": None, "error": None, "response": None}
    settled = threading.Event()

    def read():
        try:
            with httpx.stream("GET", url, timeout=_left(deadline)) as response:
                box["response"] = response
                box["status"] = response.status_code
                event = None
                for line in response.iter_lines():
                    box["lines"].append(line)
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:") and event in ("complete", "error"):
                        break       # the one event that settles it
        except Exception as exc:
            box["error"] = exc
        finally:
            settled.set()

    threading.Thread(target=read, daemon=True, name="mabia-space-read").start()
    if not settled.wait(max(0.0, deadline - time.monotonic())):
        response = box["response"]
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        raise httpx.ReadTimeout("deadline passed")
    if box["error"] is not None:
        raise box["error"]
    return box["status"], "\n".join(box["lines"])


def _events(url: str, deadline: float):
    """_read_events, tried once more if the connection drops."""
    try:
        return _read_events(url, deadline)
    except httpx.TimeoutException:
        raise
    except Exception:
        return _read_events(url, deadline)


def _why(payload) -> str:
    """What an error event said, as a sentence a person can read.

    Gradio sends the reason as an object, as a bare string, or as nothing at
    all, and the last of those used to be shown as "failed: None".
    """
    if isinstance(payload, dict):
        for field in ("error", "message", "detail", "title"):
            if payload.get(field):
                return str(payload[field])[:200]
    if isinstance(payload, str) and payload.strip():
        return payload.strip()[:200]
    return "it gave no reason, and may still be loading the model. Try again"


def _exchange(name: str, data: list, deadline: float, budget: float):
    """One Gradio call against a deadline. Returns (ok, payload_or_error).

    The caller holds a slot and owns the deadline, so that a clip -- which is
    this and then a file fetch -- is one exchange with one ceiling.
    """
    root = base_url()
    try:
        started = _send("post", "{}/gradio_api/call/{}".format(root, name),
                        _left(deadline), json={"data": data})
        if started.status_code >= 500:
            return False, "{}: HTTP {} starting {}".format(
                UNAVAILABLE, started.status_code, name)
        if started.status_code >= 400:
            return False, "Tekyerema refused {} (HTTP {})".format(
                name, started.status_code)
        event_id = (started.json() or {}).get("event_id")
        if not event_id:
            return False, "Tekyerema returned no event id for {}".format(name)

        status, text = _events(
            "{}/gradio_api/call/{}/{}".format(root, name, event_id), deadline)
    except httpx.TimeoutException:
        return False, ("{}: no answer within {:.0f} seconds. It may be waking "
                       "up; try again in a minute".format(UNAVAILABLE, budget))
    except Exception as exc:
        # The kind of failure, and not the address: this text reaches a
        # screen, and where the service runs is for the operator to know.
        return False, "{}: could not reach it ({})".format(
            UNAVAILABLE, exc.__class__.__name__)

    if (status or 0) >= 400:
        return False, "{}: HTTP {} reading {}".format(UNAVAILABLE, status, name)

    # The stream is heartbeats, then one event that settles it. An error event
    # is a failure whatever its data line holds -- including nothing.
    event = None
    for line in text.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:") and event in ("complete", "error"):
            raw = line[5:].strip()
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = raw
            if event == "complete":
                return True, payload
            return False, "Tekyerema could not finish {}: {}".format(
                name, _why(payload))
    if event == "error":
        return False, "Tekyerema could not finish {}: {}".format(name, _why(None))
    return False, "Tekyerema {} ended without a result".format(name)


def _call(name: str, data: list, timeout: Optional[float] = None):
    """One Gradio call: a place in the queue, a deadline, and the exchange."""
    budget = timeout or CALL_TIMEOUT
    try:
        with _slot(timeout):
            return _exchange(name, data, time.monotonic() + budget, budget)
    except _NoSlot as full:
        return False, str(full) or BUSY_MESSAGE


def health() -> dict:
    """Is it configured, and does it answer? Used by the status screen."""
    if not configured():
        return {"configured": False, "reachable": False, "url": None}
    # Short: this runs when someone opens the status screen, and a Space that
    # is asleep should read as "not reachable right now", not as a hung page.
    ok, payload = _call("health", [], timeout=HEALTH_TIMEOUT)
    info = None
    if ok and isinstance(payload, list) and payload:
        try:
            info = json.loads(payload[0]) if isinstance(payload[0], str) else payload[0]
        except ValueError:
            info = None
    return {"configured": True, "reachable": ok, "url": base_url(),
            "languages": (info or {}).get("languages") if isinstance(info, dict) else None,
            # Could not be asked, which is not the same as did not answer: the
            # places at the Space were all taken by this service's own work.
            "busy": (not ok) and is_busy(payload),
            "error": None if ok else payload}


def translate(text: str, language: str,
              timeout: Optional[float] = None) -> LanguageResult:
    """English into a Ghanaian language."""
    code = TK_CODE.get(language)
    if code is None:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema has no model for {}.".format(language))
    if code == "eng":
        return LanguageResult(True, text=text, provider="source")
    if not configured():
        return LanguageResult(False, provider="tekyerema",
                              error="No TEKYEREMA_URL set.")
    if len(text) > MAX_TEXT_CHARS:
        return LanguageResult(False, provider="tekyerema",
                              error="Text is too long to translate in one call.")

    ok, payload = _call("translate", [text, "eng", code], timeout)
    if not ok:
        return LanguageResult(False, provider="tekyerema", error=payload)
    try:
        body = payload[0]
        result = json.loads(body) if isinstance(body, str) else body
        out = (result or {}).get("translation")
        covered = (result or {}).get("covered", True)
    except Exception:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema returned a body we could not read.")
    # `covered: false` means it passed the text through untouched because it
    # has no model for the pair. That is not a translation.
    if not covered:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema does not cover eng->{}.".format(code))
    if not isinstance(out, str) or not out.strip():
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema returned an empty translation.")
    return LanguageResult(True, text=out.strip(), provider="tekyerema")


def to_english(text: str, language: str,
               timeout: Optional[float] = None) -> LanguageResult:
    """A Ghanaian language into English: the other direction of translate().

    For reading back what was heard -- a worker's own voice on the bench, the
    presenter's on the demo stage. The same rule as asr() applies, because
    what is sent here is the words somebody spoke: nothing a patient says on a
    real call comes this way. See the note at the top of this file.
    """
    code = TK_CODE.get(language)
    if code is None:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema has no model for {}.".format(language))
    if code == "eng":
        return LanguageResult(True, text=text, provider="source")
    if not configured():
        return LanguageResult(False, provider="tekyerema",
                              error="No TEKYEREMA_URL set.")
    if not (text or "").strip():
        return LanguageResult(False, provider="tekyerema",
                              error="There were no words to translate.")
    if len(text) > MAX_TEXT_CHARS:
        return LanguageResult(False, provider="tekyerema",
                              error="Text is too long to translate in one call.")

    ok, payload = _call("translate", [text, code, "eng"], timeout)
    if not ok:
        return LanguageResult(False, provider="tekyerema", error=payload)
    try:
        body = payload[0]
        result = json.loads(body) if isinstance(body, str) else body
        out = (result or {}).get("translation")
        covered = (result or {}).get("covered", True)
    except Exception:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema returned a body we could not read.")
    if not covered:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema does not cover {}->eng.".format(code))
    if not isinstance(out, str) or not out.strip():
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema returned an empty translation.")
    return LanguageResult(True, text=out.strip(), provider="tekyerema")


def synthesise(text: str, language: str,
               timeout: Optional[float] = None) -> LanguageResult:
    """Text into speech, as WAV bytes. The English voice can be switched off
    for a deployment: see ENGLISH_VOICE_OFF."""
    code = TK_CODE.get(language)
    if code is None:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema has no voice for {}.".format(language))
    if not has_voice(language):
        return LanguageResult(False, provider="tekyerema",
                              error=ENGLISH_VOICE_OFF)
    if not configured():
        return LanguageResult(False, provider="tekyerema",
                              error="No TEKYEREMA_URL set.")
    if len(text) > MAX_TEXT_CHARS:
        return LanguageResult(False, provider="tekyerema",
                              error="Text is too long to speak in one call.")

    # One place in the queue and one deadline for the whole clip: asking for
    # it, waiting for it, and fetching the file it names.
    budget = timeout or CALL_TIMEOUT
    try:
        with _slot(timeout):
            return _clip(text, code, time.monotonic() + budget, budget)
    except _NoSlot as full:
        return LanguageResult(False, provider="tekyerema",
                              error=str(full) or BUSY_MESSAGE)


def _clip(text: str, code: str, deadline: float, budget: float) -> LanguageResult:
    # Four arguments, which is what tts_voice takes. A fifth used to be sent;
    # the Space ignored it, and would have stopped ignoring it the day that
    # endpoint grew a real fifth parameter.
    ok, payload = _exchange("tts_voice",
                            [text, code, DEFAULT_VOICE, DEFAULT_SPEED],
                            deadline, budget)
    if not ok:
        return LanguageResult(False, provider="tekyerema", error=payload)

    path: Optional[str] = None
    try:
        first = payload[0]
        path = first.get("path") if isinstance(first, dict) else None
    except Exception:
        path = None
    if not path:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema returned no audio file.")

    # Built from the returned path and our own configured host, never from the
    # URL the response supplies: the host we fetch from is not something a
    # response gets to choose.
    try:
        audio = _send("get", "{}/gradio_api/file={}".format(base_url(), path),
                      _left(deadline))
    except Exception as exc:
        return LanguageResult(False, provider="tekyerema",
                              error="{}: could not fetch audio ({})".format(
                                  UNAVAILABLE, exc.__class__.__name__))
    if audio.status_code != 200 or not audio.content:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema audio fetch returned HTTP {}".format(
                                  audio.status_code))
    return LanguageResult(True, audio=audio.content, provider="tekyerema")


def asr(audio: bytes, language: str,
        timeout: Optional[float] = None) -> LanguageResult:
    """Speech into text. WAV in, the words out.

    For the Voice bench, where a worker tries the service with her own voice,
    and for the demo stage, where the voice is the presenter's. Nothing on a
    real call comes here -- see the note at the top of this file.
    """
    code = TK_CODE.get(language)
    if code is None:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema cannot hear {}.".format(language))
    if not configured():
        return LanguageResult(False, provider="tekyerema",
                              error="No TEKYEREMA_URL set.")
    # The Space reads the bytes with a WAV decoder and fails obscurely on
    # anything else, and a browser's own recorder produces webm.
    if not audio or audio[:4] != b"RIFF":
        return LanguageResult(False, provider="tekyerema",
                              error="The language service hears WAV only. "
                                    "Save the recording as WAV and try again.")
    if len(audio) > MAX_AUDIO_BYTES:
        return LanguageResult(False, provider="tekyerema",
                              error="That recording is too long to hear in "
                                    "one go. Keep it under three minutes.")

    ok, payload = _call("asr_b64",
                        [base64.b64encode(audio).decode("ascii"), code], timeout)
    if not ok:
        return LanguageResult(False, provider="tekyerema", error=payload)
    try:
        heard = payload[0]
        # A bare string today. An object with a `text` field is accepted too,
        # because that is the shape every other endpoint here answers in.
        if isinstance(heard, str) and heard.lstrip().startswith("{"):
            heard = (json.loads(heard) or {}).get("text", "")
        elif isinstance(heard, dict):
            heard = heard.get("text", "")
    except Exception:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema returned a body we could not read.")
    if not isinstance(heard, str):
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema returned a body we could not read.")
    return LanguageResult(True, text=heard.strip(), provider="tekyerema")
