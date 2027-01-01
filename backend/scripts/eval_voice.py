"""Does what she says survive the pipeline? A measurement, run for real.

The demo stage lets a woman answer aloud and leave a message in her own
words. This script measures how much of the meaning gets through, per
language, against the live language service:

    English sentence  (written for this: a danger sign in plain first person)
      -> her language          the service's translator
      -> speech                the service's machine voice
      -> words                 the service's recogniser
      -> English               the service's translator, the other way
      -> danger signs          app/understanding.py, the same rules the app runs

and the same for sentences that name no danger sign (how often is one found
anyway?) and for spoken yes and no (app/language/yesno.py).

The app reads a message two ways, and both are scored, apart and together:

    words (what the recogniser wrote, in her language)
      -> danger signs          app/her_words.py: the table of words in her
                               language, app/language/danger_words.json
    words -> English -> danger signs        as above

A sign named either way is named; that is what the app does, and the "either
way" figures are the ones that describe it.

**Held out.** Each sign has three wordings. The first was looked at while the
rules and the table of words were made. The second and third were not: the
table was built without seeing what the service made of them. See
`wordings_looked_at` in danger_words.json, and the report, which says it
again beside the numbers.

**What this is and is not.** The speech is a machine voice reading a machine
translation. It is not a recording of a woman in Tolon. It answers one
question -- does the meaning survive the chain of models -- and it is an
upper bound on nothing and a lower bound on nothing by itself:

  * a real voice on a real phone line is harder for the recogniser than a
    clean synthetic one, which makes these numbers optimistic;
  * but the first step, English into her language, is not part of the real
    pipeline at all (a woman speaks her language; nobody translates into
    it), and where that translator is weak these numbers are pessimistic.

So every sentence is also run without the speech (`text_only`: into her
language and straight back), which shows how much is lost to translation
alone, and the recogniser is scored on its own against the text the voice was
given (character error rate). Field recordings are the measurement that
matters, and this is not a substitute for them.

**Polite by construction.** The service is a free, shared machine. One call
at a time, a pause between calls, a ceiling on the number of calls, and it
stops by itself if the service fails several times in a row. Every answer the
service gives is written to a file as it arrives, so a run that stops can be
started again and picks up where it left off.

    cd backend
    TEKYEREMA_URL=https://...  .venv/Scripts/python.exe scripts/eval_voice.py --limit 3
    TEKYEREMA_URL=https://...  .venv/Scripts/python.exe scripts/eval_voice.py
    .venv/Scripts/python.exe scripts/eval_voice.py --report-only

Writes docs/evaluation/voice-understanding.json (every sentence and what
became of it) and docs/evaluation/voice-understanding.md (the table).
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import sys
import time
import unicodedata
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app import her_words, understanding           # noqa: E402
from app.engines.risk import RED_SIGNS             # noqa: E402
from app.language import wav, yesno                # noqa: E402

DATA_FILE = Path(__file__).with_name("eval_voice_data.json")
SCRIPT_FILE = BACKEND / "app" / "language" / "translations.json"
OUT_DIR = REPO / "docs" / "evaluation"
CALLS_FILE = OUT_DIR / "voice-understanding.calls.jsonl"
JSON_FILE = OUT_DIR / "voice-understanding.json"
MD_FILE = OUT_DIR / "voice-understanding.md"

ARMS = ("signs", "negatives", "yesno", "script")


# ------------------------------------------------------------ the service


class Tekyerema:
    """The live language service, through the app's own client."""

    def __init__(self, timeout: float = 120.0):
        from app.language import tekyerema
        self.tk = tekyerema
        self.timeout = timeout

    def configured(self) -> bool:
        return self.tk.configured()

    def translate(self, text: str, language: str):
        result = self.tk.translate(text, language, timeout=self.timeout)
        return result.ok, result.text, result.error

    def to_english(self, text: str, language: str):
        result = self.tk.to_english(text, language, timeout=self.timeout)
        return result.ok, result.text, result.error

    def speak(self, text: str, language: str):
        result = self.tk.synthesise(text, language, timeout=self.timeout)
        return result.ok, result.audio, result.error

    def hear(self, audio: bytes, language: str):
        result = self.tk.asr(audio, language, timeout=self.timeout)
        return result.ok, result.text, result.error


# ------------------------------------------------------------ the calls file


class Calls:
    """Every answer the service gave, one JSON object a line.

    The results file a run resumes from. A call that succeeded is never made
    twice: it is read back from here. A call that failed is written down too,
    as evidence, and is tried again on the next run.
    """

    def __init__(self, path: Optional[Path]):
        self.path = Path(path) if path else None
        self.kept: Dict[str, dict] = {}
        self.reused = 0
        if self.path is not None and self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue          # a line cut short by a stopped run
                if row.get("ok") and row.get("key"):
                    self.kept[row["key"]] = row

    def get(self, key: str) -> Optional[dict]:
        row = self.kept.get(key)
        if row is not None:
            self.reused += 1
        return row

    def put(self, key: str, row: dict) -> None:
        row = dict(row, key=key)
        if row.get("ok"):
            self.kept[key] = row
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


# ------------------------------------------------------------ the runner


