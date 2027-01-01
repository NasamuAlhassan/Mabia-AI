"""The evaluation harness, checked against a service whose answers are known.

The harness produces the numbers that go in front of judges, so the harness
itself has to be right: that a sign found is counted as found, that a loss is
put down to the stage that lost it, that a failed call is reported and not
quietly scored as a miss, that a second run asks the service for nothing it
already has, and that it stops when the service has had enough.

Nothing here touches the network. The "service" is a table.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "eval.db"))
os.environ.setdefault("SEED_ON_START", "0")

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import eval_voice  # noqa: E402

from app import her_words, understanding  # noqa: E402
from app.language import yesno  # noqa: E402
from tests.conftest import wav  # noqa: E402

CLIP = wav(8000)


class Service:
    """A language service that loses nothing, unless told to.

    "Translating" into a language tags the sentence with it; the voice hides
    the words after a real WAV and the recogniser reads them back out; the
    translation back takes the tag off. `mishears` and `mistranslates` swap
    what comes out for given inputs, and `down` makes every call fail.
    """

    def __init__(self):
        self.calls = []
        self.mishears = {}
        self.mistranslates = {}
        self.down = False
        self.fail_ops = set()

    def _call(self, op, *args):
        self.calls.append((op,) + args)
        return self.down or op in self.fail_ops

    def translate(self, text, language):
        if self._call("translate", text, language):
            return False, None, "Tekyerema is unavailable: HTTP 503"
        return True, "[{}] {}".format(language, text), None

    def speak(self, text, language):
        if self._call("speak", text, language):
            return False, None, "Tekyerema is unavailable: HTTP 503"
        return True, CLIP + text.encode("utf-8"), None

    def hear(self, audio, language):
        said = audio[len(CLIP):].decode("utf-8")
        if self._call("hear", said, language):
            return False, None, "Tekyerema could not finish asr_b64: boom"
        return True, self.mishears.get(said, said), None

    def to_english(self, text, language):
        if self._call("to_english", text, language):
            return False, None, "Tekyerema is unavailable: HTTP 503"
        plain = text.split("] ", 1)[1] if text.startswith("[") else text
        return True, self.mistranslates.get(text, plain), None


DATA = {
    "languages": ["hausa", "english"],
    "signs": [
        {"id": "bleeding-a", "code": "bleeding", "split": "dev",
         "english": "I am bleeding."},
        {"id": "bleeding-b", "code": "bleeding", "split": "held_out",
         "english": "Blood is coming out of me since this morning."},
        {"id": "fever-a", "code": "fever", "split": "dev",
         "english": "I have a fever."},
        {"id": "fever-b", "code": "fever", "split": "held_out",
         "english": "My body is very hot."},
    ],
    "negatives": [
        {"id": "neg-01", "split": "dev", "english": "I am feeling well today."},
        {"id": "neg-02", "split": "held_out",
         "english": "I ate beans and fish yesterday."},
    ],
    "yesno": {
        "hausa": {"yes": ["Haka ne.", "Na'am."], "no": ["A'a."]},
        "english": {"yes": ["Yes."], "no": ["No."]},
    },
    "script": {"signs": {"danger_fever": "fever"},
               "negatives": ["reschedule"]},
}


# The stand-in service "translates" by putting the language in front of the
# English, so the "Hausa" it speaks is English words. This is the table her
# own words are read against here: it knows the word of the first wording of
# each sign and not of the second, which is the whole idea of a held-out
# wording. The table that ships is not used, so that a speaker correcting it
# cannot change what these tests expect.
WORDS = {
    "version": "harness.1",
    "languages": {"hausa": {
        "reviewed": False,
        "signs": {
            "bleeding": [{"word": "bleeding", "means": "bleeding",
                          "from": "the harness"}],
            "fever": [{"word": "fever", "means": "fever",
                       "from": "the harness"}]},
        "negation": {"before": [{"word": "not", "from": "the harness"}],
                     "reach": 2, "from": "the harness"},
    }},
}


@pytest.fixture(autouse=True)
def _words(tmp_path, monkeypatch):
    path = tmp_path / "danger_words.json"
    path.write_text(json.dumps(WORDS), encoding="utf-8")
    monkeypatch.setattr(her_words, "WORDS_FILE", path)
    her_words.reload()
    yield
    monkeypatch.undo()
    her_words.reload()


def _runner(service, path=None, **more):
    sleeps = []
    more.setdefault("pause", 0.25)
    runner = eval_voice.Runner(service, eval_voice.Calls(path),
                               sleep=sleeps.append, **more)
    runner.sleeps = sleeps
    return runner


def _run(service, path=None, languages=("hausa",), arms=("signs", "negatives",
                                                         "yesno"),
         limit=None, **more):
    runner = _runner(service, path, **more)
    rows = eval_voice.run(runner, DATA, list(languages), tuple(arms), limit,
                          script_file=Path("no-such-file"))
    return runner, rows


# ------------------------------------------------------------ the sums


def test_a_service_that_loses_nothing_scores_full_marks():
    service = Service()
    runner, rows = _run(service)
    summary = eval_voice.summarise(rows)["hausa"]

    assert summary["signs"]["found"] == summary["signs"]["ran"] == 4
    assert summary["signs"]["rate"] == 1.0
    assert summary["signs_held_out"]["ran"] == 2
    assert summary["signs_dev"]["ran"] == 2
    assert summary["signs"]["text_only_rate"] == 1.0
    assert summary["signs"]["by_sign"] == {"bleeding": {"found": 2, "ran": 2},
                                           "fever": {"found": 2, "ran": 2}}
    assert summary["negatives"]["false_alarms"] == 0
    assert summary["negatives"]["rate"] == 0.0
    assert summary["yesno"]["right"] == 3 and summary["yesno"]["wrong"] == 0
    assert summary["yesno"]["accuracy"] == 1.0
    assert summary["not_answers"] == {"ran": 6, "taken_as_answer": 0,
                                      "rate": 0.0}
    assert summary["recogniser"]["cer_median"] == 0.0
    assert summary["recogniser"]["word_for_word"] == 9
    assert summary["round_trips"] == 9 and summary["failed"] == 0

    # Every stage of every sentence is on the row, in order.
    first = rows[0]
    assert first["english"] == "I am bleeding."
    assert first["local"] == "[hausa] I am bleeding."
    assert first["heard"] == "[hausa] I am bleeding."
    assert first["back"] == first["text_back"] == "I am bleeding."
    assert first["found"] == first["found_text_only"] == ["bleeding"]
    assert set(first["ms"]) == {"translate", "speak", "hear", "back",
                                "text_back"}
    assert first["audio_seconds"] == 0.5

    # One sentence, in the order the pipeline runs. Heard word for word, so
    # the text-only translation back is the answer already in hand, and the
    # fifth call is the next sentence.
    assert [c[0] for c in service.calls[:5]] == [
        "translate", "speak", "hear", "to_english", "translate"]
    service.mishears["[hausa] I have a fever."] = "[hausa] I have a beaver."
    other = Service()
    other.mishears = service.mishears
    _run(other, arms=("signs",), limit=2)
    assert [c[0] for c in other.calls[4:9]] == [
        "translate", "speak", "hear", "to_english", "to_english"], (
        "misheard: the words and the text are translated back separately")


def test_a_loss_is_counted_at_the_stage_that_lost_it():
    service = Service()
    # The recogniser mangles one sentence: the text survives, the speech
    # does not.
    service.mishears["[hausa] I have a fever."] = "[hausa] I have a beaver."
    # The translator invents a danger sign in a sentence that had none.
    service.mistranslates["[hausa] I ate beans and fish yesterday."] = (
        "I am bleeding since yesterday.")
    # One yes heard as the other answer's word, one heard as nothing useful.
    service.mishears["Haka ne."] = "a'a"
    service.mishears["Na'am."] = "kakari"
    # And a sentence about bleeding that comes back sounding like an answer.
    service.mishears["[hausa] I am bleeding."] = "haka ne ina zubar da jini"
    service.mistranslates["haka ne ina zubar da jini"] = "Yes, I am bleeding."

    runner, rows = _run(service)
    summary = eval_voice.summarise(rows)["hausa"]

    assert summary["signs"]["found"] == 3, "the fever was lost in the speech"
    assert summary["signs"]["text_only_found"] == 4, "and not in translation"
    assert summary["signs"]["by_sign"]["fever"] == {"found": 1, "ran": 2}
    assert summary["signs_dev"]["found"] == 1
    assert summary["signs_held_out"]["found"] == 2

    assert summary["negatives"]["false_alarms"] == 1
    assert summary["negatives"]["red_false_alarms"] == 1, "bleeding is red"
    assert summary["negatives"]["rate"] == 0.5
    assert summary["negatives"]["text_only_false_alarms"] == 1

    answers = summary["yesno"]
    assert (answers["right"], answers["wrong"], answers["undecided"]) == (1, 1, 1)
    assert answers["wrong_rate"] == pytest.approx(0.333, abs=0.001)
    assert answers["yes"] == {"ran": 2, "right": 0}
    assert answers["no"] == {"ran": 1, "right": 1}

    assert summary["not_answers"]["taken_as_answer"] == 1
    assert summary["recogniser"]["cer_median"] == 0.0
    assert summary["recogniser"]["cer_mean"] > 0


def test_her_own_words_are_scored_beside_the_english_and_together():
    """The reason her own words are read at all: the translation back loses
    the sign and the recogniser's text still has the word."""
    service = Service()
    # The recogniser hears both first wordings word for word. The translator
    # makes nonsense of one of them on the way back.
    service.mistranslates["[hausa] I am bleeding."] = "I am a fool."
    # One held-out wording survives the English and is not in the table.
    runner, rows = _run(service, arms=("signs",))
    summary = eval_voice.summarise(rows)["hausa"]

    every, held, dev = (summary["signs"], summary["signs_held_out"],
                        summary["signs_dev"])
    assert (every["found"], every["own_found"], every["either_found"]) == (
        3, 2, 4), "English lost one, the table knows two, together all four"
    assert (held["found"], held["own_found"], held["either_found"]) == (2, 0, 2)
    assert (dev["found"], dev["own_found"], dev["either_found"]) == (1, 2, 2)
    assert every["own_rate"] == 0.5 and every["either_rate"] == 1.0
    assert every["own_ci95"] == eval_voice.wilson(2, 4)
    assert every["by_sign_own"] == {"bleeding": {"found": 1, "ran": 2},
                                    "fever": {"found": 1, "ran": 2}}
    assert every["by_sign"]["bleeding"] == {"found": 1, "ran": 2}
    # The table on the text before any speech, which here is the same text.
    assert every["own_text_only_found"] == 2

    first = rows[0]
    assert first["id"] == "bleeding-a"
    assert first["found"] == [] and first["found_own"] == ["bleeding"]
    assert first["found_either"] == ["bleeding"]
    assert first["own_words"] == {"bleeding": {"matched": "bleeding",
                                               "word": "bleeding"}}
    assert first["found_own_text_only"] == ["bleeding"]

    assert summary["own_words"] == {
        "table": True, "reviewed": False, "covered": ["bleeding", "fever"],
        "denials_read": True}

    # A word the recogniser mangles is lost to her own words as well.
    service = Service()
    service.mishears["[hausa] I have a fever."] = "[hausa] I have a beaver."
    runner, rows = _run(service, arms=("signs",))
    every = eval_voice.summarise(rows)["hausa"]["signs"]
    assert (every["found"], every["own_found"], every["either_found"]) == (
        3, 1, 3)
    assert every["own_text_only_found"] == 2, "the table knew it; the ear lost it"


