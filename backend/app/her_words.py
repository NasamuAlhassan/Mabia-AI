"""Finding danger signs in what she said, in her own language.

A woman leaves a message on the demo stage. The recogniser writes her words
down in her language, and until now those words were only read after the
language service had put them into English. The evaluation showed what that
costs (docs/evaluation/voice-understanding.md): the translation loses the sign
almost every time, while the recogniser's own text often still holds the word.
A Twi recording came back from the recogniser as "me ho yɛ me mogya na me
tirimu yɛ me ya pa" -- "mogya" is blood -- and from the translator as "My body
is my blood and my throat is my pain", in which nothing was found.

So this module reads her own words first. The English is still read
(understanding.py), as a second source, and is still shown to her health
worker as a gloss. What either of them finds is put in front of the worker
with her words and the recording. Neither decides anything.

**A table of words, not a model.** language/danger_words.json holds, for each
language and each danger sign the risk engine knows, a short list of words
and short phrases that name the sign. It is data, so that a speaker of the
language can correct it without reading Python, and every entry says where it
came from. Nothing in it was written down from memory alone, and every
language in it is marked reviewed: false until a speaker has signed it off.
A sign with no honest entry is left out and the file says why; a short honest
list beats a long doubtful one.

**How her words are read.**

  1. They are made plain the way the yes/no decider makes them plain
     (language/yesno.py): lower case, no punctuation, no tone marks, the
     apostrophe dropped. What is left is a row of whole words.
  2. A listed word counts only as a whole word, and a listed phrase only as
     the same whole words in the same order. Nothing is ever found inside a
     longer word.
  3. The recogniser misspells. A listed word of five letters or more is
     allowed one letter of difference -- one added, one missing, one changed
     -- and at most one word in a phrase may use it. A shorter word must be
     exact: one letter changed in a four-letter word is another word. A word
     that is itself on the list is only ever itself.
  4. Beside a listed word the table may keep `heard_as`: the recogniser's own
     spelling of it, seen when the service's voice said it. Those are taken
     exactly as written, with no further allowance.
  5. Three signs are only named when she also says how bad it is, because
     that is how the engine defines them -- a *bad* headache, *severe*
     abdominal pain, vomiting that *does not stop*. Their entries are marked
     `needs_how_bad`, and count only when one of that language's how-bad
     words is within a few words of them. In the same way an entry may be
     marked `only_with` a short list of words of its own: "swollen" is the
     engine's sign only beside her face or her hands, and "urine" only
     beside pain.
  6. A word that only looks like a sign is set aside where the table says
     so: "blood" is not bleeding when "pressure" stands right beside it. An
     entry lists such neighbours under `unless_next_to`.
  7. A denial takes a match back only in a language whose table says how it
     denies, with the evidence, and only when the denying word is close and
     before the sign. A phrase that is denied takes the words inside it with
     it: "not shedding blood" is not a mention of blood either. Where the
     table says nothing, nothing is taken back: "I am not bleeding" is then
     read as bleeding, her worker listens, and the table says so plainly
     instead of pretending.

What is not read at all in her language: somebody else's illness, another
time, and things only supposed ("if I start bleeding"). The English reading
knows those; this one does not, and leans towards naming the sign.

**Which way it leans.** The same way as the English reading. A false alarm
costs a worker a minute with the recording; a miss costs what this platform
exists to prevent. And whatever is found or missed, the message itself always
reaches the worker: see voice_reports.py.

Pure: no database, no network, no clock. Measured, not assumed -- see
backend/scripts/eval_voice.py and docs/evaluation/voice-understanding.md.
"""
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .engines.risk import AMBER_SIGNS, RED_SIGNS
from .language.yesno import normalise

WORDS_FILE = Path(__file__).resolve().parent / "language" / "danger_words.json"

# A listed word this long or longer may be one letter out. See the note above.
FUZZY_FROM = 5
# How many words a denial reaches forward, when the table gives no number.
REACH = 3
# How many words away "how bad", or a word an entry is only counted with,
# may be said and still be about the sign.
NEAR = 6
# The longest "matched" put on a finding, as in the English reading.
MATCHED_MAX = 120


# ------------------------------------------------------------ the table


