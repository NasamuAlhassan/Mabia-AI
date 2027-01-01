"""The recogniser on a person's voice: held-out clips of a public corpus.

eval_voice.py speaks with a machine's voice, because anyone can run that any
number of times. What it cannot say is what the deployed recogniser makes of
a person. This script asks that, for a language where real, transcribed
speech that the recogniser was not trained on is public:

    a clip from the test split of WAXAL (University of Ghana speech data,
    released by Google and partners, CC BY 4.0,
    https://huggingface.co/datasets/google/WaxalNLP)
      -> words          the deployed recogniser, through the app's own client
      -> scored         word and character error rate against the corpus's
                        own transcript
      -> English        the service's translator
      -> danger signs,  understanding.read_message and language/yesno.py,
         yes or no      the same code the app runs: her own words against
                        the word table for her language, and the English of
                        them against the rules

The clips are people describing pictures. None of them reports a danger sign
and none is an answer to a question. So every danger sign the rules find in
them is a false alarm and every yes or no read into them is a mistake: a
false-alarm measurement on real speech, which a synthetic round trip cannot
give.

**What it is not.** It is not maternal-health speech, not telephone audio and
not the women this platform is for. It says whether the recogniser that is
deployed behaves on held-out human speech the way its model card says, and
how the steps after it behave on what it writes. Nothing more.

**Polite, as eval_voice.py is.** One call at a time, a pause between calls, a
ceiling on the number of calls, and it stops when the service fails several
times in a row. Everything the service answered is written to a results file
with the corpus's transcript beside it, so a stopped run continues and the
page can be rebuilt without asking anyone for anything.

Needs `ffmpeg` on the path: the corpus viewer serves MP3 and the recogniser
reads WAV. The audio is kept in a temporary folder and never in the
repository. kaggle_real_speech.py does the same run on Kaggle's machine, for
when the audio is too much for the connection at hand.

    cd backend
    TEKYEREMA_URL=https://...  .venv/Scripts/python.exe scripts/eval_real_speech.py --clips 6
    TEKYEREMA_URL=https://...  .venv/Scripts/python.exe scripts/eval_real_speech.py
    .venv/Scripts/python.exe scripts/eval_real_speech.py --report-only
"""
import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import eval_voice as ev                            # noqa: E402
from eval_voice import Calls, Runner, Tekyerema    # noqa: E402

from app import her_words, understanding           # noqa: E402
from app.language import wav, yesno                # noqa: E402

OUT_DIR = ev.OUT_DIR
CALLS_FILE = OUT_DIR / "recogniser-real-speech.calls.jsonl"
JSON_FILE = OUT_DIR / "recogniser-real-speech.json"
MD_FILE = OUT_DIR / "recogniser-real-speech.md"

DATASET = "google/WaxalNLP"
VIEWER = "https://datasets-server.huggingface.co/rows"

# Where held-out human speech is public, and what the recogniser's own card
# says about it. `card` is quoted beside what is measured here, never merged
# with it: it was measured by the model's author on the whole test split.
CORPORA = {
    "dagbani": {
        "config": "dag_asr", "split": "test",
        "model": "tekyerema-asr-dag",
        "card": {"wer": 0.358, "cer": 0.122},
        "held_out": "The recogniser was trained on the training split of "
                    "this corpus only; the test split was held out.",
    },
}
# Ewe is in the same corpus (config ewe_asr; the card of
# tekyerema-asr-ctc-ewe-v3 gives a word error rate of 0.344 on its test
# split). It is not listed because the dataset viewer this script reads from
# cannot serve that split: on 2027-01-01 it answered "The parquet files of
# the split do not match the features of the split." Listing it would offer
# a run that cannot be made.

# A description of a picture can run past a minute. The stage takes a
# message of up to 25 seconds, so longer clips are not what is being asked.
LONGEST_SECONDS = 30.0


# ------------------------------------------------------------ the corpus


