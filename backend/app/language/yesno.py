"""Whether what she said was yes, or no, or neither.

On the demo stage a woman may answer a question aloud. The recogniser turns
the sound into words in her language; this module decides whether those words
are a yes or a no, and it is built to say "neither" readily. Neither costs
nothing: the phone says it did not understand and she presses 1 or 2, exactly
as she would have. A wrong "no" to "are you bleeding?" is a danger sign denied
on her behalf by a machine.

Two kinds of evidence, and a decision only when they do not disagree.

**Her words.** A table per language (yesno_words.json) of the words taken as
yes and as no, with English yes and no accepted everywhere. The words have to
be how she BEGINS, or be all she said: "aane", "daabi, me ho ye", "no no no".
A yes-word in the middle of a sentence is not an answer. English "no" in a
Twi call counts only when it is everything she said, because "no" is an
ordinary Twi word. And a word of one letter is never taken at all.

**The translation.** What she said, put into English by the language service,
is read the same way. It is a second opinion and only that: it can take a
decision away, when it plainly says the opposite, and it can never make one.
The probe that built the table shows why. The service's recogniser wrote the
Hausa "na'am" (yes) as "na'a", and its translator reads "na'a" back as "No".
A rule that trusted the translation alone would have recorded a woman's yes
as a no.

The table says where each word came from and is marked reviewed: false until
a speaker has checked it. Nothing in it was written from memory alone.
"""
import json
import re
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Tuple

WORDS_FILE = Path(__file__).resolve().parent / "yesno_words.json"

YES, NO, BOTH = "yes", "no", "both"

# The key the keypad would have sent for each answer. Every yes/no question
# on a call is "press 1 for yes, 2 for no" (or "later", or "not yet").
DIGIT = {YES: "1", NO: "2"}

_APOSTROPHES = "'\u2019\u2018\u02bc\u02bb`"


def normalise(text: str) -> List[str]:
    """Her words as plain tokens: lower case, no punctuation, no tone marks.

    Apostrophes are dropped, not turned into spaces, so "a'a" is one word
    ("aa") however the recogniser chose to write it. Marks above and below a
    letter are dropped; the letters themselves are kept, so "ɛ" stays "ɛ".
    """
    text = unicodedata.normalize("NFKD", text or "").casefold()
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    for mark in _APOSTROPHES:
        text = text.replace(mark, "")
    return re.findall(r"[^\W\d_]+", text, flags=re.UNICODE)


class Entry:
    def __init__(self, polarity: str, word: str, whole_only: bool = False,
                 source: str = "", unless_next=()):
        self.polarity = polarity
        self.word = word
        self.tokens = tuple(normalise(word))
        self.whole_only = bool(whole_only)
        self.source = source
        # Words that, coming straight after this one, make it something
        # other than an answer: "no problem" is not a no.
        self.unless_next = frozenset(
            token for word in unless_next for token in normalise(word))

    @property
    def usable(self) -> bool:
        """A word of one letter is never taken as an answer, whatever the
        table says. The recogniser writes a single letter for almost any
        short sound: asked to hear the Ewe for no ("ao") it wrote "e", which
        is how it writes the Ewe for yes."""
        return bool(self.tokens) and not (
            len(self.tokens) == 1 and len(self.tokens[0]) == 1)


def _read() -> dict:
    return json.loads(WORDS_FILE.read_text(encoding="utf-8"))


_TABLE: Dict[str, List[Entry]] = {}


def table(language: str) -> List[Entry]:
    """The answer words for one language, English's included, longest first.

    Read once and kept: it is a small file that ships with the code. A test
    or a correction on disk is picked up with reload().
    """
    if not _TABLE:
        reload()
    return _TABLE.get(language, _TABLE["english"])


def reload() -> None:
    data = _read()["languages"]
    english = data["english"]
    spoilers = english.get("not_an_answer_when_followed_by") or {}
    built: Dict[str, List[Entry]] = {}
    for language, row in data.items():
        entries: List[Entry] = []
        for polarity in (YES, NO):
            for item in row.get(polarity, []):
                entries.append(Entry(
                    polarity, item["word"], item.get("whole_only", False),
                    item.get("from", ""),
                    spoilers.get(item["word"], ())
                    if language == "english" else ()))
        if language != "english":
            guarded = set(row.get("english_whole_only") or [])
            known = {entry.tokens for entry in entries}
            for polarity in (YES, NO):
                for item in english.get(polarity, []):
                    entry = Entry(polarity, item["word"],
                                  item["word"] in guarded, "English",
                                  spoilers.get(item["word"], ()))
                    if entry.tokens not in known:
                        entries.append(entry)
        entries = [entry for entry in entries if entry.usable]
        entries.sort(key=lambda entry: len(entry.tokens), reverse=True)
        built[language] = entries
    _TABLE.clear()
    _TABLE.update(built)


