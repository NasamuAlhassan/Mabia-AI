"""What was just said on a call, in a form a screen can draw and play.

The voice webhook answers in provider XML, which is right for a telephone
network and no use to a browser: a <Play> names a file and a <Say> carries
English, and neither says which line of the script it is, what it means, or
whether there is anything to hear. This module reads that XML back into the
lines it was built from.

It reads the XML rather than hooking the state machine, on purpose. Whatever a
real call would have been sent is what gets described here, so the screen can
never show a turn the handset would not have heard.

One thing differs from a real call, and only here. A clip a model made from
wording nobody has reviewed is held back from real calls -- she hears English
until a person has read the line. The simulator is allowed to play it, because
a demo that cannot be heard in her language shows nothing, and every such part
says so: its voice is "machine" and held_back is true. Such a clip is never
given the public /audio address a real call would fetch; the page is pointed at
the simulator's own route, behind sign-in.
"""
import re
from typing import Dict, List, Optional, Tuple
from xml.sax.saxutils import unescape

from .. import prompts
from ..language import pipeline, tekyerema, yesno
from ..language.catalogue import catalogue
from ..models import CallSession, Driver, Facility, Phrase, User
from . import ivr

_SPOKEN = re.compile(r'<Say>(.*?)</Say>|<Play url="(.*?)"\s*/>', re.S)
_DIAL = re.compile(r'<Dial phoneNumbers="(.*?)"')
_ENTITIES = {"&quot;": '"', "&apos;": "'"}

NURSE_OPTION = (ivr.NURSE_KEY, "Speak to a nurse")


def audio_path(language: str, key: str) -> str:
    """Where the page fetches this line's clip from. Root-relative, like /api."""
    return "/api/simulator/audio/{}/{}".format(language, key)


def lines() -> Tuple[Dict[str, str], Dict[str, str]]:
    """The script, both ways round: key to English, and English to key.

    Built fresh each time. It is a hundred short strings, and a cached copy
    would go on describing wording that has since been rewritten.
    """
    by_key, by_text = {}, {}
    for row in catalogue():
        by_key[row["key"]] = row["text"]
        by_text.setdefault(row["text"].strip(), row["key"])
    # The greeting and the consent question are recorded as one breath, but a
    # re-ask says the consent question alone. It has a name in the script and
    # no line of its own in the catalogue, so it can be shown but not played.
    for key in ("greet", "consent"):
        by_text.setdefault(prompts.line(key).strip(), key)
    return by_key, by_text


def _split(said: str, by_text: Dict[str, str]) -> List[Tuple[Optional[str], str]]:
    """One <Say> as the script lines it is made of.

    Usually it is exactly one. A few turns still join two lines into a single
    string -- the driver's re-ask is "sorry, I did not get that" and the
    request together -- and naming only the whole would leave both unnamed.
    """
    if said in by_text:
        return [(by_text[said], said)]
    known = sorted(by_text, key=len, reverse=True)
    out, rest = [], said
    while rest:
        match = next((text for text in known if rest.startswith(text)), None)
        if match is None:
            out.append((None, rest))
            break
        out.append((by_text[match], match))
        rest = rest[len(match):].strip()
    return out


def clip_voice(phrase, clip=None) -> str:
    """Whose voice a clip on disk is, as far as anyone can vouch.

    A clip in the machine folder is a model's, whatever the row says or fails
    to say about it, and it is "reviewed" only if the database says a person
    read its wording. That is the same rule a real call applies, so a rebuilt
    database cannot make the stage call a clip trusted that a call would not
    play.

    "recorded" is only ever a take a person uploaded. A clip that shipped with
    the build plays on real calls like a reviewed one, and the file alone does
    not say whether a person or a model made it, so it is not claimed as a
    human voice.
    """
    if clip is not None and pipeline.in_machine_folder(clip):
        reviewed = phrase is not None and phrase.status == "reviewed"
        return "reviewed" if reviewed else "machine"
    if phrase is not None and phrase.audio_source == "recorded":
        return "recorded"
    if (phrase is not None
            and phrase.audio_source in pipeline.SYNTHESISED_SOURCES
            and phrase.status != "reviewed"):
        return "machine"
    return "reviewed"


def part(language: str, key: Optional[str], english: str, phrase,
         speaker: str, translator: str) -> dict:
    """One line: what is said, what it means, and whether it can be heard."""
    local = (phrase.translated_text or "").strip() if phrase is not None else ""
    voice = None
    if key and phrase is not None:
        clip = pipeline.clip_on_disk(language, key)
        if clip is not None:
            voice = clip_voice(phrase, clip)
        elif speaker != "none" and (local or translator != "none"):
            # No clip yet, but one can be made when the page asks for it. It
            # will be a model's, of wording nobody has reviewed.
            voice = "machine"
    return {
        "key": key,
        "text": local or english,
        "english": english,
        "audio_url": audio_path(language, key) if voice else None,
        "voice": voice,
        # True when a real call would not play this and would read the English
        # instead. The simulator is the only place it is heard.
        "held_back": (voice == "machine"
                      and not pipeline.allow_unreviewed_audio()),
    }