def fetch_rows(config: str, split: str, offset: int, length: int,
               timeout: float = 60.0) -> dict:
    """One page of the corpus from the public dataset viewer.

    {"total": rows in the split, "rows": [{id, speaker, transcription,
    audio_url}]}. The audio links are signed and expire, so they are used at
    once and never written down.
    """
    url = VIEWER + "?" + urllib.parse.urlencode({
        "dataset": DATASET, "config": config, "split": split,
        "offset": offset, "length": length})
    request = urllib.request.Request(url, headers={"User-Agent": "speech-eval/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode("utf-8"))
    rows = []
    for item in body.get("rows", []):
        row = item.get("row") or {}
        audio = row.get("audio") or []
        rows.append({"id": row.get("id"),
                     "speaker": row.get("speaker_id"),
                     "transcription": row.get("transcription") or "",
                     "audio_url": audio[0].get("src") if audio else None})
    return {"total": body.get("num_rows_total") or 0, "rows": rows}


def fetch_wav(url: str, keep: Path, timeout: float = 120.0) -> bytes:
    """The clip as 16 kHz mono WAV, which is what the recogniser reads.

    Kept in `keep` (a temporary folder, never the repository) so a second
    run does not download it again.
    """
    if keep.is_file():
        return keep.read_bytes()
    keep.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "speech-eval/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        compressed = response.read()
    source = keep.with_suffix(".src")
    source.write_bytes(compressed)
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i",
             str(source), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
             "-f", "wav", str(keep)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=timeout)
    finally:
        source.unlink(missing_ok=True)
    return keep.read_bytes()


def pages(total: int, clips: int, spread: int) -> List[tuple]:
    """Which rows to take: `clips` of them, in `spread` runs set evenly
    through the split, so that they are not all the first few speakers.
    [(offset, length)], the same for anyone who runs it."""
    spread = max(1, min(spread, clips))
    each = -(-clips // spread)
    step = max(each, total // spread) if total else each
    plan, left = [], clips
    for k in range(spread):
        take = min(each, left)
        if take <= 0 or (total and k * step >= total):
            break
        plan.append((k * step, take))
        left -= take
    return plan


# ------------------------------------------------------------ the scoring


def words(text: Optional[str]) -> List[str]:
    """Text as it is compared: lower case, no punctuation, no apostrophes
    (the corpus marks elisions with one and the recogniser writes none)."""
    return ev._plain(text).replace("'", "").split()


def errors(reference: Optional[str], heard: Optional[str]) -> dict:
    """Word and character edits between the transcript and what was heard."""
    ref, hyp = words(reference), words(heard)
    ref_chars, hyp_chars = " ".join(ref), " ".join(hyp)
    return {"ref_words": len(ref),
            "word_edits": ev.edit_distance(ref, hyp),
            "ref_chars": len(ref_chars),
            "char_edits": ev.edit_distance(ref_chars, hyp_chars)}


def repeats(text: Optional[str], run: int = 4, times: int = 3) -> bool:
    """Whether a translation has gone round in a loop: the same run of four
    words, three times or more. Ordinary English of this length does not do
    that; a translator that has lost its place in a long sentence does."""
    tokens = ev._plain(text).split()
    seen: Dict[tuple, int] = {}
    for at in range(len(tokens) - run + 1):
        key = tuple(tokens[at:at + run])
        seen[key] = seen.get(key, 0) + 1
        if seen[key] >= times:
            return True
    return False


def _ratio(edits: int, length: int) -> Optional[float]:
    return round(edits / length, 3) if length else None


def interval(rows: List[dict], edits: str, length: str,
             draws: int = 2000, seed: int = 1) -> Optional[List[float]]:
    """The 95% interval for an error rate over the whole sample, by drawing
    the clips again with replacement (a bootstrap; the seed is fixed so the
    page is the same every time it is rebuilt)."""
    rows = [row for row in rows if row.get(length)]
    if len(rows) < 2:
        return None
    rng = random.Random(seed)
    rates = []
    for _ in range(draws):
        sample = [rows[rng.randrange(len(rows))] for _ in rows]
        rates.append(sum(r[edits] for r in sample) / sum(r[length] for r in sample))
    rates.sort()
    return [round(rates[int(0.025 * draws)], 3),
            round(rates[int(0.975 * draws) - 1], 3)]


# ------------------------------------------------------------ the run


def _hear(runner: Runner, language: str, row: dict,
          audio: Callable[[], bytes]) -> dict:
    """One clip through the recogniser; from the results file if it is there,
    in which case the audio is not even fetched."""
    key = "hear_clip|{}|{}".format(language, row["id"])
    kept = runner.calls.get(key)
    if kept is not None:
        return kept
    out = {"ok": False, "op": "hear_clip", "language": language,
           "clip": row["id"], "speaker": row.get("speaker"),
           "reference": row.get("transcription") or "", "at": ev._now()}
    try:
        data = audio()
    except Exception as exc:
        # Not the language service's doing, and not counted against it.
        out["error"] = "fetch: {}: {}".format(exc.__class__.__name__, exc)
        return out
    clip = wav.describe(data)
    if clip is None:
        out["error"] = "fetch: the clip did not convert to WAV"
        return out
    out["audio_seconds"] = round(clip.seconds, 2)
    if clip.seconds > LONGEST_SECONDS:
        out.update(ok=True, too_long=True)
        runner.calls.put(key, out)
        return out
    asked = runner._ask(runner.service.hear, data, language)
    if asked is None:
        return {"ok": False, "skipped": True, "error": runner.stopped}
    ok, text, error, ms = asked
    out["hear_ms"] = ms
    if ok:
        out.update(ok=True, text=(text or "").strip())
    else:
        out["error"] = "hear: {}".format(error)
    runner.calls.put(key, out)
    return out


def _kept(calls: Calls, language: str) -> List[dict]:
    """The clips already on file for a language, in the order they ran."""
    return [row for row in calls.kept.values()
            if row.get("op") == "hear_clip" and row.get("language") == language]


def _read(runner: Runner, language: str, heard: dict) -> dict:
    """What the steps after the recogniser make of one clip."""
    row = {"language": language, "clip": heard.get("clip"),
           "speaker": heard.get("speaker"),
           "reference": heard.get("reference"),
           "heard": heard.get("text"),
           "audio_seconds": heard.get("audio_seconds"),
           "hear_ms": heard.get("hear_ms"),
           "too_long": bool(heard.get("too_long")),
           "failed": None if heard.get("ok") else (
               "not_run" if heard.get("skipped") else "hear"),
           "error": heard.get("error"),
           "english": None, "reference_english": None,
           "signs": [], "signs_english": [], "signs_own": [],
           "english_repeats": False, "understood": None}
    if row["failed"] or row["too_long"]:
        return row
    row.update(errors(row["reference"], row["heard"]))
    if row["heard"]:
        back = runner.back(language, row["heard"])
        if back.get("ok"):
            row["english"] = back["text"]
            row["translate_ms"] = back.get("ms")
        elif not back.get("skipped"):
            row["error"] = "to_english: {}".format(back.get("error"))
    row["english_repeats"] = repeats(row["english"])
    # The transcript itself, translated: what the translator would have been
    # given had the recogniser made no mistake. For reading, not for scoring.
    if row["reference"]:
        back = runner.back(language, row["reference"])
        if back.get("ok"):
            row["reference_english"] = back["text"]
    # Read the way the app reads a message: her own words against the table
    # for her language, and the English of them against the rules. A sign
    # found either way is a sign; the two readings are also kept apart, so
    # the page can say which of them raised an alarm.
    row["signs"] = [{"code": s["code"], "severity": s["severity"],
                     "matched": s["matched"], "via": s["via"],
                     "word": s.get("word")}
                    for s in understanding.read_message(
                        row["heard"], language, row["english"])]
    row["signs_english"] = [
        s["code"] for s in understanding.find_signs(row["english"] or "")]
    row["signs_own"] = [
        s["code"] for s in her_words.find_signs(row["heard"] or "", language)]
    row["understood"] = yesno.decide(row["heard"] or "", language,
                                     row["english"]).understood
    return row


def run(runner: Runner, languages: List[str], clips: int, spread: int, *,
        rows_from: Callable[..., dict] = fetch_rows,
        wav_from: Callable[[str, Path], bytes] = fetch_wav,
        cache: Optional[Path] = None, offline: bool = False,
        only: Optional[Dict[str, List[str]]] = None,
        log: Callable[[str], None] = lambda line: None) -> List[dict]:
    """Every clip of the plan, per language. With `offline` nothing is
    fetched and nothing is asked: the rows are those already on file. `only`
    then names the clips to take, per language and in order, so that a
    rebuild gives the page that was there and not every clip ever heard."""
    cache = cache or Path(tempfile.gettempdir()) / "speech-eval-clips"
    out: List[dict] = []
    for language in languages:
        corpus = CORPORA[language]
        heard_rows: List[dict] = []
        if offline:
            heard_rows = _kept(runner.calls, language)
            if only and only.get(language):
                on_file = {row["clip"]: row for row in heard_rows}
                heard_rows = [on_file[clip] for clip in only[language]
                              if clip in on_file]
        else:
            first = rows_from(corpus["config"], corpus["split"], 0, 1)
            for offset, length in pages(first["total"], clips, spread):
                page = rows_from(corpus["config"], corpus["split"],
                                 offset, length)
                for row in page["rows"]:
                    if runner.stopped:
                        break
                    if not row.get("id") or not row.get("audio_url"):
                        continue
                    keep = cache / language / (re.sub(
                        r"[^\w-]", "_", str(row["id"])) + ".wav")
                    heard_rows.append(_hear(
                        runner, language, row,
                        lambda u=row["audio_url"], k=keep: wav_from(u, k)))
        for heard in heard_rows:
            row = _read(runner, language, heard)
            out.append(row)
            log(_line(row))
    return out


def last_page(path: Path) -> Dict[str, List[str]]:
    """The clips of the report already written, per language and in order:
    {} when there is none to go by."""
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    clips: Dict[str, List[str]] = {}
    for row in report.get("rows") or []:
        if row.get("clip") and not row.get("failed"):
            clips.setdefault(row.get("language"), []).append(row["clip"])
    return clips


def _line(row: dict) -> str:
    if row["failed"]:
        return "  {:<9} {:<12} FAILED {}".format(
            row["language"], str(row["clip"]), row["error"])
    if row["too_long"]:
        return "  {:<9} {:<12} left out: {} s long".format(
            row["language"], str(row["clip"]), row["audio_seconds"])
    return "  {:<9} {:<12} {:>5.1f} s  wer {:<5} cer {:<5} {}".format(
        row["language"], str(row["clip"]), row["audio_seconds"] or 0,
        _ratio(row["word_edits"], row["ref_words"]),
        _ratio(row["char_edits"], row["ref_chars"]),
        "ALARM " + ",".join(s["code"] for s in row["signs"])
        if row["signs"] else "")


# ------------------------------------------------------------ the report


def summarise(rows: List[dict], languages: List[str]) -> dict:
    out = {}
    for language in languages:
        mine = [r for r in rows if r["language"] == language]
        scored = [r for r in mine
                  if not r["failed"] and not r["too_long"] and r.get("ref_words")]
        read = [r for r in scored if r["english"] is not None or not r["heard"]]
        alarms = [r for r in read if r["signs"]]
        by_english = [r for r in read if r.get("signs_english")]
        by_own_words = [r for r in read if r.get("signs_own")]
        red = [r for r in alarms
               if any(s["severity"] == "red" for s in r["signs"])]
        answers = [r for r in scored if r["understood"]]
        ref_words = sum(r["ref_words"] for r in scored)
        ref_chars = sum(r["ref_chars"] for r in scored)
        seconds = sum(r["audio_seconds"] or 0 for r in scored)
        out[language] = {
            "clips": len(scored),
            "speakers": len({r["speaker"] for r in scored if r["speaker"]}),
            "audio_seconds": round(seconds, 1),
            "left_out_too_long": sum(1 for r in mine if r["too_long"]),
            "failed": sum(1 for r in mine if r["failed"]),
            "wer": _ratio(sum(r["word_edits"] for r in scored), ref_words),
            "wer_interval": interval(scored, "word_edits", "ref_words"),
            "wer_median_clip": ev._median(
                [r["word_edits"] / r["ref_words"] for r in scored]),
            "cer": _ratio(sum(r["char_edits"] for r in scored), ref_chars),
            "cer_interval": interval(scored, "char_edits", "ref_chars"),
            "cer_median_clip": ev._median(
                [r["char_edits"] / r["ref_chars"] for r in scored
                 if r["ref_chars"]]),
            "heard_nothing": sum(1 for r in scored if not r["heard"]),
            "translated": len(read),
            "false_alarms": len(alarms),
            "false_alarms_red": len(red),
            "false_alarm_interval": ev.wilson(len(alarms), len(read)),
            # The two readings apart: which of them it was that spoke.
            "false_alarms_english": len(by_english),
            "false_alarms_own_words": len(by_own_words),
            "own_words_table": {
                "signs": her_words.covered(language),
                "reviewed": her_words.reviewed(language)},
            "false_alarm_clips": [
                {"clip": r["clip"], "heard": r["heard"],
                 "english": r["english"], "signs": r["signs"]}
                for r in alarms],
            "taken_as_answer": len(answers),
            # The step after the recogniser: how long what it wrote is, and
            # how often the English made from it goes round in a loop.
            "heard_words_median": ev._median(
                [len(words(r["heard"])) for r in scored]),
            "english_repeats": sum(1 for r in read
                                   if r.get("english_repeats")),
            "hear_ms_median": ev._median([r["hear_ms"] for r in scored]),
            "seconds_per_audio_second": ev._median(
                [r["hear_ms"] / 1000.0 / r["audio_seconds"] for r in scored
                 if r["hear_ms"] and r["audio_seconds"]]),
            "card": CORPORA[language]["card"],
            "model": CORPORA[language]["model"],
        }
    return out


def _alarm(sign: dict, clip: dict) -> str:
    """One false alarm, in words: which sign, how serious, and what in the
    clip was taken for it."""
    if sign.get("via") == "her_words":
        return "{} ({}), from her own words: \"{}\" was taken for \"{}\"".format(
            sign["code"], sign["severity"], sign["matched"], sign.get("word"))
    return "{} ({}), from the English: \"{}\" in \"{}\"".format(
        sign["code"], sign["severity"], sign["matched"], clip.get("english"))


def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else "{:.3f}".format(value)


def _span(pair) -> str:
    return "" if not pair else " [{:.3f}-{:.3f}]".format(pair[0], pair[1])


def markdown(report: dict) -> str:
    lines = [
        "# The recogniser on real speech", "",
        "Generated by `backend/scripts/eval_real_speech.py` on {} against "
        "the live language service{}. Every clip, what was heard in it and "
        "what became of that is in `recogniser-real-speech.json`; every "
        "answer the service gave is in `recogniser-real-speech.calls.jsonl`."
        .format(report["generated"][:10],
                ", run on {}".format(report["ran_on"])
                if report.get("ran_on") else ""), "",
        "The speech is from the **test split of WAXAL** (University of Ghana "
        "speech data, released by Google and partners, CC BY 4.0, "
        "<https://huggingface.co/datasets/{}>): people describing pictures, "
        "in their own language, transcribed by the corpus's makers. The "
        "transcripts quoted on this page are theirs."
        .format(DATASET), ""]
    if report.get("note"):
        lines += ["**{}**".format(report["note"]), ""]
    lines += [
        "## Results, per language", "",
        "Error rates are edits divided by the length of the corpus "
        "transcript, over all the clips together, with a 95% interval in "
        "brackets (bootstrap over clips). Lower is better. The model card's "
        "figure is the author's own, on the whole test split, and is set "
        "beside ours and not mixed with it.", "",
        "| Language | Clips (speakers, audio) | Word error rate | Card says "
        "| Character error rate | Card says | False alarms: a danger sign "
        "found in speech that names none | A yes or no read into it | Time "
        "to recognise, per second of audio |",
        "|---|---|---|---|---|---|---|---|---|"]
    for language, s in report["summary"].items():
        card = s["card"] or {}
        lines.append(
            "| {} | {} ({}, {:.0f} s) | {}{} | {} | {}{} | {} | {} | {}/{} "
            "| {} |".format(
                language.title(), s["clips"], s["speakers"],
                s["audio_seconds"], _pct(s["wer"]), _span(s["wer_interval"]),
                _pct(card.get("wer")), _pct(s["cer"]),
                _span(s["cer_interval"]), _pct(card.get("cer")),
                "{}/{}{}".format(
                    s["false_alarms"], s["translated"],
                    "" if not s["translated"] else " ({} red){}".format(
                        s["false_alarms_red"], " [{:.0f}-{:.0f}%]".format(
                            s["false_alarm_interval"][0] * 100,
                            s["false_alarm_interval"][1] * 100))),
                s["taken_as_answer"], s["clips"],
                "n/a" if s["seconds_per_audio_second"] is None
                else "{:.2f} s".format(s["seconds_per_audio_second"])))
    lines.append("")
    for language, s in report["summary"].items():
        extra = []
        if s["left_out_too_long"]:
            extra.append("{} clips longer than {:.0f} seconds were left out"
                         .format(s["left_out_too_long"], LONGEST_SECONDS))
        if s["failed"]:
            extra.append("{} clips failed and are not in the rates"
                         .format(s["failed"]))
        if s["heard_nothing"]:
            extra.append("in {} the recogniser wrote nothing"
                         .format(s["heard_nothing"]))
        extra.append("median error per clip: words {}, characters {}".format(
            _pct(s["wer_median_clip"]), _pct(s["cer_median_clip"])))
        lines.append("- {}: {}. {}".format(
            language.title(), "; ".join(extra),
            CORPORA[language]["held_out"]))
        table = s.get("own_words_table") or {}
        lines.append(
            "  - False alarms by reading: {} from her own words, {} from the "
            "English. {}".format(
                s.get("false_alarms_own_words", 0),
                s.get("false_alarms_english", 0),
                "The word table for {} names {} ({}).".format(
                    language.title(), ", ".join(table["signs"]),
                    "checked by a speaker" if table.get("reviewed")
                    else "not yet checked by a speaker")
                if table.get("signs") else
                "There is no word table for {} yet, so only the English is "
                "read.".format(language.title())))
        if s.get("english_repeats"):
            lines.append(
                "  - In {} of {} clips the English of what was heard says "
                "the same four words three times or more: the translator "
                "goes round in a loop on a long description with no full "
                "stops (the recogniser wrote a median of {:.0f} words a "
                "clip).".format(s["english_repeats"], s["translated"],
                                s.get("heard_words_median") or 0))
        for alarm in s["false_alarm_clips"]:
            lines.append("  - False alarm in `{}`: {}.".format(
                alarm["clip"], "; ".join(_alarm(x, alarm)
                                         for x in alarm["signs"])))
    lines += ["", "## What the recogniser wrote", "",
              "The first clips of each language, as they came. The English "
              "is the service's translation, of the corpus transcript and "
              "of what the recogniser wrote: set side by side they show how "
              "much of a recognition error reaches the health worker.", ""]
    for language in report["summary"]:
        shown = [r for r in report["rows"] if r["language"] == language
                 and not r["failed"] and not r["too_long"]][:4]
        for r in shown:
            lines += [
                "**{} `{}`** ({} s)".format(language.title(), r["clip"],
                                            r["audio_seconds"]), "",
                "- Transcript: {}".format(r["reference"]),
                "- Heard: {}".format(r["heard"] or "(nothing)"),
                "- Transcript in English: {}".format(
                    r["reference_english"] or "(not translated)"),
                "- Heard in English: {}".format(
                    r["english"] or "(not translated)"), ""]
    lines += ["## How to read this", ""]
    for paragraph in METHOD:
        lines += [paragraph, ""]
    lines += ["## Reproducing it", ""] + REPRODUCE
    return "\n".join(lines) + "\n"


METHOD = [
    "**Real speech, but not our users' speech.** These are recordings of "
    "people, not a machine voice, and the recogniser had not heard them in "
    "training. They are also not pregnant women reporting symptoms on a "
    "telephone: the speakers describe pictures, into a recording app. It "
    "tells us the deployed recogniser is the model its card describes and "
    "behaves on held-out speech as the card says. It does not tell us how "
    "well the platform hears a mother in Tolon.",
    "**A sample, and a small one.** The clips are runs of consecutive rows "
    "set evenly through the test split, the same rows for anyone who runs "
    "the script. The interval says how far a sample this size can be from "
    "the whole split. Our text is compared in lower case with punctuation "
    "and apostrophes removed; the card does not say how its own figures "
    "were normalised, so a small difference between the two is not a "
    "finding.",
    "**The false-alarm column is the part that is new.** No clip names a "
    "danger sign, so a sign found in one is a false alarm made by real "
    "speech. Each clip is read the way the app reads a message "
    "(`understanding.read_message`): the words the recogniser wrote, "
    "against the word table for the language (`backend/app/her_words.py`), "
    "and the English of them, against the rules (`backend/app/"
    "understanding.py`). A sign found either way counts. On the stage a "
    "red sign is an emergency waiting for a health worker to confirm, and "
    "an amber one reaches her with the message and raises none. Nothing is "
    "sent to a family or a driver on either.",
    "**Where it goes wrong is after the recogniser.** What the recogniser "
    "writes is close to the transcript. The English made from it often is "
    "not: these descriptions are long, the recogniser writes no full "
    "stops, and in many of them the translator repeats one phrase over "
    "and over. The count is in the notes under the table, and the clips "
    "below show it. So the English of a long message cannot be relied on "
    "to carry a danger sign. That is why the app reads her own words as "
    "well, and why the recording always reaches her health worker.",
    "**What it cannot show** is whether a danger sign that *is* spoken is "
    "found: there is no public Dagbani speech that names one. That is the "
    "job of `voice-understanding.md`, with a machine voice, and of field "
    "recordings made with consent, which do not exist yet.",
    "**Privacy.** Every voice here is from a public corpus whose speakers "
    "agreed to its release. On real calls nothing a patient says is sent "
    "to a hosted service; before spoken answers are used there the "
    "recogniser has to run on the programme's own machine (`TEKYEREMA_URL` "
    "pointed at a self-hosted copy).",
]

REPRODUCE = [
    "```",
    "cd backend",
    "TEKYEREMA_URL=<the language service> .venv/Scripts/python.exe "
    "scripts/eval_real_speech.py --clips 6   # a few clips, to see it work",
    "TEKYEREMA_URL=<the language service> .venv/Scripts/python.exe "
    "scripts/eval_real_speech.py             # the sample on this page",
    ".venv/Scripts/python.exe scripts/eval_real_speech.py --report-only"
    "                                  # rebuild this page, no calls",
    "```",
    "",
    "Needs `ffmpeg` on the path (the corpus viewer serves MP3, the "
    "recogniser reads WAV). The audio is downloaded to a temporary folder "
    "and is never put in the repository. The run is sequential and "
    "resumable: a clip already in `recogniser-real-speech.calls.jsonl` is "
    "neither downloaded nor recognised again.",
    "",
    "`backend/scripts/kaggle_real_speech.py` does the same run on Kaggle's "
    "machine, so that no audio comes to a laptop: only these result files "
    "come back.",
]


def build_report(rows: List[dict], languages: List[str], *, runner: Runner,
                 clips: int, spread: int, service: str,
                 note: Optional[str] = None,
                 ran_on: Optional[str] = None) -> dict:
    return {
        "generated": ev._now(),
        "ran_on": ran_on or None,
        "service": service,
        "dataset": DATASET,
        "rules_version": understanding.RULES_VERSION,
        "plan": {"clips_per_language": clips, "runs_through_the_split": spread,
                 "longest_seconds": LONGEST_SECONDS},
        "calls": {"made": runner.made, "failed": runner.failed},
        "note": note or runner.stopped,
        "summary": summarise(rows, languages),
        "rows": rows,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure the deployed recogniser on held-out clips of a "
                    "public speech corpus.")
    parser.add_argument("--languages", default="dagbani",
                        help="comma-separated, from: " + ", ".join(CORPORA))
    parser.add_argument("--clips", type=int, default=30,
                        help="clips per language (start small)")
    parser.add_argument("--spread", type=int, default=3,
                        help="take them in this many runs set evenly through "
                             "the test split")
    parser.add_argument("--max-calls", type=int, default=400)
    parser.add_argument("--pause", type=float, default=1.0,
                        help="seconds to wait between calls")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--audio-cache", default="",
                        help="where downloaded clips are kept (default: a "
                             "temporary folder; never the repository)")
    parser.add_argument("--calls", default=str(CALLS_FILE))
    parser.add_argument("--json", default=str(JSON_FILE))
    parser.add_argument("--md", default=str(MD_FILE))
    parser.add_argument("--ran-on", default="",
                        help="where this run was made, for the page to say "
                             "(kaggle_real_speech.py passes Kaggle)")
    parser.add_argument("--report-only", action="store_true",
                        help="make no calls; rebuild the page from the "
                             "results file")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    except (AttributeError, ValueError, OSError):
        pass

    languages = [name.strip() for name in args.languages.split(",")
                 if name.strip()]
    unknown = [name for name in languages if name not in CORPORA]
    if unknown:
        parser.error("no public held-out speech is listed for: {}".format(
            ", ".join(unknown)))
    service = Tekyerema(timeout=args.timeout)
    if not args.report_only and not service.configured():
        print("TEKYEREMA_URL is not set, so there is no service to measure.")
        return 2
    calls = Calls(Path(args.calls))
    runner = Runner(service, calls, pause=args.pause,
                    max_calls=0 if args.report_only else args.max_calls)
    rows = run(runner, languages, args.clips, args.spread,
               cache=Path(args.audio_cache) if args.audio_cache else None,
               offline=args.report_only,
               only=last_page(Path(args.json)) if args.report_only else None,
               log=print)
    host = re.sub(r"^https?://", "", os.getenv("TEKYEREMA_URL", "")).strip("/")
    report = build_report(
        rows, languages, runner=runner, clips=args.clips, spread=args.spread,
        service=host, ran_on=args.ran_on,
        note="This page was rebuilt from the results file; no calls were "
             "made." if args.report_only else None)
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json).write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n",
        encoding="utf-8", newline="\n")
    Path(args.md).write_text(markdown(report), encoding="utf-8", newline="\n")
    print("\n{} clips, {} calls made, {} reused.".format(
        len(rows), runner.made, calls.reused))
    if runner.stopped and not args.report_only:
        print(runner.stopped)
    print("Wrote {} and {}".format(args.json, args.md))
    return 1 if (runner.stopped and not args.report_only) else 0


if __name__ == "__main__":
    sys.exit(main())
