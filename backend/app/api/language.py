"""The language pipeline's API, and the recorder interface behind it."""
import base64
import threading
from typing import Optional

from fastapi import (APIRouter, Depends, File, Form, HTTPException, Query,
                     Response, UploadFile)
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import public_demo
from ..db import get_db
from ..language import khaya, pipeline, tekyerema
from ..models import Phrase, User
from ..security import current_user, not_on_public_demo

router = APIRouter(prefix="/api/language", tags=["language"])

# The longest thing a person may send to be translated or stored as wording.
# Every line of the script is a sentence or two; the longest is under 200
# characters, and the Space refuses speech far shorter than its own limit
# suggests. This is room to spare, and an end to storing whatever arrives.
MAX_WORDING = 600

# One batch run at a time. Each is a hundred requests to a small shared
# machine, and two at once is a queue of two hundred -- or the same lines being
# translated twice and the second overwriting the first.
_BATCH = threading.Lock()
BATCH_RUNNING = ("A translation or speech run is already under way. Wait for "
                 "it to finish, then try again.")


def _batch(job):
    if not _BATCH.acquire(blocking=False):
        raise HTTPException(409, BATCH_RUNNING)
    try:
        return job()
    finally:
        _BATCH.release()


def known_language(language: str) -> str:
    """Reject any language this platform does not speak, before it reaches disk.

    `language` arrives as a free query string and ends up as a path segment
    under audio/, so "../../../../tmp/x" was an authenticated arbitrary
    directory create and file write anywhere the process could reach. It also
    minted eighty catalogue rows per distinct string, so the same parameter was
    an unbounded write into the database.

    A whitelist rather than a sanitiser: the set of languages is four, it is
    known at import time, and there is no reason to accept anything else.
    """
    if language not in pipeline.ALL_LANGUAGES:
        raise HTTPException(422, "Not a language this platform speaks")
    return language


@router.get("/status")
def status(db: Session = Depends(get_db), user: User = Depends(current_user)):
    for language in pipeline.ALL_LANGUAGES:
        pipeline.sync_catalogue(db, language)
    db.commit()
    ok, languages = khaya.supported_languages()
    return {
        "khaya_configured": khaya.configured(),
        "khaya_reachable": ok,
        "khaya_languages": languages,
        "tekyerema": tekyerema.health(),
        "languages": [pipeline.status(db, l) for l in pipeline.ALL_LANGUAGES],
        # On the public demo the wording and the recordings cannot be changed,
        # and no batch can be run. The screen says so rather than offering
        # buttons that answer 403.
        "public_demo": public_demo(),
    }


@router.get("/phrases")
def phrases(language: str, db: Session = Depends(get_db),
            user: User = Depends(current_user),
            category: Optional[str] = None, missing_audio: bool = False):
    known_language(language)
    pipeline.sync_catalogue(db, language)
    db.commit()
    query = db.query(Phrase).filter(Phrase.language == language)
    if category:
        query = query.filter(Phrase.category == category)
    if missing_audio:
        query = query.filter(Phrase.audio_path.is_(None))
    rows = sorted(query.all(), key=lambda p: (p.category, p.key))
    return {"language": language, "count": len(rows), "phrases": [{
        "id": p.id, "key": p.key, "category": p.category,
        "english": p.source_text, "translated": p.translated_text,
        "previous": p.previous_text,
        "status": p.status, "error": p.error, "provider": p.provider,
        "audio_url": "/audio/" + p.audio_path if p.audio_path else None,
        "audio_source": p.audio_source, "audio_bytes": p.audio_bytes,
        # A machine clip of wording nobody has reviewed. Its public address
        # above answers 404 until someone approves the line, because that is
        # the address a real call would fetch. A reviewer still has to hear it
        # to approve it: listen_url serves any clip to a signed-in worker.
        "held_back": pipeline.audio_is_held_back(p),
        "listen_url": ("/api/language/phrases/{}/audio".format(p.id)
                       if p.audio_path else None),
    } for p in rows]}


@router.post("/translate", dependencies=[Depends(not_on_public_demo)])
def translate(language: str, db: Session = Depends(get_db),
              user: User = Depends(current_user),
              limit: int = Query(default=200, ge=1, le=500)):
    known_language(language)

    def run():
        out = pipeline.translate_pending(db, language, limit=limit)
        db.commit()
        return out
    return _batch(run)


@router.post("/speak", dependencies=[Depends(not_on_public_demo)])
def speak(language: str, db: Session = Depends(get_db),
          user: User = Depends(current_user),
          limit: int = Query(default=200, ge=1, le=500)):
    known_language(language)

    def run():
        out = pipeline.speak_translated(db, language, limit=limit)
        db.commit()
        return out
    return _batch(run)


class EditIn(BaseModel):
    translated_text: str = Field(max_length=MAX_WORDING)
    reviewed: bool = True