def _one_apart(a: str, b: str) -> bool:
    """Whether two different words are one letter apart: one letter added,
    one missing, or one changed. Two letters swapped is two changes."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b) if x != y) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    for at in range(len(long_)):
        if long_[:at] + long_[at + 1:] == short:
            return True
    return False


class Entry:
    """One listed word or phrase, and the spellings it is known by."""

    def __init__(self, code: Optional[str], item: dict):
        self.code = code
        self.word = str(item.get("word") or "")
        self.means = str(item.get("means") or "")
        self.source = str(item.get("from") or "")
        self.needs_how_bad = bool(item.get("needs_how_bad"))
        # Words this one is only counted beside, each an entry of its own.
        self.only_with: List["Entry"] = [
            beside for beside in
            (Entry(None, other) for other in item.get("only_with") or [])
            if beside.usable]
        # Words that, right before or right after this one, make it
        # something else: "blood" beside "pressure".
        self.unless_next_to: List[Tuple[str, ...]] = [
            tokens for tokens in
            (tuple(normalise(str(other.get("word") if isinstance(other, dict)
                                 else other) or ""))
             for other in item.get("unless_next_to") or [])
            if tokens]
        self.tokens: Tuple[str, ...] = tuple(normalise(self.word))
        self.variants: List[Tuple[str, ...]] = []
        for variant in item.get("heard_as") or []:
            spelt = variant.get("word") if isinstance(variant, dict) else variant
            tokens = tuple(normalise(str(spelt or "")))
            if _usable(tokens) and tokens != self.tokens:
                self.variants.append(tokens)

    @property
    def usable(self) -> bool:
        return _usable(self.tokens)

    def spellings(self) -> List[Tuple[str, ...]]:
        return [self.tokens] + self.variants

    def set_aside(self, tokens: List[str], start: int, end: int) -> bool:
        """Whether a neighbour makes this match something other than the
        sign."""
        for phrase in self.unless_next_to:
            size = len(phrase)
            if tuple(tokens[end:end + size]) == phrase:
                return True
            if start >= size and tuple(tokens[start - size:start]) == phrase:
                return True
        return False


def _usable(tokens: Tuple[str, ...]) -> bool:
    """A word of one letter is never taken, whatever the table says: the
    recogniser writes a single letter for almost any short sound. The same
    rule as the yes/no table."""
    return bool(tokens) and not (len(tokens) == 1 and len(tokens[0]) == 1)


class Negation:
    """How one language says "not", as far as the table has evidence."""

    def __init__(self, row: dict):
        def phrases(name):
            out = []
            for item in row.get(name) or []:
                spelt = item.get("word") if isinstance(item, dict) else item
                tokens = tuple(normalise(str(spelt or "")))
                if tokens:
                    out.append(tokens)
            # Longest first, so "ba ni da" is tried before "ba".
            return sorted(out, key=len, reverse=True)
        self.before = phrases("before")
        self.after = phrases("after")
        self.reach = int(row.get("reach") or REACH)
        self.stops = frozenset(
            token for item in row.get("stops") or []
            for token in normalise(str(
                item.get("word") if isinstance(item, dict) else item)))

    def takes_back(self, tokens: List[str], start: int,
                   end: int) -> Optional[str]:
        """The denying words that take this match back, or None.

        A denial before the sign reaches forward at most `reach` words, and
        not across a word that begins a new thought. One after the sign is
        read the same way, backwards, in a language that denies at the end.
        """
        for phrase in self.before:
            for gap in range(0, self.reach + 1):
                stop = start - gap
                begin = stop - len(phrase)
                if begin < 0:
                    break
                if any(token in self.stops for token in tokens[stop:start]):
                    break
                if tuple(tokens[begin:stop]) == phrase:
                    return " ".join(phrase)
        for phrase in self.after:
            for gap in range(0, self.reach + 1):
                begin = end + gap
                if begin + len(phrase) > len(tokens):
                    break
                if any(token in self.stops for token in tokens[end:begin]):
                    break
                if tuple(tokens[begin:begin + len(phrase)]) == phrase:
                    return " ".join(phrase)
        return None


class Table:
    """Everything the file says about one language, ready to match with."""

    def __init__(self, row: dict):
        self.reviewed = bool(row.get("reviewed"))
        self.entries: List[Entry] = []
        for code, items in (row.get("signs") or {}).items():
            for item in items or []:
                entry = Entry(code, item)
                if entry.usable:
                    self.entries.append(entry)
        # A phrase is tried before a word, so the longer reading is reported.
        self.entries.sort(key=lambda entry: len(entry.tokens), reverse=True)
        self.how_bad = [entry for entry in
                        (Entry(None, item) for item in row.get("how_bad") or [])
                        if entry.usable]
        denial = row.get("negation") or {}
        self.negation = (Negation(denial)
                         if denial.get("before") or denial.get("after")
                         else None)
        # Every word the table knows, in every spelling. A heard word that is
        # one of these is never taken for a different one a letter away.
        known = set()
        beside = [other for entry in self.entries for other in entry.only_with]
        for entry in self.entries + self.how_bad + beside:
            for spelling in entry.spellings() + entry.unless_next_to:
                known.update(spelling)
        if self.negation is not None:
            for phrase in self.negation.before + self.negation.after:
                known.update(phrase)
            known.update(self.negation.stops)
        self.known = frozenset(known)

    def covered(self) -> List[str]:
        """The signs this language has at least one usable word for."""
        have = {entry.code for entry in self.entries}
        return [code for code in list(RED_SIGNS) + list(AMBER_SIGNS)
                if code in have]


def _read_file() -> dict:
    return json.loads(WORDS_FILE.read_text(encoding="utf-8"))


_TABLES: Dict[str, Table] = {}
_VERSION: List[str] = []


def reload() -> None:
    """Read the file again. For a test, or a correction made on disk."""
    data = _read_file()
    built = {language: Table(row)
             for language, row in (data.get("languages") or {}).items()}
    _TABLES.clear()
    _TABLES.update(built)
    _VERSION[:] = [str(data.get("version") or "")]


def table(language: str) -> Optional[Table]:
    """The words for one language, or None where there are none.

    Read once and kept: it is a small file that ships with the code.
    """
    if not _VERSION:
        reload()
    return _TABLES.get(language)


def version() -> str:
    """Which table this is, written beside every result it produces."""
    if not _VERSION:
        reload()
    return _VERSION[0]


def reviewed(language: str) -> bool:
    """Whether a speaker has signed off this language's words."""
    found = table(language)
    return bool(found and found.reviewed)