class Runner:
    """Makes the calls: one at a time, paused, counted, and stopped when the
    service has plainly had enough."""

    def __init__(self, service, calls: Calls, *, pause: float = 0.5,
                 max_calls: Optional[int] = 3000, give_up_after: int = 5,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 log: Callable[[str], None] = lambda line: None):
        self.service = service
        self.calls = calls
        self.pause = pause
        self.max_calls = max_calls
        self.give_up_after = give_up_after
        self.sleep = sleep
        self.clock = clock
        self.log = log
        self.made = 0
        self.failed = 0
        self.failures_in_a_row = 0
        self.stopped: Optional[str] = None

    # One service call, timed. Returns (ok, value, error, ms), or None when
    # the run has stopped and no more calls are being made.
    def _ask(self, fn, *args):
        if self.stopped:
            return None
        if self.max_calls is not None and self.made >= self.max_calls:
            self.stopped = ("Stopped at the ceiling of {} calls to the "
                            "service.".format(self.max_calls))
            return None
        started = self.clock()
        try:
            ok, value, error = fn(*args)
        except Exception as exc:                 # the client itself failed
            ok, value, error = False, None, "{}: {}".format(
                exc.__class__.__name__, exc)
        ms = int((self.clock() - started) * 1000)
        self.made += 1
        if ok:
            self.failures_in_a_row = 0
        else:
            self.failed += 1
            self.failures_in_a_row += 1
            if self.failures_in_a_row >= self.give_up_after:
                self.stopped = ("Stopped: the service failed {} times in a "
                                "row. Last error: {}".format(
                                    self.failures_in_a_row, error))
        if self.pause:
            self.sleep(self.pause)
        return ok, value, error, ms

    def _text(self, op: str, language: str, text: str, fn) -> dict:
        key = "{}|{}|{}".format(op, language, text)
        kept = self.calls.get(key)
        if kept is not None:
            return kept
        asked = self._ask(fn, text, language)
        if asked is None:
            return {"ok": False, "skipped": True, "error": self.stopped}
        ok, value, error, ms = asked
        row = {"ok": bool(ok and (value or "").strip()), "op": op,
               "language": language, "input": text,
               "text": (value or "").strip() if ok else None,
               "error": error if not ok else (
                   None if (value or "").strip() else "empty answer"),
               "ms": ms, "at": _now()}
        self.calls.put(key, row)
        return row

    def translate(self, language: str, english: str) -> dict:
        """English into her language."""
        return self._text("translate", language, english,
                          self.service.translate)

    def back(self, language: str, text: str) -> dict:
        """Her language into English."""
        return self._text("to_english", language, text,
                          self.service.to_english)

    def speak_hear(self, language: str, text: str) -> dict:
        """The machine voice says it, the recogniser writes what it heard.

        Two calls, kept as one row: the clip itself is not kept, only how
        long it ran and what was heard in it. Hearing nothing is an answer
        (ok, with empty text), not a failure.
        """
        key = "speak_hear|{}|{}".format(language, text)
        kept = self.calls.get(key)
        if kept is not None:
            return kept
        spoken = self._ask(self.service.speak, text, language)
        if spoken is None:
            return {"ok": False, "skipped": True, "error": self.stopped}
        ok, audio, error, speak_ms = spoken
        row = {"ok": False, "op": "speak_hear", "language": language,
               "input": text, "speak_ms": speak_ms, "at": _now()}
        clip = wav.describe(audio) if ok and audio else None
        if not ok or clip is None:
            row["error"] = "speak: {}".format(
                error or "the service did not return a recording")
            self.calls.put(key, row)
            return row
        row["audio_seconds"] = round(clip.seconds, 2)
        heard = self._ask(self.service.hear, audio, language)
        if heard is None:
            return {"ok": False, "skipped": True, "error": self.stopped}
        ok, words, error, hear_ms = heard
        row["hear_ms"] = hear_ms
        if not ok:
            row["error"] = "hear: {}".format(error)
        else:
            row["ok"] = True
            row["text"] = (words or "").strip()
        self.calls.put(key, row)
        return row


def _now() -> str:
    return (dt.datetime.now(dt.timezone.utc).replace(microsecond=0, tzinfo=None)
            .isoformat() + "Z")


# ------------------------------------------------------------ one sentence


def round_trip(runner: Runner, language: str, *, english: Optional[str] = None,
               local: Optional[str] = None, text_only: bool = True) -> dict:
    """One sentence through the chain. Every stage's output and time is kept.

    Give `english` to start from an English sentence, or `local` to start
    from text already in her language (the spoken answers and the script
    lines). `failed` names the first stage the service could not do; a
    sentence with a failed stage is reported and left out of the rates.
    """
    row = {"language": language, "english": english, "local": local,
           "heard": None, "back": None, "text_back": None,
           "ms": {}, "audio_seconds": None, "failed": None, "error": None}

    def fail(stage: str, call: dict) -> dict:
        row["failed"] = "not_run" if call.get("skipped") else stage
        row["error"] = call.get("error")
        return row

    if local is None:
        if language == "english":
            row["local"] = local = english
        else:
            call = runner.translate(language, english)
            if not call["ok"]:
                return fail("translate", call)
            row["local"] = local = call["text"]
            row["ms"]["translate"] = call["ms"]

    call = runner.speak_hear(language, local)
    if not call["ok"]:
        return fail("speak_hear", call)
    row["heard"] = call.get("text") or ""
    row["audio_seconds"] = call.get("audio_seconds")
    row["ms"]["speak"] = call.get("speak_ms")
    row["ms"]["hear"] = call.get("hear_ms")

    if language == "english":
        row["back"] = row["heard"]
        row["text_back"] = local
        return row

    if row["heard"]:
        call = runner.back(language, row["heard"])
        if not call["ok"]:
            return fail("to_english", call)
        row["back"] = call["text"]
        row["ms"]["back"] = call["ms"]
    else:
        row["back"] = ""
    if text_only:
        call = runner.back(language, local)
        if not call["ok"]:
            return fail("to_english_text_only", call)
        row["text_back"] = call["text"]
        row["ms"]["text_back"] = call["ms"]
    return row


def _codes(english: Optional[str]) -> List[str]:
    return [sign["code"] for sign in understanding.find_signs(english or "")]