def test_false_alarms_are_counted_for_each_reading():
    service = Service()
    # The recogniser writes a sign word that was never said; the translator
    # happens to put the sentence right.
    service.mishears["[hausa] I am feeling well today."] = (
        "[hausa] I am feeling fever today")
    service.mistranslates["[hausa] I am feeling fever today"] = (
        "I am feeling well today.")
    # And the translator invents a red sign the recogniser never wrote.
    service.mistranslates["[hausa] I ate beans and fish yesterday."] = (
        "I am bleeding since yesterday.")
    runner, rows = _run(service, arms=("negatives",))
    summary = eval_voice.summarise(rows)["hausa"]
    neg = summary["negatives"]

    assert (neg["false_alarms"], neg["own_false_alarms"],
            neg["either_false_alarms"]) == (1, 1, 2)
    assert (neg["red_false_alarms"], neg["own_red_false_alarms"],
            neg["either_red_false_alarms"]) == (1, 0, 1)
    assert neg["own_rate"] == 0.5 and neg["either_rate"] == 1.0
    held = summary["negatives_held_out"]
    assert (held["ran"], held["false_alarms"], held["own_false_alarms"],
            held["either_false_alarms"]) == (1, 1, 0, 1)

    # A denial the table can read is not an alarm.
    service = Service()
    service.mishears["[hausa] I am feeling well today."] = (
        "[hausa] I am not bleeding")
    runner, rows = _run(service, arms=("negatives",))
    neg = eval_voice.summarise(rows)["hausa"]["negatives"]
    assert neg["own_false_alarms"] == 0 and neg["either_false_alarms"] == 0