def covered(language: str) -> List[str]:
    """The signs that can be found in this language at all. A sign that is
    not here can never be found in her own words, however clearly she says
    it; only the English reading can name it."""
    found = table(language)
    return found.covered() if found else []


def words(language: str) -> dict:
    """The table for one language as plain lists, for a screen or a report."""
    found = table(language)
    if found is None:
        return {"reviewed": False, "signs": {}, "denials_read": False}
    signs: Dict[str, List[str]] = {}
    for entry in found.entries:
        signs.setdefault(entry.code, []).append(entry.word)
    return {"reviewed": found.reviewed,
            "signs": {code: signs[code] for code in found.covered()},
            "denials_read": found.negation is not None}


# ------------------------------------------------------------ matching


def _spelt_at(tokens: List[str], at: int, entry: Entry,
              known: frozenset) -> Optional[int]:
    """Where this entry ends if it begins at `at`, or None if it does not.

    The listed spelling may be one letter out in one long word. The
    recogniser's own spellings are taken exactly.
    """
    size = len(entry.tokens)
    window = tokens[at:at + size]
    if len(window) == size:
        out = 0
        for heard, listed in zip(window, entry.tokens):
            if heard == listed:
                continue
            if (len(listed) >= FUZZY_FROM and heard not in known
                    and _one_apart(heard, listed)):
                out += 1
                continue
            out = 2
            break
        if out <= 1:
            return at + size
    for variant in entry.variants:
        if tuple(tokens[at:at + len(variant)]) == variant:
            return at + len(variant)
    return None


def _near(tokens: List[str], start: int, end: int, beside: List[Entry],
          known: frozenset) -> Optional[Tuple[int, int]]:
    """Where one of these words is said, if it is said within a few words of
    the sign: how bad it is, or a word the entry is only counted with. The
    nearest is the one reported."""
    best = None
    low = max(0, start - NEAR)
    high = min(len(tokens), end + NEAR)
    for at in range(low, high):
        for entry in beside:
            stop = _spelt_at(tokens, at, entry, known)
            if stop is None or (at < end and stop > start):
                continue            # not there, or part of the sign itself
            gap = max(at - end, start - stop, 0)
            if best is None or gap < best[0]:
                best = (gap, at, stop)
    return None if best is None else (best[1], best[2])


def _label(code: str) -> str:
    return RED_SIGNS.get(code) or AMBER_SIGNS.get(code) or code.replace("_", " ")