def _read_for_signs(row: dict) -> dict:
    # Through the English: what the recogniser wrote, translated, and read by
    # the rules.
    row["found"] = _codes(row["back"])
    row["found_text_only"] = (_codes(row["text_back"])
                              if row["text_back"] is not None else None)
    # From her own words: what the recogniser wrote, read against the table
    # of words in her language. Which word did it is kept, for whoever wants
    # to check a finding against the table.
    own = her_words.find_signs(row["heard"] or "", row["language"])
    row["found_own"] = [sign["code"] for sign in own]
    row["own_words"] = {sign["code"]: {"matched": sign["matched"],
                                       "word": sign["word"]} for sign in own}
    # The same table on the text the voice was given to say, before any
    # speech: does the table know the translator's own word for the sign?
    row["found_own_text_only"] = [
        sign["code"] for sign in
        her_words.find_signs(row["local"] or "", row["language"])]
    # Either way: what the app itself does with a message.
    row["found_either"] = [
        sign["code"] for sign in understanding.read_message(
            row["heard"], row["language"], row["back"])]
    # A sentence about bleeding is not an answer to a yes/no question, so the
    # decider should say "neither" for every one of these.
    row["taken_as_answer"] = yesno.decide(
        row["heard"] or "", row["language"],
        row["back"] if row["language"] != "english" else None).understood
    return row


# ------------------------------------------------------------ the plan


def load_data(path: Path = DATA_FILE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _first(items: List[dict], limit: Optional[int]) -> List[dict]:
    """The first `limit` items, taking one wording of every sign before a
    second of any, so that a small run still covers every sign."""
    ordered = sorted(items, key=lambda item: (
        item["id"].rsplit("-", 1)[-1] if "code" in item else "", ))
    return ordered if limit is None else ordered[:limit]


def script_lines(data: dict, language: str,
                 path: Path = SCRIPT_FILE) -> List[dict]:
    """The call script's own lines in this language, as test sentences."""
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8")).get(language) or {}
    except (OSError, ValueError):
        return []
    plan = data.get("script") or {}
    out = []
    for key, code in (plan.get("signs") or {}).items():
        text = (rows.get(key) or {}).get("t") or ""
        # The question only: "...? Press 1 for yes, 2 for no" is cut at the
        # question mark.
        question = text.split("?")[0].strip()
        if question:
            out.append({"id": "script-" + key, "code": code, "split": "script",
                        "local": question + "?",
                        "english": ((rows.get(key) or {}).get("src") or "")
                        .split("?")[0] + "?"})
    for key in plan.get("negatives") or []:
        text = ((rows.get(key) or {}).get("t") or "").strip()
        if text:
            out.append({"id": "script-" + key, "code": None, "split": "script",
                        "local": text,
                        "english": (rows.get(key) or {}).get("src")})
    return out


def run(runner: Runner, data: dict, languages: List[str],
        arms: Tuple[str, ...] = ARMS, limit: Optional[int] = None,
        log: Callable[[str], None] = lambda line: None,
        script_file: Path = SCRIPT_FILE) -> List[dict]:
    """Every sentence for every language asked for, one after another.

    A language is finished before the next is started, in the order given,
    so a run that is cut short has whole languages in it and not a little of
    each.
    """
    rows: List[dict] = []
    for language in languages:
        if "signs" in arms:
            for item in _first(data["signs"], limit):
                row = round_trip(runner, language, english=item["english"])
                row.update(arm="signs", id=item["id"], expected=item["code"],
                           split=item["split"])
                rows.append(_read_for_signs(row))
                log(_line(row))
        if "negatives" in arms:
            for item in _first(data["negatives"], limit):
                row = round_trip(runner, language, english=item["english"])
                row.update(arm="negatives", id=item["id"], expected=None,
                           split=item["split"])
                rows.append(_read_for_signs(row))
                log(_line(row))
        if "yesno" in arms:
            said = (data.get("yesno") or {}).get(language) or {}
            plan = [(answer, phrase) for answer in ("yes", "no")
                    for phrase in said.get(answer, [])]
            if limit is not None:
                # Both answers in a small run, not the first few yeses.
                yes = [p for p in plan if p[0] == "yes"]
                no = [p for p in plan if p[0] == "no"]
                plan = [p for pair in zip(yes, no) for p in pair][:limit]
            for number, (answer, phrase) in enumerate(plan, 1):
                row = round_trip(runner, language, local=phrase,
                                 text_only=False)
                row.update(arm="yesno", expected=answer, split="in_sample",
                           id="{}-{}-{}".format(language, answer, number))
                decision = yesno.decide(
                    row["heard"] or "", language,
                    row["back"] if language != "english" else None)
                row["understood"] = decision.understood
                row["evidence"] = decision.evidence()
                rows.append(row)
                log(_line(row))
        if "script" in arms:
            for item in _first(script_lines(data, language, script_file),
                               limit):
                row = round_trip(runner, language, local=item["local"])
                row.update(arm="script", id=item["id"],
                           expected=item["code"], split="script",
                           english=item["english"])
                rows.append(_read_for_signs(row))
                log(_line(row))
    return rows


def _line(row: dict) -> str:
    if row["failed"]:
        return "  {:9} {:12} {:28} FAILED at {}: {}".format(
            row["language"], row["arm"], row["id"], row["failed"],
            (row["error"] or "")[:80])
    if row["arm"] == "yesno":
        verdict = ("right" if row["understood"] == row["expected"] else
                   "WRONG" if row["understood"] else "undecided")
        return "  {:9} {:12} {:28} {:9} said {!r} heard {!r}".format(
            row["language"], row["arm"], row["id"], verdict, row["local"],
            row["heard"])
    if row["expected"]:
        verdict = "found" if row["expected"] in row["found"] else "missed"
    else:
        verdict = "FALSE ALARM" if row["found"] else "quiet"
    return "  {:9} {:12} {:28} {:11} back {!r}".format(
        row["language"], row["arm"], row["id"], verdict,
        (row["back"] or "")[:70])


# ------------------------------------------------------------ the sums


def wilson(hits: int, n: int, z: float = 1.96) -> Optional[List[float]]:
    """The 95% interval for a proportion from a small sample (Wilson's
    score interval, which behaves at 0 and at 1 where the textbook one does
    not). None when nothing was measured."""
    if not n:
        return None
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = (z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)) / (1 + z * z / n)
    return [round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)]


def _rate(hits: int, n: int) -> Optional[float]:
    return round(hits / n, 3) if n else None