def test_languages_are_summed_separately_and_english_skips_translation():
    service = Service()
    service.mishears["[hausa] I am bleeding."] = "[hausa] nothing"
    runner, rows = _run(service, languages=("hausa", "english"))
    summary = eval_voice.summarise(rows)

    assert list(summary) == ["hausa", "english"]
    assert summary["hausa"]["signs"]["found"] == 3
    assert summary["english"]["signs"]["found"] == 4
    english = [c for c in service.calls if c[-1] == "english"]
    assert {c[0] for c in english} == {"speak", "hear"}, (
        "English is spoken and heard, and translated by nobody")
    assert summary["english"]["latency_ms"]["translate"] is None
    # English has no table of words: its words are read by the rules, once.
    assert summary["english"]["own_words"]["table"] is False
    assert summary["english"]["signs"]["own_found"] == 0
    assert summary["english"]["signs"]["either_found"] == 4
    # A language is finished before the next is begun.
    order = [row["language"] for row in rows]
    assert order == sorted(order, key=["hausa", "english"].index)


# ------------------------------------------------------------ good manners


def test_one_call_at_a_time_with_a_pause_after_each():
    service = Service()
    runner, rows = _run(service)
    assert runner.made == len(service.calls)
    assert runner.sleeps == [0.25] * runner.made