# Editing the wording, and recording or removing a voice, change what every
# later caller hears -- and a demo reset does not undo them, because the
# script's wording is deliberately kept across one. So on the public demo
# they are switched off, with the two batch runs above.


@router.put("/phrases/{phrase_id}", dependencies=[Depends(not_on_public_demo)])
def edit(phrase_id: str, body: EditIn, db: Session = Depends(get_db),
         user: User = Depends(current_user)):
    """A speaker correcting the machine. This is the important direction."""
    phrase = db.get(Phrase, phrase_id)
    if not phrase:
        raise HTTPException(404, "No such phrase")
    previous = (phrase.translated_text or "").strip()
    phrase.translated_text = body.translated_text.strip()
    phrase.provider = "manual"
    phrase.error = None
    if body.reviewed:
        phrase.status = "reviewed"
        phrase.reviewed_by = user.id
        import datetime as dt
        phrase.reviewed_at = dt.datetime.utcnow()
    # A synthesised clip of the old wording is now wrong. A human recording is
    # left alone -- it may already be correct, and it is not ours to delete.
    #
    # The file has to be moved aside, not merely unlinked from the row: the IVR
    # resolves clips by looking on disk and never reads this column, so nulling
    # it alone left the rejected wording going down the line, and the next
    # catalogue sync re-adopted the file as "shipped". That is the bug the
    # pipeline fixed for stale translations and this sibling endpoint kept.
    # mms_tts was not covered at all.
    #
    # Only when the wording actually changed. Approving a translation as it
    # stands used to throw its clip away too, so every sign-off meant
    # regenerating audio that was already right.
    if (phrase.audio_source in pipeline.SYNTHESISED_SOURCES
            and phrase.translated_text != previous):
        pipeline._retire_audio(phrase)
        phrase.audio_path = None
        phrase.audio_source = None
    db.commit()
    return {"ok": True, "status": phrase.status}


@router.post("/phrases/{phrase_id}/audio",
             dependencies=[Depends(not_on_public_demo)])