def _plain(text: Optional[str]) -> str:
    """Text as the recogniser writes it: lower case, no punctuation."""
    text = unicodedata.normalize("NFC", text or "").casefold()
    text = re.sub(r"[^\w\s']", " ", text, flags=re.UNICODE)
    return " ".join(text.replace("\u2019", "'").split())


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def cer(said: Optional[str], heard: Optional[str]) -> Optional[float]:
    """Character error rate of the recogniser against what the voice was
    given to say. Over 1 when it wrote far more than was said."""
    reference = _plain(said)
    if not reference:
        return None
    return round(edit_distance(reference, _plain(heard)) / len(reference), 3)


def _median(values: List[float]) -> Optional[float]:
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 3) if values else None


def _hits(rows: List[dict], field: str) -> int:
    return sum(1 for r in rows if r["expected"] in (r.get(field) or []))


def _sign_sums(rows: List[dict]) -> dict:
    ran = [r for r in rows if not r["failed"]]
    found = sum(1 for r in ran if r["expected"] in r["found"])
    own, either = _hits(ran, "found_own"), _hits(ran, "found_either")
    by_sign_own: Dict[str, List[int]] = {}
    for r in ran:
        tally = by_sign_own.setdefault(r["expected"], [0, 0])
        tally[1] += 1
        tally[0] += int(r["expected"] in (r.get("found_own") or []))
    with_text = [r for r in ran if r.get("found_text_only") is not None]
    found_text = sum(1 for r in with_text
                     if r["expected"] in r["found_text_only"])
    by_sign: Dict[str, List[int]] = {}
    for r in ran:
        tally = by_sign.setdefault(r["expected"], [0, 0])
        tally[1] += 1
        tally[0] += int(r["expected"] in r["found"])
    return {
        "planned": len(rows), "ran": len(ran), "failed": len(rows) - len(ran),
        "found": found, "rate": _rate(found, len(ran)),
        "ci95": wilson(found, len(ran)),
        "text_only_found": found_text,
        "text_only_rate": _rate(found_text, len(with_text)),
        "text_only_ci95": wilson(found_text, len(with_text)),
        "by_sign": {code: {"found": hit, "ran": n}
                    for code, (hit, n) in sorted(by_sign.items())},
        # From her own words, in her language: the table of words.
        "own_found": own, "own_rate": _rate(own, len(ran)),
        "own_ci95": wilson(own, len(ran)),
        "own_text_only_found": _hits(ran, "found_own_text_only"),
        "by_sign_own": {code: {"found": hit, "ran": n}
                        for code, (hit, n) in sorted(by_sign_own.items())},
        # Either way, which is what the app does.
        "either_found": either, "either_rate": _rate(either, len(ran)),
        "either_ci95": wilson(either, len(ran)),
    }


def _negative_sums(rows: List[dict]) -> dict:
    ran = [r for r in rows if not r["failed"]]
    alarms = sum(1 for r in ran if r["found"])
    red = sum(1 for r in ran if any(c in RED_SIGNS for c in r["found"]))
    with_text = [r for r in ran if r.get("found_text_only") is not None]
    alarms_text = sum(1 for r in with_text if r["found_text_only"])
    own = sum(1 for r in ran if r.get("found_own"))
    either = sum(1 for r in ran if r.get("found_either"))
    return {
        "planned": len(rows), "ran": len(ran), "failed": len(rows) - len(ran),
        "false_alarms": alarms, "rate": _rate(alarms, len(ran)),
        "ci95": wilson(alarms, len(ran)),
        # The ones that would have raised an emergency for a worker to judge.
        "red_false_alarms": red, "red_rate": _rate(red, len(ran)),
        "text_only_false_alarms": alarms_text,
        "text_only_rate": _rate(alarms_text, len(with_text)),
        # From her own words, and either way.
        "own_false_alarms": own, "own_rate": _rate(own, len(ran)),
        "own_ci95": wilson(own, len(ran)),
        "own_red_false_alarms": sum(
            1 for r in ran
            if any(c in RED_SIGNS for c in r.get("found_own") or [])),
        "either_false_alarms": either, "either_rate": _rate(either, len(ran)),
        "either_ci95": wilson(either, len(ran)),
        "either_red_false_alarms": sum(
            1 for r in ran
            if any(c in RED_SIGNS for c in r.get("found_either") or [])),
    }


def _answer_sums(rows: List[dict]) -> dict:
    ran = [r for r in rows if not r["failed"]]
    right = sum(1 for r in ran if r["understood"] == r["expected"])
    wrong = sum(1 for r in ran if r["understood"]
                and r["understood"] != r["expected"])
    out = {
        "planned": len(rows), "ran": len(ran), "failed": len(rows) - len(ran),
        "right": right, "wrong": wrong, "undecided": len(ran) - right - wrong,
        "accuracy": _rate(right, len(ran)), "ci95": wilson(right, len(ran)),
        # The dangerous kind of error: a yes taken as a no, or the reverse.
        "wrong_rate": _rate(wrong, len(ran)),
    }
    for answer in ("yes", "no"):
        said = [r for r in ran if r["expected"] == answer]
        out[answer] = {"ran": len(said),
                       "right": sum(1 for r in said
                                    if r["understood"] == answer)}
    return out