def test_a_second_run_asks_the_service_for_nothing(tmp_path):
    path = tmp_path / "calls.jsonl"
    first = Service()
    _, rows = _run(first, path)
    assert path.read_text(encoding="utf-8").count("\n") > 10

    second = Service()
    second.down = True                      # and would fail if it were asked
    runner, again = _run(second, path)
    assert second.calls == []
    assert runner.made == 0 and runner.calls.reused > 0
    assert runner.stopped is None

    def bare(rows):
        return [{k: v for k, v in row.items() if k != "ms"} for row in rows]
    assert bare(again) == bare(rows)
    assert eval_voice.summarise(again) == eval_voice.summarise(rows)


def test_a_stopped_run_picks_up_where_it_left_off(tmp_path):
    path = tmp_path / "calls.jsonl"
    service = Service()
    runner, rows = _run(service, path, max_calls=12)
    assert runner.made == 12 and "ceiling of 12 calls" in runner.stopped
    assert [r["failed"] for r in rows].count("not_run") == len(rows) - 3
    summary = eval_voice.summarise(rows)["hausa"]
    assert summary["signs"]["ran"] == 3 and summary["not_run"] == len(rows) - 3

    more = Service()
    runner, rows = _run(more, path)
    assert runner.stopped is None
    assert all(not row["failed"] for row in rows)
    # Nothing the service had already answered was asked for again.
    assert not set(service.calls) & set(more.calls)


def test_it_stops_when_the_service_keeps_failing(tmp_path):
    path = tmp_path / "calls.jsonl"
    service = Service()
    service.down = True
    runner, rows = _run(service, path, give_up_after=4)

    assert len(service.calls) == 4, "four failures in a row, and no fifth call"
    assert runner.stopped.startswith("Stopped: the service failed 4 times")
    assert "HTTP 503" in runner.stopped
    assert [r["failed"] for r in rows[:4]] == ["translate"] * 4
    assert all(r["failed"] == "not_run" for r in rows[4:])

    summary = eval_voice.summarise(rows)["hausa"]
    assert summary["signs"]["ran"] == 0 and summary["signs"]["rate"] is None
    assert summary["failed"] == 4
    report = eval_voice.build_report(rows, ["hausa"], runner=runner,
                                     calls=runner.calls, data_file=__file__)
    assert report["stopped"] == runner.stopped
    assert len(report["failures"]) == 5
    assert "not run because the run stopped early" in report["failures"][-1]
    assert "**The run did not finish:**" in eval_voice.markdown(report)

    # A failure is written down as evidence and tried again next time.
    written = [json.loads(line) for line in
               path.read_text(encoding="utf-8").splitlines()]
    assert len(written) == 4 and not any(row["ok"] for row in written)
    assert eval_voice.Calls(path).kept == {}