async def upload_audio(phrase_id: str, file: UploadFile = File(...),
                       db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    """A recorded human take. Always wins over anything generated."""
    phrase = db.get(Phrase, phrase_id)
    if not phrase:
        raise HTTPException(404, "No such phrase")
    # Read in chunks and stop at the ceiling, rather than materialising the
    # whole body first and checking afterwards -- a single large POST used to be
    # a straightforward way to exhaust the server's memory.
    limit = 5 * 1024 * 1024
    chunks, total = [], 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(400, "That recording is too large for a prompt.")
        chunks.append(chunk)
    data = b"".join(chunks)

    if len(data) < 512:
        raise HTTPException(400, "That recording is empty or far too short.")
    try:
        pipeline.write_audio(db, phrase, data, source="recorded")
    except ValueError as exc:
        # These reasons are written for the person holding the microphone --
        # "this is webm, which plays in a browser but not on a phone call". An
        # uncaught raise turned all of them into an unexplained 500.
        raise HTTPException(400, str(exc))
    db.commit()
    return {"ok": True, "audio_url": "/audio/" + phrase.audio_path,
            "bytes": phrase.audio_bytes}


_MEDIA = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg"}


@router.get("/phrases/{phrase_id}/audio")
def listen(phrase_id: str, db: Session = Depends(get_db),
           user: User = Depends(current_user)):
    """The clip for one line, to a signed-in worker, reviewed or not.

    Machine clips are kept off the public /audio mount until their wording is
    reviewed, so that no real call can be handed one. Reviewing means
    listening, and this is where a reviewer listens.
    """
    phrase = db.get(Phrase, phrase_id)
    clip = pipeline.clip_file(phrase.audio_path) if phrase else None
    if clip is None or not clip.is_file():
        raise HTTPException(404, "No clip for that line")
    return Response(content=clip.read_bytes(),
                    media_type=_MEDIA.get(clip.suffix.lower(),
                                          "application/octet-stream"),
                    headers={"Cache-Control": "private, no-cache"})


@router.delete("/phrases/{phrase_id}/audio",
               dependencies=[Depends(not_on_public_demo)])
def clear_audio(phrase_id: str, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    phrase = db.get(Phrase, phrase_id)
    if not phrase:
        raise HTTPException(404, "No such phrase")
    # The IVR finds clips by looking on disk, not by reading this row, so
    # clearing the row alone left the caller hearing the take that was just
    # rejected. The file is renamed rather than deleted -- it is still a real
    # voice saying real words, and someone may want it back.
    pipeline._retire_audio(phrase)
    phrase.audio_path = None
    phrase.audio_source = None
    phrase.audio_bytes = None
    db.commit()
    return {"ok": True}


@router.get("/recording-pack")
def recording_pack(language: str, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    known_language(language)
    """What a native speaker sits down and reads, in order."""
    pipeline.sync_catalogue(db, language)
    db.commit()
    rows = pipeline.recording_pack(db, language)
    return {"language": language, "count": len(rows), "items": rows}


def bench_language(language: str) -> str:
    """A language the try-it bench accepts: the platform's own, and English.

    English is not a language the pipeline manages -- it is the source, and
    there is nothing to translate it into. But speaking and hearing it is the
    quickest way to tell whether the language service is up at all, before
    blaming a Dagbani voice for a Space that is asleep.
    """
    if language != "english":
        known_language(language)
    return language


@router.post("/preview")
def preview(language: str, speak: bool = False,
            text: str = Query(min_length=1, max_length=MAX_WORDING),
            db: Session = Depends(get_db),
            user: User = Depends(current_user)):
    """Translate an arbitrary line, and say it if asked.

    Used to check the pipeline is live. Nothing is stored: this is a bench, and
    a sentence somebody typed to try it is not a line of the script.

    With speak=true the answer also carries the spoken line, as base64 WAV in
    audio_b64, from the same routes in the same order the pipeline uses. Audio
    that could not be made is not an error for the translation: audio_b64 is
    null and audio_error says why.

    503 when the language service has as many requests as it is allowed at
    once: try again in a few seconds. That is this service keeping its own
    threads free, not the Space being down.
    """
    bench_language(language)
    # Nothing here writes. End the transaction the sign-in check opened, so
    # the connection goes back to the pool before a minutes-long wait on a
    # Space waking up; fifteen held connections left none for the call webhook.
    db.commit()

    if language == "english":
        out = {"ok": True, "translated": text, "warning": None,
               "provider": "source"}
    else:
        routes = pipeline.translation_routes(language)
        if not routes:
            return {"ok": False, "error": khaya.UNSUPPORTED_NOTE}
        # First route that answers, in the same order the pipeline uses.
        result, busy = None, None
        for route in routes:
            # A person is waiting on this screen, so the short wait applies:
            # the batch wait is for jobs nobody is watching.
            if route == "tekyerema":
                result = tekyerema.translate(
                    text, language, timeout=tekyerema.INTERACTIVE_TIMEOUT)
            else:
                result = khaya.translate(text, language)
            if result.ok:
                break
            if tekyerema.is_busy(result.error):
                busy = result.error
        if not result.ok:
            # "Busy" from our own service is the thing to say, even if a
            # route behind it then failed for a reason of its own.
            if busy:
                raise HTTPException(503, busy)
            return {"ok": False, "error": result.error}
        problem = khaya.validate(text, result.text, language)
        out = {"ok": problem is None, "translated": result.text,
               "warning": problem, "provider": result.provider}

    if speak:
        spoken, audio, route, error = (False, b"", None,
                                       "The translation was rejected, so it "
                                       "was not spoken.")
        if out["ok"]:
            spoken, audio, route, error = pipeline.speak_text(
                out["translated"], language,
                timeout=tekyerema.INTERACTIVE_TIMEOUT)
            if not spoken and tekyerema.is_busy(error):
                raise HTTPException(503, error)
        out["audio_b64"] = (base64.b64encode(audio).decode("ascii")
                            if spoken else None)
        out["audio_type"] = "audio/wav" if spoken else None
        out["audio_provider"] = route
        out["audio_error"] = None if spoken else error
    return out


# What the bench may send to be heard. A minute of speech at telephone rate is
# about a megabyte; this is room for a slow reader, not for a recording session.
HEAR_LIMIT = 4 * 1024 * 1024


@router.post("/hear")
async def hear(file: UploadFile = File(...),
               language: Optional[str] = Form(default=None),
               language_in_query: Optional[str] = Query(default=None,
                                                        alias="language"),
               db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    """Speech into text: a WAV recording in, the words the service heard out.

    The other half of the bench. It is the signed-in worker's own voice, sent
    because she pressed a button to send it. No call, and nothing a patient
    says, ever comes this way -- see the note at the top of tekyerema.py.

    The language is taken from the form or from the query string, whichever
    the page finds easier to send.
    """
    spoken_in = bench_language(language or language_in_query or "")

    chunks, total = [], 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > HEAR_LIMIT:
            raise HTTPException(400, "That recording is too long to hear in "
                                     "one go. Keep it under a minute.")
        chunks.append(chunk)
    data = b"".join(chunks)

    # Nothing is written here either; do not hold a connection while the
    # service listens.
    db.commit()
    result = await run_in_threadpool(
        tekyerema.asr, data, spoken_in, tekyerema.INTERACTIVE_TIMEOUT)
    if not result.ok:
        # The recording's fault is a 400 she can fix; the service's is a 503
        # she can only wait out.
        hers = any(marker in (result.error or "")
                   for marker in ("WAV only", "too long", "cannot hear"))
        raise HTTPException(400 if hers else 503,
                            result.error or "The recording could not be heard.")
    return {"text": result.text, "language": spoken_in,
            "provider": result.provider}