def summarise(rows: List[dict], languages: Optional[List[str]] = None) -> dict:
    """Per language, and never pooled: the languages are different models
    with different training data, and an average of them describes none."""
    languages = languages or list(dict.fromkeys(r["language"] for r in rows))
    out = {}
    for language in languages:
        mine = [r for r in rows if r["language"] == language]
        signs = [r for r in mine if r["arm"] == "signs"]
        negatives = [r for r in mine if r["arm"] == "negatives"]
        answers = [r for r in mine if r["arm"] == "yesno"]
        script = [r for r in mine if r["arm"] == "script"]
        sentences = [r for r in signs + negatives + script if not r["failed"]]
        spoken = [r for r in mine if not r["failed"]
                  and r["failed"] != "not_run" and r["heard"] is not None]
        errors = [cer(r["local"], r["heard"]) for r in spoken]
        summary = {
            "round_trips": sum(1 for r in mine if not r["failed"]),
            "failed": sum(1 for r in mine if r["failed"]
                          and r["failed"] != "not_run"),
            "not_run": sum(1 for r in mine if r["failed"] == "not_run"),
            "signs": _sign_sums(signs),
            "signs_held_out": _sign_sums(
                [r for r in signs if r["split"] == "held_out"]),
            "signs_dev": _sign_sums([r for r in signs if r["split"] == "dev"]),
            "negatives": _negative_sums(negatives),
            "negatives_held_out": _negative_sums(
                [r for r in negatives if r["split"] == "held_out"]),
            # What the table of words has for this language. A sign it has
            # no word for can never be found in her own words.
            "own_words": {
                "table": her_words.table(language) is not None,
                "reviewed": her_words.reviewed(language),
                "covered": her_words.covered(language),
                "denials_read": her_words.words(language)["denials_read"],
            },
            "yesno": _answer_sums(answers),
            # Sentences that are not answers, taken as a yes or a no anyway.
            "not_answers": {
                "ran": len(sentences),
                "taken_as_answer": sum(1 for r in sentences
                                       if r.get("taken_as_answer")),
            },
            "recogniser": {
                "clips": len(errors),
                "cer_median": _median(errors),
                "cer_mean": (round(statistics.mean(errors), 3)
                             if errors else None),
                "word_for_word": sum(1 for r in spoken
                                     if _plain(r["local"]) == _plain(r["heard"])),
                "heard_nothing": sum(1 for r in spoken if not r["heard"]),
            },
            "latency_ms": {
                stage: _median([r["ms"].get(stage) for r in mine
                                if not r["failed"]])
                for stage in ("translate", "speak", "hear", "back")},
        }
        summary["not_answers"]["rate"] = _rate(
            summary["not_answers"]["taken_as_answer"],
            summary["not_answers"]["ran"])
        # What one spoken message costs on the stage: hearing it, and
        # putting it into English.
        hear, back = summary["latency_ms"]["hear"], summary["latency_ms"]["back"]
        summary["latency_ms"]["message"] = (
            None if hear is None else int(hear + (back or 0)))
        if script:
            summary["script"] = {
                "signs": _sign_sums([r for r in script if r["expected"]]),
                "negatives": _negative_sums(
                    [r for r in script if not r["expected"]]),
            }
        out[language] = summary
    return out


# ------------------------------------------------------------ the report


def _pct(rate: Optional[float]) -> str:
    return "n/a" if rate is None else "{:.0f}%".format(rate * 100)


def _of(hits: int, n: int) -> str:
    return "n/a" if not n else "{}/{} ({:.0f}%)".format(hits, n, 100 * hits / n)


def _ci(interval) -> str:
    return "" if not interval else " [{:.0f}-{:.0f}%]".format(
        interval[0] * 100, interval[1] * 100)


NO_TABLE = "no table"


def _own(sums: dict, table: bool) -> str:
    """A her-own-words cell: the count and its interval, or that this
    language has no table of words to read them against."""
    if not table:
        return NO_TABLE
    return "{}{}".format(_of(sums["own_found"], sums["ran"]),
                         _ci(sums["own_ci95"]))


def _ms(value) -> str:
    return "n/a" if value is None else "{:.1f} s".format(value / 1000.0)