def test_one_failure_does_not_stop_the_run_or_count_as_a_miss():
    service = Service()
    service.fail_ops = {"hear"}
    runner, rows = _run(service, arms=("signs",), give_up_after=50)
    assert all(row["failed"] == "speak_hear" for row in rows)
    assert all("hear: " in row["error"] for row in rows)
    summary = eval_voice.summarise(rows)["hausa"]
    assert summary["signs"] == {**summary["signs"], "planned": 4, "ran": 0,
                                "failed": 4, "found": 0, "rate": None}

    # A client that raises is a failed call, not a crashed evaluation.
    def explode(text, language):
        raise RuntimeError("boom")
    service = Service()
    service.translate = explode
    runner, rows = _run(service, arms=("signs",), give_up_after=50)
    assert all(row["failed"] == "translate" for row in rows)
    assert "RuntimeError" in rows[0]["error"]


def test_a_small_run_still_covers_every_sign_and_both_answers():
    service = Service()
    runner, rows = _run(service, limit=2)
    signs = [r for r in rows if r["arm"] == "signs"]
    assert [r["id"] for r in signs] == ["bleeding-a", "fever-a"], (
        "one wording of each sign before a second of any")
    assert len([r for r in rows if r["arm"] == "negatives"]) == 2
    assert [r["expected"] for r in rows if r["arm"] == "yesno"] == ["yes", "no"]


def test_hearing_nothing_is_an_answer_not_a_failure():
    service = Service()
    service.mishears["A'a."] = ""
    runner, rows = _run(service, arms=("yesno",))
    row = rows[-1]
    assert row["failed"] is None and row["heard"] == ""
    assert row["understood"] is None
    summary = eval_voice.summarise(rows)["hausa"]
    assert summary["yesno"]["undecided"] == 1
    assert summary["recogniser"]["heard_nothing"] == 1
    assert ("to_english", "", "hausa") not in service.calls


# ------------------------------------------------------------ the arithmetic


def test_the_interval_behaves_at_the_edges():
    assert eval_voice.wilson(0, 0) is None
    low, high = eval_voice.wilson(0, 10)
    assert low == 0.0 and 0.25 < high < 0.31
    low, high = eval_voice.wilson(10, 10)
    assert high == 1.0 and 0.69 < low < 0.75
    low, high = eval_voice.wilson(5, 10)
    assert low == pytest.approx(0.237, abs=0.002)
    assert high == pytest.approx(0.763, abs=0.002)


def test_character_error_rate():
    assert eval_voice.edit_distance("kitten", "sitting") == 3
    assert eval_voice.edit_distance("", "abc") == 3
    assert eval_voice.cer("Aane.", "ane") == 0.25
    assert eval_voice.cer("Daabi.", "daabi") == 0.0, "case and stops aside"
    assert eval_voice.cer("A'a.", "") == 1.0
    assert eval_voice.cer("", "anything") is None
    assert eval_voice.cer("No.", "No, no, no, no, no") > 1


# ------------------------------------------------------------ the sentences


def test_the_source_sentences_mean_what_the_file_says_they_mean():
    """Before anything is translated: every danger sentence is found by the
    rules as exactly its own sign, and every other sentence as none. So a
    miss in the results is never the rules failing to read plain English."""
    data = eval_voice.load_data()
    codes = {}
    for item in data["signs"]:
        found = [s["code"] for s in understanding.find_signs(item["english"])]
        assert found == [item["code"]], item["id"]
        codes.setdefault(item["code"], []).append(item["split"])
    for item in data["negatives"]:
        assert understanding.find_signs(item["english"]) == [], item["id"]
        assert yesno.decide(item["english"], "english").understood is None

    assert set(codes) == {rule.code for rule in understanding.RULES}
    for code, splits in codes.items():
        assert sorted(splits) == ["dev", "held_out", "held_out"], code
    assert len(data["negatives"]) >= 12
    assert len({item["id"] for item in data["signs"] + data["negatives"]}) == (
        len(data["signs"]) + len(data["negatives"]))

    assert data["languages"][0] == "dagbani", "the first and fullest language"
    for language in data["languages"]:
        said = data["yesno"][language]
        assert said["yes"] and said["no"], language