def reviewed(language: str) -> bool:
    """Whether a speaker has signed off this language's words."""
    row = _read()["languages"].get(language) or {}
    return bool(row.get("reviewed"))


def words(language: str) -> Dict[str, List[str]]:
    """The table for one language as plain lists, for a screen or a report."""
    own = _read()["languages"].get(language) or {}
    return {"yes": [item["word"] for item in own.get(YES, [])],
            "no": [item["word"] for item in own.get(NO, [])],
            "reviewed": bool(own.get("reviewed"))}


def _vote(tokens: List[str], entries: List[Entry]) -> Tuple[Optional[str], List[str]]:
    """Which way the opening words point: yes, no, both, or None.

    Answer words are read off the front for as long as they keep coming. What
    follows them is not looked at: it is the rest of her sentence.
    """
    at, run = 0, []
    while at < len(tokens):
        hit = next((entry for entry in entries
                    if tuple(tokens[at:at + len(entry.tokens)]) == entry.tokens),
                   None)
        if hit is None:
            break
        following = tokens[at + len(hit.tokens):at + len(hit.tokens) + 1]
        if following and following[0] in hit.unless_next:
            # "No problem": the word is there and it is not an answer.
            return None, []
        run.append(hit)
        at += len(hit.tokens)
    whole = bool(run) and at == len(tokens)
    counted = [entry for entry in run if whole or not entry.whole_only]
    sides = {entry.polarity for entry in counted}
    matched = []
    for entry in counted:
        if entry.word not in matched:
            matched.append(entry.word)
    if sides == {YES}:
        return YES, matched
    if sides == {NO}:
        return NO, matched
    if len(sides) == 2:
        return BOTH, matched
    return None, []


class Decision:
    """What was understood, and the evidence it rests on."""

    def __init__(self, understood: Optional[str], words: Optional[str],
                 translation: Optional[str], matched: List[str], why: str):
        self.understood = understood      # "yes", "no" or None
        self.words = words                # what her own words pointed to
        self.translation = translation    # what the English pointed to
        self.matched = matched            # the table words that were found
        self.why = why                    # one sentence, for a person

    @property
    def digit(self) -> Optional[str]:
        return DIGIT.get(self.understood)

    def evidence(self) -> dict:
        return {"words": self.words, "translation": self.translation,
                "matched": self.matched, "why": self.why}


def decide(transcript: str, language: str,
           english: Optional[str] = None) -> Decision:
    """Yes, no, or None -- and None whenever there is room for doubt.

    `transcript` is what the recogniser wrote, in her language. `english` is
    the service's translation of it, or None if there is none (the call is in
    English, or the translation failed): the decision then rests on her words
    alone, which is the stronger of the two kinds of evidence anyway.
    """
    tokens = normalise(transcript)
    if not tokens:
        return Decision(None, None, None, [], "Nothing was heard.")

    own, matched = _vote(tokens, table(language))
    second = None
    if english and language != "english":
        second, _ = _vote(normalise(english), table("english"))

    if own is None:
        why = ("Her words did not begin with a yes or a no this platform "
               "knows.")
        if second in (YES, NO):
            why += (" The translation reads as {}, but a translation alone "
                    "is not taken as her answer.".format(second))
        return Decision(None, None, second, [], why)
    if own == BOTH:
        return Decision(None, BOTH, second, matched,
                        "She said both yes and no.")
    if second in (None, own):
        return Decision(own, own, second, matched,
                        "She began with {}.".format(
                            " ".join('"{}"'.format(w) for w in matched)))
    return Decision(None, own, second, matched,
                    "Her words say {} but the translation says {}, so "
                    "neither is taken.".format(
                        own, "both" if second == BOTH else second))


def sample_heard(language: str) -> List[str]:
    """Which sample answers ("yes", "no") the recogniser is known to hear in
    this language when the machine voice says them.

    The stage offers a sample only where it is listed, so that nobody is
    handed a button that is known not to work; where there is none the keypad
    is used, and her own voice can still be tried. The list is data, in the
    word table, beside the note that says how each one was found.
    """
    import json

    data = json.loads(WORDS_FILE.read_text(encoding="utf-8"))
    row = (data.get("languages") or {}).get(language) or {}
    return [answer for answer in (row.get("sample_heard") or [])
            if answer in ("yes", "no")]
