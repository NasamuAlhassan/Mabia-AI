"""Hearing a recording: the words in her language, and what they mean.

Two calls to the language service, one after the other -- the recogniser, then
the translator -- with the time each took, and no exception out of either. A
recording that cannot be heard is still a recording: whoever called this gets
back what was managed and a sentence about what was not, and carries on.

**Whose voice this is.** The presenter's, on the demo stage, and a worker's,
on the Voice bench. Never a patient's on a real call: the routes that call
this refuse to run unless the telephony provider is the simulator. Before
spoken answers are used on real calls the recogniser has to run on the
programme's own machine -- TEKYEREMA_URL pointed at a self-hosted copy -- and
the note at the top of tekyerema.py says why.
"""
import time
import unicodedata
from typing import Optional

from . import tekyerema

# How long one recording may take from first call to last, both calls
# together. Each call has the service's own deadline as well; this is the
# ceiling on the pair, so a request never waits on the service twice over.
LISTEN_BUDGET = 60.0
# Below this there is no point starting a call: it would time out mid-way.
LEAST_USEFUL = 3.0

NOT_CONFIGURED = ("No language service is configured here, so the recording "
                  "could not be transcribed.")


class Heard:
    """What came back from listening to one recording."""

    def __init__(self, language: str):
        self.language = language
        self.text: Optional[str] = None       # her words, in her language
        self.english: Optional[str] = None    # the same, in English
        self.provider: Optional[str] = None
        self.hear_ms: Optional[int] = None
        self.translate_ms: Optional[int] = None
        self.error: Optional[str] = None      # the first thing that went wrong
        self.busy = False                     # our own queue, not the service
        # The recogniser could not be asked, or did not answer. Not the same
        # as answering that it heard no words, which is an answer.
        self.failed = False

    @property
    def transcribed(self) -> bool:
        return bool(self.text)

    @property
    def translated(self) -> bool:
        return bool(self.english)

    @property
    def ms(self) -> int:
        return (self.hear_ms or 0) + (self.translate_ms or 0)

    def to_dict(self) -> dict:
        return {"text": self.text, "english": self.english,
                "language": self.language, "provider": self.provider,
                "ms": self.ms,
                "stages": {"hear_ms": self.hear_ms,
                           "translate_ms": self.translate_ms},
                "error": self.error}


MAX_HEARD_CHARS = 2000

NOT_WORDS = ("The recogniser returned something that is not words, so "
             "nothing was written down.")
_PLAIN = set(" .,!?;:'\"-\u2018\u2019\u201c\u201d")


def plausible(text: str) -> bool:
    """Whether a transcript could be words in one of our languages.

    Every language Mabia speaks is written in Latin letters, with a few of
    their own (ɛ ɔ ŋ ɣ ʒ ʋ) and marks above them. A recogniser that is broken
    does not say so: it returns a string, and in our own evaluation the
    service's English one returned brackets, dollar signs and letters from
    three other scripts for every sentence it was given. That is not what a
    woman said, and it must never be put in front of a health worker as if it
    were. So: Latin letters, digits, spaces and plain punctuation, or it is
    not a transcript.
    """
    for ch in text or "":
        if ch in _PLAIN or ch.isspace() or ch.isdigit():
            continue
        if unicodedata.category(ch).startswith("M"):      # a mark on a letter
            continue
        if ch.isalpha():
            try:
                if unicodedata.name(ch).startswith("LATIN"):
                    continue
            except ValueError:
                pass
        return False
    return True


def listen(audio: bytes, language: str, *,
           budget: float = LISTEN_BUDGET, translate: bool = True) -> Heard:
    """Recognise a WAV in `language`, then put the words into English.

    Never raises. Each step that fails leaves its field empty and says why in
    `error`; a translation that fails does not take the transcript with it.
    Both calls go through the same few places at the Space and the same
    deadlines as everything else that talks to it -- the patience of someone
    waiting at a screen, which is what gets a busy answer at once instead of
    a queue -- and the two together are held to `budget` seconds.
    """
    heard = Heard(language)
    deadline = time.monotonic() + budget

    def patience() -> float:
        return min(tekyerema.INTERACTIVE_TIMEOUT,
                   max(0.0, deadline - time.monotonic()))
    if not tekyerema.supports(language):
        heard.error = ("The language service has no recogniser for {} yet, so "
                       "the recording could not be transcribed.".format(
                           language.replace("_", " ").title()))
        heard.failed = True
        return heard
    if not tekyerema.hears(language):
        # Not a failure of the service: nothing is sent to a recogniser that
        # is known to write down something else. The recording is still kept
        # and passed on by whoever called this.
        heard.error = tekyerema.ENGLISH_HEARING_OFF
        return heard
    if not tekyerema.configured():
        heard.error = NOT_CONFIGURED
        heard.failed = True
        return heard

    # The recording is sent as it came. Padding a one-word clip with silence
    # was tried against the live service and made its wrong answers different,
    # not right, so nothing here pretends to help the recogniser.
    started = time.monotonic()
    try:
        result = tekyerema.asr(audio, language, timeout=patience())
        ok, text, error = result.ok, result.text, result.error
        heard.provider = result.provider
    except Exception as exc:       # a fault in the client is still a failure
        ok, text, error = False, "", "The recording could not be heard ({}).".format(
            exc.__class__.__name__)
    heard.hear_ms = int((time.monotonic() - started) * 1000)
    if not ok:
        heard.error = error or "The recording could not be heard."
        heard.busy = tekyerema.is_busy(error)
        heard.failed = True
        return heard
    # A few seconds of speech is a few dozen words. Anything far longer is
    # not a transcript of what was sent, and everything that reads it
    # afterwards (the translation, the sign finder) does work in proportion.
    text = (text or "").strip()[:MAX_HEARD_CHARS]
    if not text:
        heard.error = "The recogniser heard no words in the recording."
        return heard
    if not plausible(text):
        heard.error = NOT_WORDS
        return heard
    heard.text = text

    if language == "english":
        heard.english = text
        return heard
    if not translate:
        return heard

    if patience() < LEAST_USEFUL:
        heard.error = ("Recognising the recording took so long that there "
                       "was no time left to translate it.")
        return heard
    started = time.monotonic()
    try:
        result = tekyerema.to_english(text, language, timeout=patience())
        ok, english, error = result.ok, result.text, result.error
    except Exception as exc:
        ok, english, error = False, "", "The words could not be translated ({}).".format(
            exc.__class__.__name__)
    heard.translate_ms = int((time.monotonic() - started) * 1000)
    if ok and (english or "").strip():
        heard.english = english.strip()
    else:
        heard.error = error or "The words could not be translated."
        heard.busy = tekyerema.is_busy(error)
    return heard



def status_for(error: Optional[str]) -> int:
    """The HTTP answer for a service that did not deliver.

    503 when it could not be reached or had no room -- waiting may help. 502
    when it was reached and what came back was a failure.
    """
    text = error or ""
    if (tekyerema.is_busy(text) or tekyerema.UNAVAILABLE in text
            or "TEKYEREMA_URL" in text or text == NOT_CONFIGURED):
        return 503
    return 502