def parts(db, language: str, xml: str) -> List[dict]:
    by_key, by_text = lines()
    raw: List[Tuple[Optional[str], str]] = []
    for said, url in _SPOKEN.findall(xml or ""):
        if url:
            key = unescape(url, _ENTITIES).rsplit("/", 1)[-1].rsplit(".", 1)[0]
            raw.append((key, by_key.get(key, "")))
            continue
        text = unescape(said, _ENTITIES).strip()
        # utterance() emits a lone full stop when a turn has nothing to say.
        if text and text != ".":
            raw.extend(_split(text, by_text))

    keys = [key for key, _ in raw if key]
    rows = {}
    speaker = translator = "none"
    if keys and language in pipeline.ALL_LANGUAGES:
        rows = {p.key: p for p in db.query(Phrase).filter(
            Phrase.language == language, Phrase.key.in_(keys)).all()}
        speaker = pipeline.speaker_for(language)
        translator = pipeline.translator_for(language)
    return [part(language, key, english, rows.get(key), speaker, translator)
            for key, english in raw]


def options(session: CallSession, xml: str) -> List[Tuple[str, str]]:
    """The keys that mean something at this step, and what each one means.

    This used to answer 1, 2 and 9 for every question on every call, so a
    driver was offered a nurse and a woman on the hotline was offered "yes".
    """
    if "<GetDigits" not in (xml or "") or session.ended_at is not None:
        return []
    if session.purpose == "driver":
        return [("1", "Accept the trip"), ("2", "Cannot go")]

    state = session.state or ivr.GREET
    if state == ivr.GREET and session.purpose == "hotline":
        return [("1", "This is an emergency"), ("2", "I need transport"),
                NURSE_OPTION]
    if state == ivr.GREET:
        return [("1", "Yes, I can talk"), ("2", "Call me later"), NURSE_OPTION]
    if state == ivr.BIRTH_PLAN:
        return [("1", "Yes"), ("2", "Not yet"), NURSE_OPTION]
    return [("1", "Yes"), ("2", "No"), NURSE_OPTION]


# The steps of her call that are a plain yes or no: is this a good time, each
# danger sign, each food, the birth plan. Key 1 is the yes at every one.
_YES_NO_STATES = (ivr.GREET, ivr.DANGER, ivr.DIET, ivr.BIRTH_PLAN)


def yes_no(session: CallSession, xml: Optional[str]) -> bool:
    """Whether this step asks her a question a yes or a no answers.

    Her own calls only. The hotline's first question is a menu of three, not
    a yes or no. A driver's "can you go" is one, but what he says sends a man
    out of his house at night, and that stays a key he presses himself.
    """
    if "<GetDigits" not in (xml or "") or session.ended_at is not None:
        return False
    if session.purpose not in ("outreach", "hotline"):
        return False
    state = session.state or ivr.GREET
    if state == ivr.GREET and session.purpose == "hotline":
        return False
    return state in _YES_NO_STATES


def can_hear(language: Optional[str]) -> bool:
    """Whether there is a recogniser to send a spoken answer to: the language
    service is configured, it has one for her language, and Mabia trusts it
    enough to use (see tekyerema.hears)."""
    return (bool(language) and tekyerema.configured()
            and tekyerema.supports(language) and tekyerema.hears(language))


def speakable(session: CallSession, xml: Optional[str]) -> bool:
    """Whether the stage's phone should offer to take this answer aloud.

    True exactly when /api/simulator/say would accept one. On the demo stage
    only: a turn is only ever drawn for a simulator call, and the route
    itself refuses if the provider is anything else.
    """
    return yes_no(session, xml) and can_hear(session.language or "english")


def connecting(db, xml: str) -> List[dict]:
    """Who the call is being handed to, in the order they are rung.

    A <Dial> plays nothing, so on a screen it is the whole event: the nurse or
    the drivers being rung are what there is to see.
    """
    found = _DIAL.search(xml or "")
    if not found:
        return []
    out = []
    for number in unescape(found.group(1), _ENTITIES).split(","):
        number = number.strip()
        if not number:
            continue
        name, role = None, "unknown"
        driver = db.query(Driver).filter(Driver.phone == number).first()
        if driver is not None:
            name, role = driver.name, "driver"
        else:
            worker = db.query(User).filter(User.phone == number).first()
            facility = (db.query(Facility)
                          .filter(Facility.phone == number).first())
            if worker is not None:
                name, role = worker.name, worker.role or "nurse"
            elif facility is not None:
                name, role = facility.name, "facility"
        out.append({"name": name, "phone": number, "role": role})
    return out


def turn(db, session: CallSession, xml: Optional[str] = None) -> Optional[dict]:
    """The last thing said on this call, or None if nothing has been yet."""
    xml = session.last_xml if xml is None else xml
    if not xml:
        return None
    choices = options(session, xml)
    can_say = speakable(session, xml)
    return {
        "parts": parts(db, session.language or "english", xml),
        "expects": "digit" if choices else "none",
        "options": [{"digit": digit, "label": label}
                    for digit, label in choices],
        # Whether she may answer this one aloud instead of pressing a key.
        "speakable": can_say,
        # The sample answers worth offering in her language: the ones the
        # recogniser is known to hear when the machine voice says them.
        "sample_answers": (yesno.sample_heard(session.language or "english")
                           if can_say and tekyerema.has_voice(
                               session.language or "english") else []),
        "connecting": connecting(db, xml),
        "ended": session.ended_at is not None,
        "outcome": session.outcome,
    }
