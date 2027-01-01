"""Asking the language service about the words for danger signs.

The table of words that her own words are read against
(app/language/danger_words.json) holds nothing written down from memory
alone. This is how the service was asked: what it gives for an English word
or short sentence, what it says a word in her language means in English, and
how its own recogniser writes a sentence when its own voice says it. Every
answer is kept, one JSON object a line, in
docs/evaluation/danger-words.probe.jsonl, so that each "from" note in the
table can be checked against what the service really said.

It is not the evaluation. The evaluation's sentences
(eval_voice_data.json) are not asked about here, and the held-out wordings in
particular are never sent: the table has to be built without seeing how they
come out. This script refuses to send one.

Polite in the same way as eval_voice.py, whose runner it uses: one call at a
time, a pause between calls, a ceiling on the number of calls, and it stops
by itself when the service keeps failing. An answer already on file is not
asked for again.

    cd backend
    TEKYEREMA_URL=https://...  .venv/Scripts/python.exe \
        scripts/probe_danger_words.py plan.json

The plan is a JSON list of steps, each one of

    {"op": "translate", "language": "hausa", "text": "blood"}
        English into her language, and the answer straight back into English
    {"op": "back", "language": "hausa", "text": "jini"}
        a word or sentence in her language into English
    {"op": "hear", "language": "hausa", "text": "Ina da zazzabi."}
        the service's voice says it, the service's recogniser writes it
    {"op": "carry", "language": "hausa", "text": "She has a fever."}
        all three: into her language, back, and said and heard
"""
import argparse
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import eval_voice  # noqa: E402

PROBE_FILE = eval_voice.OUT_DIR / "danger-words.probe.jsonl"


def held_out_sentences() -> set:
    """The evaluation's held-out wordings, which are never sent from here."""
    data = eval_voice.load_data()
    return {" ".join(item["english"].lower().split())
            for item in data["signs"] + data["negatives"]
            if item.get("split") == "held_out"}


def calls_on_file(path: Path) -> int:
    """How many calls to the service the file records. A said-and-heard row
    is two."""
    if not path.is_file():
        return 0
    total = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        total += 2 if (row.get("op") == "speak_hear" and "hear_ms" in row) else 1
    return total


def run(runner: eval_voice.Runner, plan: list, log=print) -> None:
    barred = held_out_sentences()
    for step in plan:
        op, language, text = step["op"], step["language"], step["text"]
        if " ".join(text.lower().split()) in barred:
            log("  REFUSED {} {!r}: a held-out wording of the evaluation"
                .format(language, text))
            continue
        if op == "back":
            call = runner.back(language, text)
            log("  {:8} back   {!r} -> {!r}".format(
                language, text, call.get("text") or call.get("error")))
            continue
        if op == "hear":
            call = runner.speak_hear(language, text)
            log("  {:8} heard  {!r} -> {!r}".format(
                language, text,
                call.get("text") if call.get("ok") else call.get("error")))
            continue
        if op not in ("translate", "carry"):
            log("  unknown step: {}".format(op))
            continue
        call = runner.translate(language, text)
        if not call.get("ok"):
            log("  {:8} into   {!r} FAILED {}".format(
                language, text, call.get("error")))
            continue
        local = call["text"]
        back = runner.back(language, local)
        log("  {:8} into   {!r} -> {!r} -> back {!r}".format(
            language, text, local, back.get("text") or back.get("error")))
        if op == "carry":
            heard = runner.speak_hear(language, local)
            log("  {:8} heard  {!r} -> {!r}".format(
                language, local,
                heard.get("text") if heard.get("ok") else heard.get("error")))
        if runner.stopped:
            log(runner.stopped)
            return


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Ask the language service about danger-sign words, and "
                    "keep every answer.")
    parser.add_argument("plan", help="a JSON file: a list of steps")
    parser.add_argument("--max-calls", type=int, default=60,
                        help="ceiling on calls to the service in this run")
    parser.add_argument("--pause", type=float, default=1.5,
                        help="seconds to wait between calls")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--calls", default=str(PROBE_FILE),
                        help="where every answer is kept")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    except (AttributeError, ValueError, OSError):
        pass

    service = eval_voice.Tekyerema(timeout=args.timeout)
    if not service.configured():
        print("TEKYEREMA_URL is not set, so there is no service to ask.")
        return 2
    path = Path(args.calls)
    if path.resolve() == eval_voice.CALLS_FILE.resolve():
        print("That is the evaluation's own results file. The probe keeps "
              "its answers in a file of its own.")
        return 2
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    runner = eval_voice.Runner(service, eval_voice.Calls(path),
                               pause=args.pause, max_calls=args.max_calls)
    print("{} steps. {} calls already on file.".format(
        len(plan), calls_on_file(path)))
    run(runner, plan)
    print("{} calls made, {} answers reused. {} calls on file in all.".format(
        runner.made, runner.calls.reused, calls_on_file(path)))
    return 1 if runner.stopped else 0


if __name__ == "__main__":
    sys.exit(main())
