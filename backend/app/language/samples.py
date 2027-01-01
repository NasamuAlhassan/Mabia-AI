"""Sample voices, for a hall with no usable microphone.

The demo stage lets a woman answer aloud and leave a message in her own words.
On a stage with a hundred people talking, or a laptop whose browser will not
give up its microphone, nobody can. So the stage can be handed a sample
instead: a yes or a no from this platform's own word table, or one of a few
sample messages written in English.

A sample is not a shortcut. The words are translated into her language and
spoken by the language service, and that clip then goes down exactly the path
a recording takes -- the recogniser, the translation back, the yes/no decision
or the danger-sign rules. What comes out is whatever really comes out, which
is sometimes "not understood". That is the point of showing it.

The clip is kept once made, beside the other machine audio and outside the
repository, so a second press does not wait for the service again. It is a
machine voice reading a test sentence: nobody's recording, and not personal
data.
"""
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import pipeline, tekyerema, wav, yesno

SAMPLES_FILE = Path(__file__).resolve().parent / "voice_samples.json"
SAMPLE_FOLDER = "_samples"
ANSWERS = ("yes", "no")

# How long a person waits for a sample to be made: a translation, then a clip.
SAMPLE_TIMEOUT = tekyerema.INTERACTIVE_TIMEOUT
LOCK_WAIT = 5.0

_LOCKS: Dict[Tuple[str, str], threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class SampleError(Exception):
    """Why there is no sample to play.

    `status` is the HTTP answer that fits: 404 when the sample does not
    exist, 409 when this language cannot have one, 503 when the language
    service is busy or away, 502 when it answered and failed.
    """

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def messages() -> List[Dict[str, str]]:
    """The sample messages, in the order the page should offer them."""
    data = json.loads(SAMPLES_FILE.read_text(encoding="utf-8"))
    return [{"key": row["key"], "english": row["english"]}
            for row in data.get("samples", [])]


def message(key: str) -> Optional[str]:
    return next((row["english"] for row in messages() if row["key"] == key),
                None)


def answer_words(language: str, answer: str) -> Optional[str]:
    """What is said for a sample yes or no in this language.

    The table names a phrase where the probe found one the service's own
    recogniser can hear; failing that it is the first word on the list.
    """
    data = json.loads(yesno.WORDS_FILE.read_text(encoding="utf-8"))
    row = data["languages"].get(language) or {}
    named = (row.get("sample") or {}).get(answer)
    if named:
        return named
    listed = row.get(answer) or []
    return listed[0]["word"].capitalize() if listed else None


def folder() -> Path:
    return pipeline.machine_root() / SAMPLE_FOLDER


def _paths(language: str, name: str) -> Tuple[Path, Path]:
    base = folder() / language
    return base / (name + ".wav"), base / (name + ".json")


def _known(language: str, name: str) -> bool:
    return (tekyerema.has_voice(language)
            and (name in ANSWERS or message(name) is not None))


def clip_path(language: str, name: str) -> Optional[Path]:
    """The kept clip for a sample, or None. Both names are looked up in a
    fixed list before they are put into a path."""
    if not _known(language, name):
        return None
    clip, _ = _paths(language, name)
    return clip if clip.is_file() else None


def _failure(error: Optional[str]) -> SampleError:
    text = error or "The language service could not make the sample."
    if tekyerema.is_busy(error) or tekyerema.UNAVAILABLE in text \
            or "TEKYEREMA_URL" in text:
        return SampleError(503, text)
    return SampleError(502, text)


def _lock(language: str, name: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault((language, name), threading.Lock())


def prepare(language: str, name: str) -> Tuple[Path, dict]:
    """The clip for one sample in one language, made now if there is none.

    Returns the file and what is known about it: {"english", "text"} where
    text is the words in her language that the voice reads. Raises
    SampleError when there is nothing to play.
    """
    if name in ANSWERS:
        english = name
        said = answer_words(language, name)
        if tekyerema.supports(language) and not said:
            raise SampleError(
                409, "There is no sample \"{}\" for this language: no word "
                     "for it is safe to act on yet. Use the keypad.".format(name))
    else:
        english = message(name)
        said = None
        if english is None:
            raise SampleError(404, "There is no sample message by that name.")
    if not tekyerema.has_voice(language):
        raise SampleError(
            409, "The language service has no voice for this language, so "
                 "there is no sample to play.")
    if not tekyerema.hears(language):
        raise SampleError(
            409, "Mabia does not listen in this language yet, so a sample "
                 "would not be written down. Record a message instead.")

    clip, note = _paths(language, name)
    lock = _lock(language, name)
    if not lock.acquire(timeout=LOCK_WAIT):
        raise SampleError(503, "That sample is still being made. Try again "
                               "shortly.")
    try:
        kept = _kept(clip, note, english, said)
        if kept is not None:
            return clip, kept
        if not tekyerema.configured():
            raise SampleError(503, "No language service is configured here, "
                                   "so there is no sample to play.")

        # The language service's own translator and its own voice, and no
        # other route: the clip is about to be handed to the same service's
        # recogniser, which reads WAV and nothing else, and the point of a
        # sample is to show that one service end to end.
        if said is None:
            if language == "english":
                said = english
            else:
                result = tekyerema.translate(english, language,
                                             timeout=SAMPLE_TIMEOUT)
                if not result.ok or not (result.text or "").strip():
                    raise _failure(result.error)
                said = result.text.strip()
        spoken = tekyerema.synthesise(said, language, timeout=SAMPLE_TIMEOUT)
        if not spoken.ok or wav.describe(spoken.audio) is None:
            raise _failure(spoken.error or "The language service did not "
                                           "return a recording.")
        audio = spoken.audio

        about = {"english": english, "text": said, "voice": "tekyerema"}
        clip.parent.mkdir(parents=True, exist_ok=True)
        _write(clip, audio)
        _write(note, json.dumps(about, ensure_ascii=False).encode("utf-8"))
        return clip, about
    finally:
        lock.release()


def _kept(clip: Path, note: Path, english: str, said: Optional[str]):
    """What is already on disk for this sample, if it is still the sample.

    A clip of wording that has since been changed -- the English of a sample
    message, or the word chosen for yes -- is not used: it is made again.
    """
    if not clip.is_file() or not note.is_file():
        return None
    try:
        about = json.loads(note.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if about.get("english") != english:
        return None
    if said is not None and about.get("text") != said:
        return None
    return about


def _write(path: Path, data: bytes) -> None:
    """Whole or not at all: see pipeline.write_audio for why."""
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
