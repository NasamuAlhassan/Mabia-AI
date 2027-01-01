"""Finding danger signs in what a woman said, once it is in English.

She says what is wrong in her own words and her own language. The language
service turns that into English; this module reads the English and names the
danger signs in it, using the codes the risk engine already knows
(engines/risk.py: RED_SIGNS and AMBER_SIGNS). It decides nothing. What it
finds is put in front of her health worker together with her own words and the
recording, and the worker decides.

**The English is the second reading, not the only one.** The translation
loses the sign far more often than the recogniser does (measured:
docs/evaluation/voice-understanding.md), so her own words are read first, in
her language, from a table of words (her_words.py). read_message() at the
foot of this file runs both and says, for each sign, which way it was found.
The rules below are the English half, and are unchanged by that.

**Rules, not a model, on purpose.** Every match can be traced to one pattern
in this file and is returned with the words that matched, so a worker, a
clinician or a judge can see why a sign was named and say the rule is wrong.
A classifier trained on nothing we have would be harder to explain, harder to
correct, and no better tested.

**How a sentence is read.** The approach is the one clinical text tools have
used for twenty years (NegEx, Chapman et al. 2001; ConText, Harkema et al.
2009): look for a phrase that names the sign, then look around it for words
that take it back.

  1. The text is lowered, contractions are spelt out ("don't" -> "do not"),
     and it is cut into sentences.
  2. Phrases that only look like a sign are set aside first: "blood
     pressure", "blood donor", "yellow fever card", a broken water pot.
  3. Each sign has a short list of patterns. Three signs are only named when
     the sentence also says how bad it is, because that is how the engine
     defines them: a *bad* headache, *severe* abdominal pain, vomiting that
     *does not stop*.
  4. A match is dropped when it is taken back:
       - denied before it   "no bleeding", "I am not bleeding", "without
                            fever", "I have stopped bleeding"
       - ended after it     "the bleeding has stopped", "the fever is gone"
       - only supposed      "if I start bleeding", "in case of fever"
       - somebody else's    "my husband has a bad headache"
       - from another time  "in my last pregnancy I bled"
     A denial reaches a few words forward and stops at "but", "and",
     "because" or a new "I", so "I am not well and I am bleeding" is still
     bleeding. "It has not stopped" is not a denial: the sign goes on.

**Which way it leans.** Towards naming a sign. A false alarm costs a worker a
minute with the recording; a miss costs what this platform exists to prevent.
So a denial has to be close and plain to count, and anything unclear is left
standing. And whatever this finds or misses, the message itself always reaches
the worker: see voice_reports.py.

Pure: no database, no network, no clock. Measured, not assumed -- see
backend/scripts/eval_voice.py and docs/evaluation/voice-understanding.md.
"""
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from . import her_words
from .engines.risk import AMBER_SIGNS, RED_SIGNS

# Changed whenever a rule changes, and written beside every result, so that a
# finding on her record or a number in the evaluation can be traced to the
# rules that produced it.
RULES_VERSION = "2027-01-01.2"


# ------------------------------------------------------------- normalising


_CONTRACTIONS = (
    (r"\bcan't\b", "can not"), (r"\bcannot\b", "can not"),
    (r"\bwon't\b", "will not"), (r"\bshan't\b", "shall not"),
    (r"\bain't\b", "is not"),
    (r"n't\b", " not"),
    (r"\bi'm\b", "i am"), (r"\bi've\b", "i have"), (r"\bi'd\b", "i had"),
    (r"\bi'll\b", "i will"),
    (r"\b(it|he|she|that|there|baby|child)'s\s+(not|been|stopped|gone)\b",
     r"\1 is \2"),
    (r"\b(it|he|she|that|there)'s\b", r"\1 is"),
    (r"'re\b", " are"), (r"'ve\b", " have"), (r"'ll\b", " will"),
    # Whatever "'s" is left is a possessive: "my baby's movements".
    (r"'s\b", ""),
)