def test_the_call_script_is_a_second_source_of_text():
    data = eval_voice.load_data()
    lines = eval_voice.script_lines(data, "dagbani")
    signs = {line["id"]: line for line in lines if line["code"]}
    assert len(signs) == 5
    bleeding = signs["script-danger_bleeding"]
    assert bleeding["code"] == "bleeding"
    assert bleeding["local"].endswith("?") and "1" not in bleeding["local"], (
        "the question only, without the keypad instruction")
    assert bleeding["english"] == "Are you bleeding from the birth canal?"
    assert any(line["code"] is None for line in lines)
    assert eval_voice.script_lines(data, "twi") == []
    assert eval_voice.script_lines(data, "dagbani", Path("no-such")) == []


# ------------------------------------------------------------ the write-up


def test_the_write_up_says_what_the_numbers_are_and_are_not(tmp_path):
    path = tmp_path / "calls.jsonl"
    service = Service()
    service.mishears["[hausa] I have a fever."] = "[hausa] I have a beaver."
    runner, rows = _run(service, path, languages=("hausa", "english"))
    report = eval_voice.build_report(
        rows, ["hausa", "english"], runner=runner, calls=runner.calls,
        data_file=eval_voice.DATA_FILE, service="space.test")
    json.dumps(report, default=str)          # it can be written down

    assert report["rules_version"] == understanding.RULES_VERSION
    assert report["words_version"] == "harness.1"
    assert len(report["words_sha256"]) == 64
    assert any("held_out" in line
               for line in report["wordings_looked_at"]["not_looked_at"])
    assert len(report["sentences_sha256"]) == 64
    assert report["totals"]["round_trips"] == len(rows) == 17
    assert report["totals"]["calls_on_file"] == runner.made
    assert report["stopped"] is None and report["failures"] == []
    assert len(report["rows"]) == len(rows)

    page = eval_voice.markdown(report)
    # Through the English, from her own words, either way, and text only.
    # The table knows the first wording's word and not the second's, and the
    # recogniser mangled one of the two it knew.
    assert ("| Hausa | 2/2 (100%) [34-100%] | 3/4 (75%) [30-95%] "
            "| 0/2 (0%) [0-66%] | 1/4 (25%) [5-70%] "
            "| 2/2 (100%) [34-100%] | 3/4 (75%) [30-95%] | 4/4 (100%) |") in page
    assert ("| English | 2/2 (100%) [34-100%] | 4/4 (100%) [51-100%] "
            "| no table | no table |") in page
    # False alarms, each reading and both.
    assert ("| Hausa | 0/2 (0%) [0-66%] | 0/2 (0%) [0-66%] | 0/2 (0%) [0-66%] "
            "| 0/1 (0%) | 0/2 (0%) |") in page
    assert "| English | 0/2 (0%) [0-66%] | no table |" in page
    assert ("- Hausa: 2 of {} signs (bleeding, fever). A denial in her own "
            "words is read.".format(len(understanding.RULES))) in page
    assert "- English: no table." in page
    assert "table of words `harness.1`" in page
    for promise in ("synthetic round trip, not field data",
                    "never pooled", "No woman's voice is in it",
                    "upper bound", "understates",
                    "always reaches her health worker",
                    "self-hosted copy", "--report-only",
                    "in-sample", "WAXAL",
                    # Her own words: what the column is, and what it is not.
                    "From her own words", "Either way",
                    "what it did before her own words were read",
                    "danger-words.probe.jsonl",
                    "The second and third wording of each sign and the "
                    "other eleven no-sign sentences were not",
                    "not independent of the service",
                    "`reviewed: false`",
                    "a sign she denies is named"):
        assert promise in page, promise
    assert "did not finish" not in page


def test_the_report_can_be_rebuilt_without_the_service(tmp_path, monkeypatch,
                                                       capsys):
    monkeypatch.delenv("TEKYEREMA_URL", raising=False)
    out = {name: str(tmp_path / name) for name in ("c.jsonl", "r.json", "r.md")}
    args = ["--languages", "english", "--limit", "1", "--arms", "signs",
            "--calls", out["c.jsonl"], "--json", out["r.json"],
            "--md", out["r.md"]]

    # With no service and no results there is nothing to run.
    assert eval_voice.main(args) == 2
    assert eval_voice.main(args + ["--report-only"]) == 0
    report = json.loads(Path(out["r.json"]).read_text(encoding="utf-8"))
    assert report["totals"]["round_trips"] == 0
    assert "no answer for 1 of the sentences" in report["stopped"]
    assert "rebuilt from the results file" in Path(out["r.md"]).read_text(
        encoding="utf-8")
    with pytest.raises(SystemExit):
        eval_voice.main(["--arms", "nonsense"])
