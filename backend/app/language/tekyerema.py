"""Tɛkyerɛma — our own language service. Translation and speech.

This is a Hugging Face Space we run ourselves
(PrinceAlhassanNasamu/tekyerema-lang), so unlike Khaya it has no quota that
replenishes in weeks, no key to lose, and no upstream we cannot fix. It is the
first route the pipeline tries; Khaya and MMS stay behind it as fallbacks.

What it serves, checked against the live Space rather than assumed:

  translate  eng <-> twi ewe hau kus dag      NLLB-600M fine-tune
  tts        twi ewe hau kus dag eng          VITS voices (Dagbani: female only)
  asr        twi ewe hau kus dag eng          the Voice bench only -- see below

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

**Speech recognition is never used on a call.** That would mean sending a
caller's voice to a third-party host, which is a consent and data-protection
decision and not a plumbing one. The keypad path stands alone without it.
asr() exists for one thing: a signed-in worker trying the service on the Voice
screen with her own voice, which is hers to send.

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


class _NoSlot(Exception):
    """Every place at the Space is taken, and this caller cannot wait."""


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
        return False, "{}: could not reach {} ({})".format(
            UNAVAILABLE, root, exc.__class__.__name__)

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
    except _NoSlot:
        return False, BUSY_MESSAGE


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


def synthesise(text: str, language: str,
               timeout: Optional[float] = None) -> LanguageResult:
    """Text into speech, as WAV bytes. English is a language here too."""
    code = TK_CODE.get(language)
    if code is None:
        return LanguageResult(False, provider="tekyerema",
                              error="Tekyerema has no voice for {}.".format(language))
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
    except _NoSlot:
        return LanguageResult(False, provider="tekyerema", error=BUSY_MESSAGE)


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

    For the Voice bench, where a worker tries the service with her own voice.
    Nothing on a call comes here -- see the note at the top of this file.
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