def normalise(text: str) -> str:
    """Lower case, plain apostrophes, contractions spelt out, one space."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("`", "'")
    for pattern, replacement in _CONTRACTIONS:
        text = re.sub(pattern, replacement, text)
    # "has not" and "hasn't" are now the same; so are stray quote marks.
    text = re.sub(r"[\"\u201c\u201d()\[\]]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _sentences(text: str) -> List[str]:
    return [part.strip() for part in re.split(r"[.!?;\n]+", text)
            if part.strip()]


# Things that read like a sign and are not one. Replaced by a neutral word
# before any pattern is tried, so "blood pressure" can never be bleeding.
_BENIGN = [
    r"\bblood (?:pressure|tests?|donors?|group|type|tonic|sugar|samples?|"
    r"bank|transfusion|relatives?|relations?)\b",
    r"\b(?:giv(?:e|es|ing|en)|gave|donat(?:e|es|ed|ing)|find(?:ing)? someone "
    r"to give) (?:my |her |his |some )?blood\b",
    r"\b(?:nose ?bleed(?:s|ing)?|bleeding (?:from )?(?:my |the )?"
    r"(?:nose|gums?|finger|tooth|teeth|cut|wound)|(?:nose|gums?|finger|"
    r"tooth|cut|wound) (?:is |are |was |were |has been |keeps? )?"
    r"bleed(?:s|ing)?)\b",
    r"\byellow fever\b",
    r"\b(?:hay|typhoid|malaria|lassa) fever (?:vaccine|injection|card|"
    r"medicine|drugs?|tablets?)\b",
    r"\bwater (?:pot|pipe|tap|bucket|tank|bottle|container|calabash|bill|"
    r"pump|well)\b",
    r"\b(?:pot|pipe|tap|bucket|tank|bottle|calabash|roof|pump)\b[^,]{0,25}"
    r"\b(?:broke|broken|burst|leak(?:s|ing|ed)?)\b",
    r"\bkeep(?:s|ing)? fit\b", r"\b(?:am|is|are|feel|feeling) (?:very |so )?fit\b",
    r"\b(?:does|do|did|will) not fit\b", r"\bfit(?:s|ted)? (?:me|her|well|in)\b",
    r"\bbad breath\b", r"\bbreathing exercises?\b",
]
_BENIGN_RE = re.compile("|".join(_BENIGN))


def _set_aside(sentence: str) -> str:
    """Blank out look-alikes, keeping every other character where it was."""
    return _BENIGN_RE.sub(lambda m: "_" * len(m.group(0)), sentence)


# ---------------------------------------------------------------- the rules


# How bad: the words that turn "a headache" into "a bad headache". A word
# here does not count when it is itself taken back ("not too bad").
_SEVERE = re.compile(
    r"\b(?:severe(?:ly)?|bad(?:ly)?|terribl[ey]|serious(?:ly)?|sharp|"
    r"strong(?:ly)?|unbearabl[ey]|intense(?:ly)?|excruciating|awful|worst|"
    r"worse|horribl[ey]|heav(?:y|ily)|great|too much|so much|very much|"
    r"a lot|really|extremely|very|killing me|can not bear|can not stand|"
    r"can not sleep|can not walk|can not work|can not stand up|"
    r"will not stop|does not stop|has not stopped|not stopping|"
    r"will not go|does not go|not going away|has not gone|"
    r"persistent(?:ly)?|constant(?:ly)?|continuous(?:ly)?|all day|all night|"
    r"every day|since (?:yesterday|morning|last night|\w+day)|"
    r"for (?:\w+ )?(?:days|weeks|nights))\b")

# How often: what makes vomiting the engine's "persistent vomiting".
_PERSISTENT = re.compile(
    r"\b(?:keep(?:s)?|kept|always|all the time|every time|everything|"
    r"anything|all day|all night|every day|many times|several times|"
    r"\w+ times|too much|a lot|so much|can not stop|will not stop|"
    r"does not stop|has not stopped|not stopping|non-?stop|"
    r"persistent(?:ly)?|constant(?:ly)?|continuous(?:ly)?|repeatedly|"
    r"again and again|over and over|whenever|whatever|"
    r"since (?:yesterday|morning|last night|\w+day)|"
    r"for (?:\w+ )?(?:days|weeks|nights)|can not keep|nothing stays)\b")

_LITTLE = re.compile(r"\b(?:not|no|a little|little|slight(?:ly)?|small|mild"
                     r"(?:ly)?|a bit|bit of)\s+(?:so |too |very |that |a )?$")

_HEAD = (r"\bheadaches?\b",
         r"\bhead\b[^,]{0,14}\b(?:hurt(?:s|ing)?|ach(?:e|es|ing)|"
         r"pain(?:s|ing|ful|ed)?|pound(?:s|ing)?|throb(?:s|bing)?|"
         r"bang(?:s|ing)?|beat(?:s|ing)?|split(?:s|ting)?|burst(?:s|ing)?)\b",
         r"\b(?:pains?|aches?|aching)\b[^,]{0,8}\b(?:in|on|of) (?:my |the )?"
         r"head\b")

_BELLY = r"(?:stomach|abdomen|abdominal|belly|tummy|womb|lower abdomen)"
_ABDOMEN = (r"\b(?:stomach ?aches?|belly ?aches?|tummy ?aches?|"
            r"abdominal (?:pains?|cramps?))\b",
            r"\b" + _BELLY + r"\b[^,]{0,14}\b(?:hurt(?:s|ing)?|ach(?:e|es|ing)|"
            r"pain(?:s|ing|ful|ed)?|cramp(?:s|ing)?|cut(?:s|ting)|"
            r"twist(?:s|ing)?|burn(?:s|ing)?)\b",
            r"\b(?:pains?|aches?|aching|cramps?|hurt(?:s|ing)?)\b[^,]{0,10}"
            r"\b(?:in|at|on|of|around) (?:my |the )?(?:lower )?" + _BELLY + r"\b")

_BABY = r"(?:baby|babies|child|unborn|foetus|fetus|infant|little one)"
_MOVE = (r"(?:mov(?:e|es|ing|ed|ement|ements)|kick(?:s|ing|ed)?|"
         r"turn(?:s|ing|ed)?|play(?:s|ing|ed)?|stir(?:s|ring|red)?)")
_URINE = (r"(?:urinat\w+|urine|pee(?:s|ing)?|piss(?:es|ing)?|"
          r"pass(?:es|ing)? (?:water|urine)|wee(?:ing)?)")
_HURT = (r"(?:pain(?:s|ful|ing)?|hurt(?:s|ing)?|burn(?:s|ing)?|"
         r"sting(?:s|ing)?|pepper(?:s|ish|y)?|sore)")


class Rule:
    """One danger sign: its patterns, and what would make a match not count."""

    def __init__(self, code: str, patterns, *, needs: Optional[re.Pattern] = None,
                 unless=(), ends: bool = True, own: bool = True):
        self.code = code
        self.patterns = [re.compile(p) for p in patterns]
        self.needs = needs            # a how-bad / how-often word, same sentence
        self.unless = [re.compile(p) for p in unless]
        self.ends = ends              # "...has stopped" after it takes it back
        self.own = own                # "my husband's ..." is not hers


RULES = [
    Rule("bleeding", (
        r"\bbleed(?:s|ing)?\b", r"\bbled\b", r"\bha?emorrhag\w*\b",
        r"\bblood\b[^,]{0,30}\b(?:com(?:e|es|ing)|came|flow(?:s|ing|ed)?|"
        r"pour(?:s|ing|ed)?|drip(?:s|ping|ped)?|run(?:s|ning)?|ran|"
        r"leak(?:s|ing|ed)?|gush(?:es|ing|ed)?|ooz(?:es|ing|ed)?)\b",
        r"\b(?:see|sees|saw|seeing|seen|notic(?:e|ed|ing)|los(?:e|ing|t)|"
        r"pass(?:ing|ed)?|spot(?:ting|ted)?|discharg(?:e|ed|ing))\b"
        r"[^,]{0,20}\bblood\b",
        r"\bblood\b[^,]{0,25}\b(?:vagina|private parts?|birth canal|womb|"
        r"between my legs|down there|underwear|pants?|cloth)\b",
        r"\b(?:there is|there was|i have|i had|with) (?:some |a lot of |much |"
        r"heavy |fresh )?blood\b",
        r"\bspotting\b")),
    Rule("convulsions", (
        r"\bconvuls\w*\b", r"\bseizures?\b", r"\bepilep\w*\b",
        r"\b(?:had|have|having|has|got|get(?:s|ting)?|suffer(?:s|ed|ing)?|"
        r"a|the|my) fits?\b", r"\bfits\b", r"\bfitting\b",
        r"\b(?:shak(?:e|es|ing)|shook|jerk(?:s|ing|ed)?|trembl(?:e|es|ing|ed))"
        r"\b[^,]{0,20}\b(?:uncontroll\w+|violent(?:ly)?|all over|whole body)\b",
        r"\b(?:whole |entire )?body\b[^,]{0,12}\b(?:shak(?:es|ing)|shook|"
        r"jerk(?:s|ing|ed)|stiff(?:en(?:s|ed|ing)?)?)\b[^,]{0,25}"
        r"\b(?:fell|fall(?:s|ing)?|uncontroll\w+|violent(?:ly)?|"
        r"could not (?:stop|control))\b",
        r"\b(?:fell|fall|fallen)\b[^,]{0,20}\b(?:shak(?:e|es|ing)|shook|"
        r"jerk(?:s|ing|ed)?|foam(?:s|ing|ed)?)\b")),
    Rule("severe_headache", _HEAD + (
        # Blurred vision is the other half of the engine's sign, and needs no
        # "how bad" -- see _standalone below.
        r"\b(?:blurr?(?:ed|y)?|blurring|dim|cloudy|foggy|hazy|double|misty)\b"
        r"[^,]{0,15}\b(?:vision|sight|eyes?|see(?:ing)?)\b",
        r"\b(?:vision|sight|eyes?|see(?:ing)?)\b[^,]{0,20}\b(?:blurr?(?:ed|y)?|"
        r"blurring|dim|cloudy|foggy|hazy|misty|unclear|not clear|double|"
        r"darkness|dark)\b",
        r"\b(?:can not|could not|unable to|not able to|do not|did not|"
        r"hardly|barely)\b see\b[^,]{0,12}\b(?:well|clear(?:ly)?|"
        r"proper(?:ly)?|anything|good|right|far|again)\b",
        r"\b(?:can not|could not) see\b",
        r"\bsee(?:ing)?\b[^,]{0,10}\b(?:spots|stars|flashes|flashing lights?)\b"),
        needs=_SEVERE),
    Rule("reduced_fetal_movement", (
        r"\b" + _BABY + r"\b[^,]{0,25}\b(?:not|no longer|never|stopped|"
        r"hardly|barely|rarely|seldom|less|little|reduced|slow(?:ed|er|ly)?|"
        r"weak(?:er|ly)?|fewer)\b[^,]{0,15}\b" + _MOVE + r"\b",
        r"\b" + _BABY + r"\b[^,]{0,12}\b" + _MOVE + r"\b[^,]{0,12}\b(?:less|"
        r"much less|little|reduced|slow(?:ly|er)?|weak(?:ly|er)?|"
        r"not as (?:much|before|usual)|have stopped|has stopped|stopped|"
        r"no more|fewer)\b",
        r"\b" + _MOVE + r"\b[^,]{0,12}\b(?:of|from) (?:my |the )?" + _BABY
        + r"\b[^,]{0,20}\b(?:less|reduced|stopped|slow(?:ed|er)?|weak(?:er)?|"
        r"fewer|gone)\b",
        r"\b(?:can not|could not|do not|did not|have not|has not|no longer|"
        r"not|never|hardly|barely)\b[^,]{0,8}\b(?:feel(?:s|ing)?|felt)\b"
        r"[^,]{0,22}\b(?:" + _BABY + r"|kicks?|kicking|movements?|moving)\b",
        r"\b" + _BABY + r"\b[^,]{0,12}\b(?:is |has been |has gone |has become |"
        r"went |was )(?:very |so |too )?(?:quiet|silent)\b",
        r"\b" + _BABY + r"\b[^,]{0,12}\b(?:is |has been |was )(?:very |so |"
        r"too )?still\b(?!\s+(?:mov|kick|play|turn|alive|fine|ok|well|there|"
        r"grow|in))",
        r"\bno (?:movements?|kicks?|kicking)\b"),
        unless=(r"\b(?:not|never)\s+(?:yet\s+)?(?:stop(?:s|ped|ping)?|reduced|"
                r"slowed|less)\b",
                r"\bwithout stopping\b", r"\bnon-?stop\b",
                r"\bkeeps? (?:on )?" + _MOVE + r"\b",
                r"\b" + _MOVE + r"\b (?:a lot|too much|very much|so much|"
                r"very well|well|fine|normally|as usual|strongly)\b"),
        ends=False, own=False),
    Rule("water_broken", (
        r"\bwaters?\b[^,]{0,14}\b(?:broke|broken|burst(?:ed)?|"
        r"leak(?:s|ing|ed)?|gush(?:es|ing|ed)?|coming out|came out|"
        r"pour(?:s|ing|ed)?|flow(?:s|ing|ed)?|running down|gone)\b",
        r"\b(?:broke|broken|burst) (?:my |the )?waters?\b",
        r"\b(?:fluid|liquid|water)\b[^,]{0,25}\b(?:com(?:es|ing)|came|"
        r"leak(?:s|ing|ed)?|flow(?:s|ing|ed)?|pour(?:s|ing|ed)?|"
        r"run(?:s|ning)?|drip(?:s|ping|ped)?|gush(?:es|ing|ed)?)\b[^,]{0,30}"
        r"\b(?:vagina|private parts?|birth canal|down (?:my|the) legs?|"
        r"between my legs|down there|from me|out of me|womb|under me)\b"),
        ends=False),
    Rule("severe_abdominal_pain", _ABDOMEN, needs=_SEVERE),
    Rule("difficulty_breathing", (
        r"\b(?:can not|could not|unable to|not able to|hard to|difficult to|"
        r"hard for me to|difficult for me to|"
        r"struggl\w+ to|trouble|difficulty|difficulties|problems?|hard time|"
        r"hardly|barely)\b[^,]{0,14}\bbreath(?:e|es|ing)?\b",
        r"\b(?:short(?:ness)? of breath|out of breath|breathless(?:ness)?|"
        r"gasp(?:s|ing|ed)?|suffocat\w+)\b",
        r"\bbreath(?:ing|e|es)?\b[^,]{0,18}\b(?:hard|difficult|difficulty|"
        r"heavy|heavily|fast|short|painful|a problem|troubl\w+|not easy|"
        r"labou?red|tight|stops?|stopped|ceas\w+)\b",
        r"\b(?:can not|could not)\b[^,]{0,8}\b(?:catch|get)\b[^,]{0,8}"
        r"\bbreath\b"),
        ends=False),
    Rule("unconscious", (
        r"\bfaint(?:ed|ing|s)\b", r"\bcollaps(?:e|ed|es|ing)\b",
        r"\bunconscious(?:ness)?\b", r"\bpass(?:ed|ing|es)? out\b",
        r"\bblack(?:ed|ing)? out\b",
        r"\b(?:los(?:t|e|es|ing)|loss of) consciousness\b",
        r"\b(?:fell|fall|fallen) (?:down )?and (?:i )?"
        r"(?:did not|could not|can not) "
        r"(?:wake|get up|respond|know|remember)\b"),
        ends=False),
    Rule("fever", (
        r"\bfevers?\b", r"\bfeverish\b", r"\bhigh temperature\b",
        r"\btemperature\b[^,]{0,10}\b(?:high|hot|rising|risen|up|too much)\b",
        r"\b(?:body|skin|forehead)\b[^,]{0,12}\b(?:is |feels |feel |was |are |"
        r"has become |became |gets |getting )(?:very |so |too |really )?"
        r"(?:hot|burning|heated|warm)\b",
        r"\bhot body\b", r"\bbody heat\b", r"\bburning up\b",
        r"\bbody\b[^,]{0,6}\bon fire\b")),
    Rule("swelling", (
        r"\b(?:face|hands?|fingers?|eyes|eyelids|whole body|entire body)\b"
        r"[^,]{0,22}\b(?:swollen|swelling|swell(?:s|ed)?|swole|puff(?:y|ed)|"
        r"bloated)\b",
        r"\b(?:swollen|swelling|swell(?:s|ed|ing)?|puff(?:y|ed|iness)|bloated)"
        r"\b[^,]{0,22}\b(?:face|hands?|fingers?|eyes|eyelids|whole body|"
        r"entire body|all over)\b")),
    Rule("severe_vomiting", (
        r"\bvomit(?:s|ing|ed)?\b", r"\bthrow(?:s|ing)? up\b", r"\bthrew up\b",
        r"\bthrown up\b", r"\bbring(?:s|ing)? up (?:food|everything|all)\b"),
        needs=_PERSISTENT),
    Rule("painful_urination", (
        r"\b" + _HURT + r"\b[^,]{0,28}\b" + _URINE + r"\b",
        r"\b" + _URINE + r"\b[^,]{0,28}\b" + _HURT + r"\b")),
]

# Patterns within a rule that stand without the how-bad word the rest of the
# rule needs. For the headache rule that is everything about her sight: the
# engine's sign is "severe headache with blurred vision", the call asks "a bad
# headache, or blurred vision", and blurred vision has no mild form worth
# waiting on.
_STANDALONE = {"severe_headache": len(_HEAD)}


# ------------------------------------------------------------ taking it back


# Where a denial or another person's illness stops reaching. A new "I" is a
# stop: "I am not feeling well I have a fever" arrives without its comma more
# often than with it, and the fever in it is real.
# "So" and "since" join two thoughts only when a new subject follows: "so I
# came" does, "so much" and "since yesterday" do not.
_JOINS = (r"\b(?:but|however|although|though|except|yet|and|because|then|"
          r"while|when|which{})\b|\b(?:so|since)(?=\s+(?:i|my|the|it|we|she|"
          r"he|they|this|there|now)\b)|,\s*(?=(?:i|my|the|it|there|we|she|he|"
          r"they|this|that|am|is|are|was|were|have|has|had|do|does|did|can|"
          r"will|now)\b)")
_STOP = re.compile(_JOINS.format("|i"))
# A supposition runs on through its own "I": "if I start bleeding".
_STOP_SUPPOSED = re.compile(_JOINS.format(""))

# "It has not stopped" means it goes on. Read before anything else, so the
# "not" is not taken for a denial and the "stopped" is not taken for an end.
_GOES_ON = re.compile(
    r"\b(?:can not|will not|would not|could not|does not|do not|did not|"
    r"has not|have not|had not|is not|are not|not|never|no sign of)\s+"
    r"(?:yet\s+)?(?:stop(?:ped|ping|s)?|end(?:ed|ing|s)?|ceas(?:e|ed|ing)|"
    r"gone(?: away)?|go(?:ing|es)? away|finish(?:ed)?|clear(?:ed)?|"
    r"left(?: me)?|disappear(?:ed)?|over)\b")

_DENIED = re.compile(
    r"\b(?:not|never|without|none|neither|nor|no longer|no more|free of|"
    r"free from|no sign of|no signs of|stopped|stop|ceased|rid of|absence of|"
    r"lack of|do not have|did not have|have no|has no|had no|there is no|"
    r"there was no|there are no)\b")
_NO = re.compile(r"\bno\b(?!\s+(?:i|my|we|it|the|she|he|they|you|this|that|"
                 r"there|longer|more|sign|signs)\b)")

_ENDED = re.compile(
    r"^\s*(?:(?:it|that|this)\s+)?(?:has |have |had |is |was |are |were )?"
    r"(?:now |already |all |completely |just |since )?(?:stopped|gone|ended|"
    r"finished|ceased|cleared|disappeared|over|no more|not there|"
    r"not present|absent|healed|left me|left|went away|gone away|"
    r"not come back|not returned)\b")

_SUPPOSED = re.compile(
    r"\b(?:if|in case|whether|unless|prevent(?:s|ing)?|avoid(?:s|ing)?|"
    r"watch (?:out )?for|look out for|check(?:ing)? for|afraid of|fear of|"
    r"scared of|told me about|warned me about|asked (?:me )?(?:about|if|"
    r"whether)|what is|what are|how to know|signs? of)\b")

_OTHER_PERSON = re.compile(
    r"\b(?:my|the|our|her|his) (?:husband|sister|brother|mother|father|son|"
    r"daughter|friend|neighbou?r|co-?wife|rival|aunt|uncle|grand\w+|"
    r"children|kids?|boy|girl|first ?born|other child|older child|in-?law|"
    r"mother-in-law|father-in-law)\b")
_MINE = re.compile(r"\b(?:i|me|my|mine|myself)\b")

_ANOTHER_TIME = re.compile(
    r"\b(?:last (?:year|pregnancy|time|month)|(?:my |the )?(?:previous|first|"
    r"other|earlier) pregnanc\w+|years? ago|months ago|long ago|"
    r"when i was (?:a child|young|small|a girl)|as a child|in the past|"
    r"used to)\b")

# How many words a denial reaches forward, and an ending reaches back.
REACH = 6


def _reach_before(sentence: str, start: int, stop=_STOP) -> str:
    """The few words before a match that could be talking about it."""
    before = _GOES_ON.sub(lambda m: "~" * len(m.group(0)), sentence[:start])
    last = None
    for last in stop.finditer(before):
        pass
    if last is not None:
        before = before[last.end():]
    return " ".join(before.split()[-REACH:])


def _reach_after(sentence: str, end: int) -> str:
    after = _GOES_ON.sub(lambda m: "~" * len(m.group(0)), sentence[end:])
    stop = _STOP.search(after)
    if stop is not None:
        after = after[:stop.start()]
    return " ".join(after.split()[:REACH])


def _taken_back(rule: Rule, sentence: str, start: int, end: int) -> bool:
    before = _reach_before(sentence, start)
    if _DENIED.search(before) or _NO.search(before):
        return True
    if _SUPPOSED.search(_reach_before(sentence, start, _STOP_SUPPOSED)):
        return True
    if rule.ends and _ENDED.search(_reach_after(sentence, end)):
        return True
    if rule.own:
        # Somebody else, named before the sign, with no "I" or "my" between.
        whole = sentence[:start]
        other = None
        for other in _OTHER_PERSON.finditer(whole):
            pass
        if (other is not None and not _STOP.search(whole[other.end():])
                and not _MINE.search(whole[other.end():])):
            return True
    # Another time altogether: judged on the part of the sentence the match
    # sits in, so "last time I bled, and now I am bleeding again" still counts.
    left, right = _clause(sentence, start, end)
    return bool(_ANOTHER_TIME.search(sentence[left:right]))


def _clause(sentence: str, start: int, end: int) -> Tuple[int, int]:
    """The stretch of the sentence a match sits in, between two joins."""
    left = 0
    for join in _STOP_SUPPOSED.finditer(sentence[:start]):
        left = join.end()
    join = _STOP_SUPPOSED.search(sentence[end:])
    return left, end + (join.start() if join else len(sentence) - end)


def _how_bad(rule: Rule, sentence: str, start: int,
             end: int) -> Optional[Tuple[int, int]]:
    """Where she says how bad or how often, if she does.

    Only in the same part of the sentence as the sign: "I have a headache and
    I am very tired" says nothing about the headache. The nearest such word
    is the one reported.
    """
    left, right = _clause(sentence, start, end)
    best = None
    for found in rule.needs.finditer(sentence, left, right):
        if _LITTLE.search(sentence[left:found.start()]):
            continue            # "not too bad", "a little"
        gap = max(found.start() - end, start - found.end(), 0)
        if best is None or gap < best[0]:
            best = (gap, found.start(), found.end())
    return None if best is None else (best[1], best[2])


# ------------------------------------------------------------------ reading


def _label(code: str) -> str:
    return RED_SIGNS.get(code) or AMBER_SIGNS.get(code) or code.replace("_", " ")


def _severity(code: str) -> str:
    return "red" if code in RED_SIGNS else "amber"


def find_signs(english_text: str) -> List[Dict[str, str]]:
    """The danger signs named in one English text, each with what matched.

    Returns a list of {code, label, severity, matched}, emergencies first, in
    the order the engine lists them. `code` is the engine's own ("bleeding",
    "severe_headache", ...), so it can go straight into a reason code as
    "sign." + code. `matched` is her words as this read them, for the worker.
    An empty list means nothing was recognised -- never that nothing is wrong.
    """
    found: Dict[str, str] = {}
    for original in _sentences(normalise(english_text)):
        sentence = _set_aside(original)
        for rule in RULES:
            if rule.code in found:
                continue
            if any(bar.search(sentence) for bar in rule.unless):
                continue
            standalone_from = _STANDALONE.get(rule.code)
            for index, pattern in enumerate(rule.patterns):
                phrase = None
                for match in pattern.finditer(sentence):
                    start, end = match.start(), match.end()
                    if _taken_back(rule, sentence, start, end):
                        continue
                    needs_more = rule.needs is not None and (
                        standalone_from is None or index < standalone_from)
                    if needs_more:
                        extra = _how_bad(rule, sentence, start, end)
                        if extra is None:
                            continue
                        start, end = min(start, extra[0]), max(end, extra[1])
                    phrase = original[start:end].strip()
                    break
                if phrase:
                    found[rule.code] = phrase[:120]
                    break

    order = list(RED_SIGNS) + list(AMBER_SIGNS)
    return [{"code": code, "label": _label(code), "severity": _severity(code),
             "matched": found[code]}
            for code in order if code in found]


def red_signs(signs: List[Dict[str, str]]) -> List[str]:
    """The codes among these that are an emergency on their own."""
    return [sign["code"] for sign in signs if sign["code"] in RED_SIGNS]


def reason_codes(signs: List[Dict[str, str]]) -> List[str]:
    """The same signs as the engine's reason codes: "sign.bleeding"."""
    return ["sign." + sign["code"] for sign in signs]