def _severity(code: str) -> str:
    return "red" if code in RED_SIGNS else "amber"


def _with_what_it_needs(tokens: List[str], at: int, end: int, entry: Entry,
                        found: Table) -> Optional[Tuple[int, int]]:
    """The words this match takes in once what has to be said beside it is
    counted -- how bad it is, and the entry's own companions -- or None when
    one of them is missing."""
    needed = []
    if entry.needs_how_bad:
        needed.append(found.how_bad)
    if entry.only_with:
        needed.append(entry.only_with)
    first, last = at, end
    for beside in needed:
        extra = _near(tokens, at, end, beside, found.known)
        if extra is None:
            return None
        first, last = min(first, extra[0]), max(last, extra[1])
    return first, last


def _read(text: Optional[str], language: Optional[str]
          ) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    """What her words name, and what they name only to deny.

    Two maps by sign: the signs found, and the signs whose word was heard
    with a denying word close before it. The second is kept, not thrown
    away: see find_denied().
    """
    found = table(language or "")
    tokens = normalise(text or "")
    if found is None or not tokens:
        return {}, {}

    hits: Dict[str, dict] = {}
    # Where a sign was said and denied. A shorter entry for the same sign
    # inside those words is denied with them.
    denied: Dict[str, List[Tuple[int, int]]] = {}
    taken_back: Dict[str, dict] = {}
    for at in range(len(tokens)):
        for entry in found.entries:
            if entry.code in hits:
                continue
            end = _spelt_at(tokens, at, entry, found.known)
            if end is None or entry.set_aside(tokens, at, end):
                continue
            if any(start <= at and end <= stop
                   for start, stop in denied.get(entry.code, [])):
                continue
            by = (found.negation.takes_back(tokens, at, end)
                  if found.negation is not None else None)
            span = _with_what_it_needs(tokens, at, end, entry, found)
            if by:
                denied.setdefault(entry.code, []).append((at, end))
                if span is not None:
                    taken_back.setdefault(entry.code, {
                        "matched": " ".join(tokens[at:end])[:MATCHED_MAX],
                        "word": entry.word, "means": entry.means,
                        "denied_by": by})
                continue
            if span is not None:
                hits[entry.code] = {
                    "matched": " ".join(tokens[span[0]:span[1]])[:MATCHED_MAX],
                    "word": entry.word, "means": entry.means}
    return hits, taken_back


def find_denied(text: Optional[str], language: Optional[str]) -> List[Dict[str, str]]:
    """The signs whose word she said with a denying word before it.

    They are not signs and raise nothing. But the denial is read from a word
    or two, by a table no speaker has checked, in the recogniser's spelling:
    Twi "ɛnyɛ" and Dagbani "bi" are ordinary words that stand in many
    sentences. If the reading is wrong, a real sign has been taken away. So
    the worker is told what was heard and why no alert was raised, and
    listens. A sign that is also named plainly elsewhere in the message is
    a sign, and is not listed here.

    Returns {code, label, severity, matched, word, means, denied_by}, in the
    engine's order.
    """
    hits, taken_back = _read(text, language)
    order = list(RED_SIGNS) + list(AMBER_SIGNS)
    return [{"code": code, "label": _label(code), "severity": _severity(code),
             "matched": taken_back[code]["matched"],
             "word": taken_back[code]["word"],
             "means": taken_back[code]["means"],
             "denied_by": taken_back[code]["denied_by"]}
            for code in order if code in taken_back and code not in hits]


def find_signs(text: Optional[str], language: Optional[str]) -> List[Dict[str, str]]:
    """The danger signs named in her own words, each with the word that did it.

    `text` is what the recogniser wrote, in `language`. Returns a list of
    {code, label, severity, matched, word, means}, emergencies first, in the
    order the engine lists them -- the same codes and the same order as the
    English reading, so the two can be laid side by side.

      matched   her words as the recogniser wrote them, made plain
      word      the entry in danger_words.json that they were taken for
      means     what that entry means in English, for a worker who does not
                speak her language

    An empty list means nothing was recognised -- never that nothing is
    wrong. A language with no table (English among them) gives an empty list.
    """
    hits, _ = _read(text, language)
    order = list(RED_SIGNS) + list(AMBER_SIGNS)
    return [{"code": code, "label": _label(code), "severity": _severity(code),
             "matched": hits[code]["matched"], "word": hits[code]["word"],
             "means": hits[code]["means"]}
            for code in order if code in hits]