def markdown(report: dict) -> str:
    """The write-up: the table, then how it was made and what it cannot say."""
    languages = report["languages"]
    lines = [
        "# Voice understanding: what survives the pipeline",
        "",
        "Generated by `backend/scripts/eval_voice.py` on {} against the live "
        "language service. Rules version `{}`; table of words `{}`. Every "
        "sentence and what became of it is in `voice-understanding.json`; "
        "every answer the service gave is in "
        "`voice-understanding.calls.jsonl`.".format(
            report["generated_at"][:10], report["rules_version"],
            report.get("words_version") or "none"),
        "",
        "**{} round trips ran** across {} language{} ({} calls to the "
        "service, {} of them failed).{}".format(
            report["totals"]["round_trips"], len(languages),
            "" if len(languages) == 1 else "s",
            report["totals"]["calls_on_file"],
            report["totals"]["calls_failed_on_file"],
            " **The run did not finish:** {}".format(report["stopped"])
            if report.get("stopped") else ""),
        "",
        "## Results, per language",
        "",
        "Numbers are counts out of sentences that ran, with the 95% interval "
        "for the rate in brackets (Wilson). The samples are small, and the "
        "intervals say how small. Languages are reported separately and never "
        "pooled: each is a different set of models.",
        "",
        "A spoken message is read two ways. **Through the English**: the "
        "recogniser's words are translated and the English is read by the "
        "rules. **From her own words**: the recogniser's words are read "
        "directly, against a table of words in her language. The app names "
        "a sign found **either way**, so that column is what the app does "
        "now; the first is what it did before her own words were read.",
        "",
        "| Language | Through the English (held-out wordings) | Same, all "
        "wordings | From her own words (held-out wordings) | Same, all "
        "wordings | Either way (held-out wordings) | Same, all wordings | "
        "Through the English, text only (no speech) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for language, s in languages.items():
        held, every = s["signs_held_out"], s["signs"]
        table = s["own_words"]["table"]
        lines.append("| {} | {}{} | {}{} | {} | {} | {}{} | {}{} | {} |".format(
            language.title(),
            _of(held["found"], held["ran"]), _ci(held["ci95"]),
            _of(every["found"], every["ran"]), _ci(every["ci95"]),
            _own(held, table), _own(every, table),
            _of(held["either_found"], held["ran"]), _ci(held["either_ci95"]),
            _of(every["either_found"], every["ran"]), _ci(every["either_ci95"]),
            _of(every["text_only_found"], every["ran"])
            if every["text_only_rate"] is not None else "n/a"))
    lines += [
        "",
        "False alarms: a sign named in a sentence that has none. The "
        "no-sign sentences include two plain denials among the first five "
        "(\"I am not bleeding\", \"I do not have a headache\") and one "
        "among the held-out eleven.",
        "",
        "| Language | Through the English | From her own words | Either way "
        "| Either way, held-out sentences only | Either way, and would have "
        "raised an emergency for a worker to judge |",
        "|---|---|---|---|---|---|",
    ]
    for language, s in languages.items():
        neg, held = s["negatives"], s["negatives_held_out"]
        table = s["own_words"]["table"]
        lines.append("| {} | {}{} | {} | {}{} | {} | {} |".format(
            language.title(),
            _of(neg["false_alarms"], neg["ran"]), _ci(neg["ci95"]),
            "{}{}".format(_of(neg["own_false_alarms"], neg["ran"]),
                          _ci(neg["own_ci95"])) if table else NO_TABLE,
            _of(neg["either_false_alarms"], neg["ran"]),
            _ci(neg["either_ci95"]),
            _of(held["either_false_alarms"], held["ran"]),
            _of(neg["either_red_false_alarms"], neg["ran"])))
    lines += [
        "",
        "What the table of words covers. A sign the table has no word for "
        "can never be found in her own words, however clearly she says it; "
        "only the English reading can name it. No language's words have "
        "been checked by a speaker yet.",
        "",
    ]
    for language, s in languages.items():
        own = s["own_words"]
        if not own["table"]:
            lines.append("- {}: no table. {}".format(
                language.title(),
                "Her words are the English, and the rules read them."
                if language == "english" else
                "Only the English reading is made."))
            continue
        held, every = s["signs_held_out"], s["signs"]
        lines.append("- {}: {} of {} signs ({}). {} With the recogniser "
                     "taken out -- her-language text exactly as the service "
                     "wrote it -- the table finds {} of the held-out wordings "
                     "and {} of all.".format(
            language.title(), len(own["covered"]), len(understanding.RULES),
            ", ".join(code.replace("_", " ") for code in own["covered"])
            or "none",
            "A denial in her own words is read."
            if own["denials_read"] else
            "A denial in her own words is not read: \"not\" is not "
            "looked for, so a sign she denies is named.",
            _of(held["own_text_only_found"], held["ran"]),
            _of(every["own_text_only_found"], every["ran"])))
    lines += [
        "",
        "Spoken yes and no, and the recogniser on its own:",
        "",
        "| Language | Spoken yes/no right | Spoken yes/no **wrong** | "
        "Recogniser character error (median) |",
        "|---|---|---|---|",
    ]
    for language, s in languages.items():
        ans = s["yesno"]
        lines.append("| {} | {}{} | {} | {} |".format(
            language.title(),
            _of(ans["right"], ans["ran"]), _ci(ans["ci95"]),
            _of(ans["wrong"], ans["ran"]),
            "n/a" if s["recogniser"]["cer_median"] is None
            else "{:.2f}".format(s["recogniser"]["cer_median"])))
    lines += [
        "",
        "Median time per stage (one call each, service warm):",
        "",
        "| Language | English into her language | Speaking it | Recognising "
        "it | Back into English | One spoken message on the stage "
        "(recognise + translate) |",
        "|---|---|---|---|---|---|",
    ]
    for language, s in languages.items():
        t = s["latency_ms"]
        lines.append("| {} | {} | {} | {} | {} | {} |".format(
            language.title(), _ms(t["translate"]), _ms(t["speak"]),
            _ms(t["hear"]), _ms(t["back"]), _ms(t["message"])))

    scripted = {k: v for k, v in languages.items() if v.get("script")}
    if scripted:
        lines += [
            "",
            "### A second source of text: the call script",
            "",
            "For Dagbani and Kusaal the danger-sign *questions* of the call "
            "script were also run, starting from their committed translations "
            "(made by a different system from the one measured here, and not "
            "yet reviewed by a speaker) instead of from this service's own "
            "translation of English. It is five questions and a few plain "
            "lines per language: a check, not a measurement.",
            "",
            "| Language | Sign named in the question found, through the "
            "English | Same, text only | Found from the words themselves "
            "(in-sample) | False alarms on script lines with no sign, either "
            "way |",
            "|---|---|---|---|---|",
        ]
        for language, s in scripted.items():
            signs, neg = s["script"]["signs"], s["script"]["negatives"]
            lines.append("| {} | {} | {} | {} | {} |".format(
                language.title(), _of(signs["found"], signs["ran"]),
                _of(signs["text_only_found"], signs["ran"]),
                _of(signs["own_found"], signs["ran"]),
                _of(neg["either_false_alarms"], neg["ran"])))
        lines += [
            "",
            "The third column is in-sample and says so: these questions are "
            "one of the places the table's Dagbani and Kusaal words came "
            "from, so it shows only whether the recogniser wrote those words "
            "down when the service's voice said them.",
        ]

    lines += [
        "",
        "Sentences that are not answers at all (everything above that is not "
        "a yes or a no) were also put to the yes/no decider, which should say "
        "\"neither\" to every one:",
        "",
    ]
    for language, s in languages.items():
        lines.append("- {}: {} taken as an answer.".format(
            language.title(),
            _of(s["not_answers"]["taken_as_answer"], s["not_answers"]["ran"])))

    lines += ["", "## How to read this", ""] + METHOD
    if report.get("failures"):
        lines += ["", "## What failed", ""]
        for failure in report["failures"]:
            lines.append("- {}".format(failure))
    lines += ["", "## Reproducing it", ""] + REPRODUCE
    return "\n".join(lines) + "\n"


METHOD = [
    "**It is a synthetic round trip, not field data.** Each English sentence "
    "was translated into the language by the service, spoken by the service's "
    "machine voice, recognised by the service's recogniser, and read for "
    "danger signs twice -- the recogniser's words against the table of words "
    "in her language (`backend/app/her_words.py`), and the service's "
    "translation of them by the rules in `backend/app/understanding.py` -- "
    "the same code path the demo stage runs. No woman's voice is in it. No "
    "recording from a phone line is in it.",
    "",
    "**What it measures** is whether meaning survives this chain of models. "
    "It does not measure how well the platform understands a woman in "
    "Northern Region, and it must not be quoted as if it did.",
    "",
    "**Which way it errs.** Two ways, in opposite directions. A clean machine "
    "voice is easier to recognise than a real voice on a real line, so the "
    "recogniser's share of these numbers is optimistic: treat it as an upper "
    "bound on that stage. But the first step -- English into her language -- "
    "is not part of the real pipeline at all: a woman speaks her language and "
    "nobody translates into it. Where that translator is weak the sentence is "
    "lost before anyone has spoken, and the result understates what a real "
    "speaker would get. The **text only** column separates the two: it is the "
    "same sentence translated into the language and straight back, with no "
    "speech. When text-only is already low, the loss is in translation; when "
    "text-only is high and spoken is low, the loss is in the voice and the "
    "recogniser.",
    "",
    "**Held-out wordings.** Each danger sign has three wordings. The first "
    "was looked at while the rules were written and while the table of words "
    "was made. The other two were written before any was run; the rules "
    "were not changed after seeing what came back, and the table of words "
    "was built without looking at what the service made of them -- not "
    "their translation, not what the recogniser wrote, not the English that "
    "came back. The held-out columns are those, and they are the ones to "
    "quote. The rules themselves are tested separately on English "
    "(`backend/tests/test_understanding.py`): every source sentence here is "
    "found by the rules before translation, so nothing in the table is a "
    "failure of the rules to read plain English.",
    "",
    "**Her own words: where the table came from, and what was looked at.** "
    "The table (`backend/app/language/danger_words.json`) holds nothing "
    "written down from memory alone. Its words came from three places: the "
    "committed wordings of the call script's danger-sign questions (Dagbani "
    "and Kusaal); what this service answers when asked for a word and asked "
    "to read it back; and how this service's recogniser wrote those words "
    "when this service's voice said them. The service was asked in a "
    "separate probe (`backend/scripts/probe_danger_words.py`, answers in "
    "`danger-words.probe.jsonl`): English words, short sentences written "
    "for the probe, and three of the sample messages the demo stage offers "
    "(`backend/app/language/voice_samples.json`). None of them is an "
    "evaluation sentence, and the probe refuses to send a held-out one. Of "
    "the evaluation's own "
    "sentences, these were looked at: the first wording of each sign, the "
    "first five sentences with no sign, and the call-script questions. The "
    "second and third wording of each sign and the other eleven no-sign "
    "sentences were not.",
    "",
    "**What the her-own-words figures can and cannot say.** The all-wordings "
    "figure includes twelve sentences the table was partly fitted to; the "
    "held-out figure does not. But the held-out figure is not independent "
    "of the service either. The table holds the translator's own word for a "
    "sign and the recogniser's own misspellings of it, and the held-out "
    "sentences were put into her language by the same translator and said "
    "by the same voice. A woman will use words the translator does not, and "
    "the table will not know them until a speaker of her language adds "
    "them. So read her-own-words as the most this table finds, on words it "
    "was built to know. Every language in it is marked `reviewed: false`. "
    "The coverage list gives the same count with the recogniser taken out. "
    "Where that is low too, the table does not know the translator's other "
    "wordings for the sign, let alone a woman's; where it is higher than "
    "the spoken figure, the word was there and the recogniser did not "
    "write it.",
    "",
    "**A denial.** A list of words cannot tell \"I am bleeding\" from \"I am "
    "not bleeding\" unless it also knows how the language says \"not\". "
    "Where the service gave evidence of that, the table reads the denial, "
    "and the coverage list above says so per language. Where it did not, "
    "the table does not pretend: a sign she denies is named, her worker "
    "listens, and that is counted above as a false alarm.",
    "",
    "**The yes/no column is in-sample.** The words spoken are the words in "
    "the platform's yes/no table (`backend/app/language/yesno_words.json`), "
    "which was itself built from this service's answers. It shows whether "
    "the recogniser can hear the table's own words when its own voice says "
    "them. \"Wrong\" is the number that matters for safety -- a yes recorded "
    "as a no -- and the decider is built to say \"not understood\" instead: an "
    "undecided answer costs a keypress.",
    "",
    "**What does not depend on any of this.** On the demo stage a spoken "
    "message is saved before any model is asked anything and always reaches "
    "her health worker, with the recording, whether or not a sign was found "
    "and whether or not it could be transcribed. A red sign raises an "
    "emergency that waits for the worker's confirmation; nothing is sent to "
    "her family or a driver on a machine's reading. These numbers describe "
    "how often the machine's reading helps, not whether she is heard.",
    "",
    "**Dagbani.** The Dagbani recogniser's own model card reports a held-out "
    "word error rate of 0.358 and character error rate of 0.122 on WAXAL "
    "Dagbani (University of Ghana speech data, CC BY 4.0), the data it was "
    "trained on. That figure is from human speech and was not re-measured "
    "here. The character error in the table above is against a machine "
    "voice, which that recogniser has never heard in training, and is not "
    "comparable.",
    "",
    "**Privacy.** Every voice in this evaluation is a machine's. On real "
    "calls nothing a patient says is sent to a hosted service; the stage's "
    "speech routes refuse unless the telephony provider is the simulator. "
    "Before spoken answers are used on real calls the recogniser has to run "
    "on the programme's own machine (`TEKYEREMA_URL` pointed at a "
    "self-hosted copy), and it has to be measured on consented field "
    "recordings first.",
]

# Said in the report's own data as well as in its prose, so that nobody has
# to take the write-up's word for what "held out" means.
WORDINGS_LOOKED_AT = {
    "looked_at": [
        "signs with split 'dev' (the first wording of each sign)",
        "negatives with split 'dev' (the first five sentences with no sign)",
        "the call-script questions (Dagbani and Kusaal)",
        "the probe's own words and sentences (danger-words.probe.jsonl)",
    ],
    "not_looked_at": [
        "signs with split 'held_out' (the second and third wording of each "
        "sign)",
        "negatives with split 'held_out' (the other eleven sentences)",
    ],
}

REPRODUCE = [
    "```",
    "cd backend",
    "TEKYEREMA_URL=<the language service> .venv/Scripts/python.exe "
    "scripts/eval_voice.py --limit 3     # a few sentences, to see it work",
    "TEKYEREMA_URL=<the language service> .venv/Scripts/python.exe "
    "scripts/eval_voice.py               # everything",
    ".venv/Scripts/python.exe scripts/eval_voice.py --report-only"
    "                                    # rebuild this page, no calls",
    "```",
    "",
    "The sentences are in `backend/scripts/eval_voice_data.json`. The run is "
    "sequential and resumable: answers already in "
    "`voice-understanding.calls.jsonl` are not asked for again, so a second "
    "run costs nothing and a stopped run continues. The models behind the "
    "service are not pinned by this script; a rerun after they change will "
    "give different numbers, and the calls file is the record of what they "
    "answered on the day.",
]


def build_report(rows: List[dict], languages: List[str], *, runner: Runner,
                 calls: Calls, data_file: Path = DATA_FILE,
                 limit: Optional[int] = None, service: str = "") -> dict:
    summary = summarise(rows, languages)
    on_file = failed_on_file = 0
    if calls.path is not None and calls.path.is_file():
        for line in calls.path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            # A speak-and-hear row is two calls unless speaking failed.
            weight = 2 if (row.get("op") == "speak_hear"
                           and "hear_ms" in row) else 1
            on_file += weight
            failed_on_file += 0 if row.get("ok") else 1
    failures = []
    for row in rows:
        if row["failed"] and row["failed"] != "not_run":
            failures.append("{} `{}`: {} failed -- {}".format(
                row["language"].title(), row["id"], row["failed"],
                (row["error"] or "no reason given")[:200]))
    not_run = sum(1 for r in rows if r["failed"] == "not_run")
    if not_run:
        failures.append("{} sentence{} not run because the run stopped early."
                        .format(not_run, " was" if not_run == 1 else "s were"))
    return {
        "generated_at": _now(),
        "service": service,
        "rules_version": understanding.RULES_VERSION,
        # Which table of words her own words were read against, and the file
        # itself, so a number here can be traced to the words that made it.
        "words_version": her_words.version(),
        "words_sha256": hashlib.sha256(
            her_words.WORDS_FILE.read_bytes()).hexdigest(),
        "wordings_looked_at": WORDINGS_LOOKED_AT,
        "sentences_file": str(Path(data_file).name),
        "sentences_sha256": hashlib.sha256(
            Path(data_file).read_bytes()).hexdigest(),
        "limit": limit,
        "stopped": runner.stopped,
        "totals": {
            "round_trips": sum(1 for r in rows if not r["failed"]),
            "sentences_planned": len(rows),
            "calls_this_run": runner.made,
            "calls_reused_this_run": calls.reused,
            "calls_on_file": on_file,
            "calls_failed_on_file": failed_on_file,
        },
        "languages": summary,
        "failures": failures,
        "rows": rows,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure how much of a spoken message survives the "
                    "language service, per language.")
    parser.add_argument("--languages", default="",
                        help="comma-separated; default is every language in "
                             "the sentences file, Dagbani first")
    parser.add_argument("--arms", default=",".join(ARMS),
                        help="which parts to run: " + ", ".join(ARMS))
    parser.add_argument("--limit", type=int, default=None,
                        help="at most this many sentences per part per "
                             "language (start small)")
    parser.add_argument("--max-calls", type=int, default=3000,
                        help="ceiling on calls to the service in this run")
    parser.add_argument("--pause", type=float, default=0.5,
                        help="seconds to wait between calls")
    parser.add_argument("--timeout", type=float, default=120.0,
                        help="seconds to wait for one call")
    parser.add_argument("--calls", default=str(CALLS_FILE),
                        help="the results file a run resumes from")
    parser.add_argument("--json", default=str(JSON_FILE))
    parser.add_argument("--md", default=str(MD_FILE))
    parser.add_argument("--report-only", action="store_true",
                        help="make no calls; rebuild the report from the "
                             "results file")
    args = parser.parse_args(argv)

    try:
        # The sentences are not ASCII, and a Windows console often is.
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    except (AttributeError, ValueError, OSError):
        pass

    data = load_data()
    languages = ([name.strip() for name in args.languages.split(",")
                  if name.strip()] or data["languages"])
    arms = tuple(arm.strip() for arm in args.arms.split(",") if arm.strip())
    unknown = [arm for arm in arms if arm not in ARMS]
    if unknown:
        parser.error("unknown part: {}".format(", ".join(unknown)))

    service = Tekyerema(timeout=args.timeout)
    if not args.report_only and not service.configured():
        print("TEKYEREMA_URL is not set, so there is no service to measure.")
        return 2
    calls = Calls(Path(args.calls))
    runner = Runner(service, calls, pause=args.pause,
                    max_calls=0 if args.report_only else args.max_calls,
                    log=print)
    print("Languages: {}. Parts: {}. Limit: {}. {} answers already on file."
          .format(", ".join(languages), ", ".join(arms), args.limit,
                  len(calls.kept)))
    rows = run(runner, data, languages, arms, args.limit, log=print)
    if args.report_only:
        # Nothing was stopped: nothing was asked. Say only what is missing.
        missing = sum(1 for row in rows if row["failed"] == "not_run")
        runner.stopped = (
            "This page was rebuilt from the results file, which has no "
            "answer for {} of the sentences.".format(missing)
            if missing else None)
    host = re.sub(r"^https?://", "", os.getenv("TEKYEREMA_URL", "")).strip("/")
    report = build_report(rows, languages, runner=runner, calls=calls,
                          limit=args.limit, service=host)

    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json).write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n",
        encoding="utf-8", newline="\n")
    Path(args.md).write_text(markdown(report), encoding="utf-8", newline="\n")
    print("\n{} round trips, {} calls made, {} reused.".format(
        report["totals"]["round_trips"], runner.made, calls.reused))
    if runner.stopped and not args.report_only:
        print(runner.stopped)
    print("Wrote {} and {}".format(args.json, args.md))
    return 1 if (runner.stopped and not args.report_only) else 0


if __name__ == "__main__":
    sys.exit(main())