# ------------------------------------------------------ both ways of reading


# How a sign was found: in her own words, in her language, or in the English
# the language service made of them.
HER_WORDS = "her_words"
ENGLISH = "english"


def read_message(words: Optional[str], language: Optional[str],
                 english: Optional[str]) -> List[Dict[str, Optional[str]]]:
    """Every danger sign named in one message, whichever way it was found.

    `words` is what the recogniser wrote, in `language`; `english` is the
    language service's translation of it, or None when there is none. Her own
    words are read from the table in language/danger_words.json
    (her_words.py) and the English by the rules above, and the two are put
    together: a sign named either way is named.

    Returns a list, emergencies first, of

      code, label, severity   as find_signs gives them
      matched                 the words that matched: hers, as the recogniser
                              wrote them, when via is "her_words"; the
                              English ones when via is "english"
      via                     "her_words" or "english". Her own words come
                              first: a sign found both ways is "her_words"
      word, means             the table's entry that her words were taken
                              for and what it means in English; None when
                              the sign was found in the English only
      english_matched         the English words that matched as well, when
                              both readings name the sign; None otherwise

    Neither reading can take away what the other found. A translation that
    says "not" where she said no such thing is as likely as one that drops
    the sign, and a worker listens either way.

    A call in English has one reading, the rules above: its words are the
    English.
    """
    own = []
    if words and language and language != "english":
        own = her_words.find_signs(words, language)
    by_code: Dict[str, Dict[str, Optional[str]]] = {}
    for sign in find_signs(english or "") if english else []:
        by_code[sign["code"]] = dict(sign, via=ENGLISH, word=None, means=None,
                                     english_matched=None)
    for sign in own:
        also = by_code.get(sign["code"])
        by_code[sign["code"]] = dict(
            sign, via=HER_WORDS,
            english_matched=also["matched"] if also else None)
    order = list(RED_SIGNS) + list(AMBER_SIGNS)
    return [by_code[code] for code in order if code in by_code]


def said_with_not(words: Optional[str], language: Optional[str],
                  signs: List[Dict[str, Optional[str]]]) -> List[Dict[str, str]]:
    """The danger words she said with a denying word before them, for her
    worker to see beside the message.

    These raise nothing: "I am not bleeding" is not an emergency. But the
    "not" is read from one short word in a table no speaker has checked, and
    a wrong reading would take a real sign away without a trace. So it is
    written down -- which word, and which word was taken for "not" -- and the
    worker listens. A sign that `signs` already names, by either reading, is
    an alert and is not repeated here. See her_words.find_denied().
    """
    if not words or not language or language == "english":
        return []
    named = {sign.get("code") for sign in signs}
    return [note for note in her_words.find_denied(words, language)
            if note["code"] not in named]
