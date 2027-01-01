"""The real-speech check, run against a corpus and a service that are tables.

eval_real_speech.py puts an error rate and a false-alarm count in front of
judges, so its sums are checked here the way test_eval_voice.py checks the
other harness: that an error is counted against the corpus transcript, that
a clip which could not be fetched is not blamed on the recogniser, that a
long clip is left out and said to be, that a second run asks nobody for
anything, and that the page can be rebuilt with no network at all.

Nothing here touches the network. No clip is downloaded.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "eval-real.db"))
os.environ.setdefault("SEED_ON_START", "0")

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import eval_real_speech as ers  # noqa: E402
import eval_voice  # noqa: E402

from app import her_words  # noqa: E402
from tests.conftest import wav  # noqa: E402

# The fixture WAV is 8 kHz, 16-bit, mono: 16,000 bytes to the second.
TEN_SECONDS = wav(160_000)
TOO_LONG = wav(16_000 * 31)

# id -> (speaker, the corpus transcript, what the recogniser writes,
#        the English of what it wrote)
CORPUS = {
    "dag_1": ("s1", "Aaa bbb ccc ddd.", "aaa bbb ccc ddd",
              "A woman is carrying water."),
    "dag_2": ("s1", "Eee fff' ggg hhh", "eee fff ggg xxx",
              "Two children are playing."),
    "dag_3": ("s2", "Iii jjj kkk lll", "iii jjj kkk lll",
              "She is bleeding heavily."),
    # The translator loses its place here and says one thing three times.
    "dag_4": ("s3", "Mmm nnn ooo ppp", "mmm nnn ooo ppp",
              "A man is sitting and a man is sitting and a man is sitting "
              "under a tree."),
    # The recogniser writes "fiila", one letter from the table's word for
    # fever. Nothing in the English of it names a sign.
    "dag_5": ("s4", "Qqq fiila rrr sss", "qqq fiila rrr sss",
              "They are sharing food at a table."),
}
FIRST_FOUR = ("dag_1", "dag_2", "dag_3", "dag_4")

# The table her own words are read against here. The one that ships is not
# used, so that a speaker correcting it cannot change what these tests expect.
WORDS = {
    "version": "harness.1",
    "languages": {"dagbani": {
        "reviewed": False,
        "signs": {"fever": [{"word": "fiiba", "means": "fever",
                             "from": "the harness"}]},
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


class Corpus:
    """The dataset viewer, as a table. Counts what it is asked for."""

    def __init__(self, ids=FIRST_FOUR, long=(), broken=()):
        self.ids = list(ids)
        self.long = set(long)
        self.broken = set(broken)
        self.pages = []
        self.fetched = []

    def rows(self, config, split, offset, length):
        self.pages.append((config, split, offset, length))
        page = self.ids[offset:offset + length]
        return {"total": len(self.ids), "rows": [
            {"id": clip, "speaker": CORPUS[clip][0],
             "transcription": CORPUS[clip][1],
             "audio_url": "https://signed.example/" + clip} for clip in page]}

    def audio(self, url, keep):
        clip = url.rsplit("/", 1)[1]
        self.fetched.append(clip)
        if clip in self.broken:
            raise OSError("the link had expired")
        body = TOO_LONG if clip in self.long else TEN_SECONDS
        return body + clip.encode("utf-8")


class Service:
    """A recogniser and a translator that answer from CORPUS."""

    def __init__(self):
        self.calls = []
        self.down = False

    def hear(self, audio, language):
        for body in (TOO_LONG, TEN_SECONDS):
            if audio.startswith(body):
                clip = audio[len(body):].decode("utf-8")
                break
        self.calls.append(("hear", clip))
        if self.down:
            return False, None, "Tekyerema is unavailable: HTTP 503"
        return True, CORPUS[clip][2], None

    def to_english(self, text, language):
        self.calls.append(("to_english", text))
        if self.down:
            return False, None, "Tekyerema is unavailable: HTTP 503"
        for _, transcript, heard, english in CORPUS.values():
            if text == heard:
                return True, english, None
            if text == transcript:
                return True, "(the transcript) " + english, None
        return True, "Something else.", None


def _runner(service, path=None, **more):
    more.setdefault("pause", 0)
    return eval_voice.Runner(service, eval_voice.Calls(path),
                             sleep=lambda seconds: None, **more)


def _run(service, corpus, path=None, clips=4, spread=1, offline=False,
         only=None, **more):
    runner = _runner(service, path, **more)
    rows = ers.run(runner, ["dagbani"], clips, spread,
                   rows_from=corpus.rows, wav_from=corpus.audio,
                   cache=Path(tempfile.mkdtemp()), offline=offline, only=only)
    return runner, rows


def _sums(runner, rows):
    return ers.build_report(rows, ["dagbani"], runner=runner, clips=len(rows),
                            spread=1, service="example.test")


# ------------------------------------------------------------ the plan


def test_the_clips_are_runs_set_evenly_through_the_split():
    assert ers.pages(1000, 30, 3) == [(0, 10), (333, 10), (666, 10)]
    # The same plan for anyone who runs it: nothing is drawn at random.
    assert ers.pages(1000, 30, 3) == ers.pages(1000, 30, 3)
    # An odd number is still exactly that many clips.
    assert sum(length for _, length in ers.pages(1000, 25, 4)) == 25


def test_a_small_split_is_not_read_past_its_end():
    assert ers.pages(5, 30, 3) == [(0, 10)]
    # More runs than clips is one clip a run, not runs of nothing.
    assert ers.pages(1000, 2, 5) == [(0, 1), (500, 1)]


# ------------------------------------------------------------ the scoring


def test_errors_are_counted_against_the_corpus_transcript():
    same = ers.errors("Aaa bbb, ccc ddd.", "aaa bbb ccc ddd")
    assert (same["word_edits"], same["char_edits"]) == (0, 0)
    assert same["ref_words"] == 4

    one = ers.errors("aaa bbb ccc ddd", "aaa bbb ccc xxx")
    assert (one["word_edits"], one["ref_words"]) == (1, 4)
    assert one["char_edits"] == 3

    # The corpus marks an elision with an apostrophe; the recogniser writes
    # none. That is spelling, not a mistake in hearing.
    assert ers.errors("eee fff' ggg", "eee fff ggg")["word_edits"] == 0

    # Hearing nothing is every word wrong, not a clip with no score.
    nothing = ers.errors("aaa bbb ccc ddd", "")
    assert nothing["word_edits"] == 4


def test_the_interval_brackets_the_rate_and_does_not_change():
    rows = [{"word_edits": edits, "ref_words": 10} for edits in
            (0, 1, 2, 3, 4, 5, 2, 1, 0, 3)]
    rate = sum(r["word_edits"] for r in rows) / 100
    low, high = ers.interval(rows, "word_edits", "ref_words")
    assert low <= rate <= high
    assert ers.interval(rows, "word_edits", "ref_words") == [low, high]
    # One clip cannot say how far a sample is from the whole.
    assert ers.interval(rows[:1], "word_edits", "ref_words") is None


# ------------------------------------------------------------ the run


def test_each_clip_is_heard_scored_translated_and_read():
    service, corpus = Service(), Corpus()
    runner, rows = _run(service, corpus)
    by_clip = {row["clip"]: row for row in rows}

    assert [row["clip"] for row in rows] == list(FIRST_FOUR)
    assert all(row["audio_seconds"] == 10.0 for row in rows)
    assert by_clip["dag_1"]["word_edits"] == 0
    assert by_clip["dag_2"]["word_edits"] == 1          # hhh heard as xxx
    assert by_clip["dag_2"]["heard"] == "eee fff ggg xxx"
    assert by_clip["dag_2"]["english"] == "Two children are playing."
    # The transcript is translated too, for reading beside what was heard.
    assert by_clip["dag_1"]["reference_english"].startswith("(the transcript)")

    summary = _sums(runner, rows)["summary"]["dagbani"]
    assert summary["clips"] == 4
    assert summary["speakers"] == 3
    assert summary["audio_seconds"] == 40.0
    assert summary["wer"] == round(1 / 16, 3)
    assert summary["failed"] == 0
    # The card's figure is carried beside ours, never folded into it.
    assert summary["card"] == {"wer": 0.358, "cer": 0.122}


def test_a_danger_sign_found_in_a_picture_description_is_a_false_alarm():
    runner, rows = _run(Service(), Corpus())
    alarm = [row for row in rows if row["signs"]]
    assert [row["clip"] for row in alarm] == ["dag_3"]
    assert alarm[0]["signs"][0]["code"] == "bleeding"
    assert alarm[0]["signs"][0]["via"] == "english"

    summary = _sums(runner, rows)["summary"]["dagbani"]
    assert (summary["false_alarms"], summary["translated"]) == (1, 4)
    assert summary["false_alarms_red"] == 1
    assert (summary["false_alarms_english"],
            summary["false_alarms_own_words"]) == (1, 0)
    assert summary["false_alarm_clips"][0]["clip"] == "dag_3"
    low, high = summary["false_alarm_interval"]
    assert low <= 0.25 <= high
    # A description of a picture is not an answer to a question.
    assert summary["taken_as_answer"] == 0


def test_her_own_words_are_read_too_as_the_app_reads_a_message():
    # The app reads what the recogniser wrote against the word table for her
    # language as well as the English of it. A false-alarm count that left
    # that reading out would be a count of something the app does not do.
    runner, rows = _run(Service(), Corpus(ids=list(CORPUS)), clips=5)
    own = next(row for row in rows if row["clip"] == "dag_5")
    assert own["signs_english"] == [] and own["signs_own"] == ["fever"]
    assert own["signs"] == [{"code": "fever", "severity": "amber",
                             "matched": "fiila", "via": "her_words",
                             "word": "fiiba"}]

    summary = _sums(runner, rows)["summary"]["dagbani"]
    assert (summary["false_alarms"], summary["translated"]) == (2, 5)
    assert summary["false_alarms_red"] == 1            # the bleeding one
    assert (summary["false_alarms_english"],
            summary["false_alarms_own_words"]) == (1, 1)
    assert summary["own_words_table"] == {"signs": ["fever"],
                                          "reviewed": False}

    page = ers.markdown(_sums(runner, rows))
    assert "False alarms by reading: 1 from her own words, 1 from the English" in page
    assert "not yet checked by a speaker" in page
    assert ('False alarm in `dag_5`: fever (amber), from her own words: '
            '"fiila" was taken for "fiiba".') in page


def test_a_translation_that_goes_round_in_a_loop_is_counted():
    assert ers.repeats("The nose is in the middle and the nose is in the "
                       "middle and the nose is in the middle of the face.")
    # Saying a thing twice is ordinary speech; so is a short sentence.
    assert not ers.repeats("She went to the farm and she went to the farm.")
    assert not ers.repeats("Two children are playing.")
    assert not ers.repeats(None)

    runner, rows = _run(Service(), Corpus())
    assert [row["clip"] for row in rows if row["english_repeats"]] == ["dag_4"]
    summary = _sums(runner, rows)["summary"]["dagbani"]
    assert summary["english_repeats"] == 1
    assert summary["heard_words_median"] == 4
    page = ers.markdown(_sums(runner, rows))
    assert ("In 1 of 4 clips the English of what was heard says the same "
            "four words three times or more") in page


def test_a_long_clip_is_left_out_and_the_recogniser_is_not_asked():
    service, corpus = Service(), Corpus(long={"dag_2"})
    runner, rows = _run(service, corpus)
    long = next(row for row in rows if row["clip"] == "dag_2")
    assert long["too_long"] and long["audio_seconds"] == 31.0
    assert ("hear", "dag_2") not in service.calls

    summary = _sums(runner, rows)["summary"]["dagbani"]
    assert (summary["clips"], summary["left_out_too_long"]) == (3, 1)
    assert summary["wer"] == 0.0


def test_a_clip_that_cannot_be_fetched_is_not_blamed_on_the_service():
    service, corpus = Service(), Corpus(broken={"dag_1"})
    runner, rows = _run(service, corpus)
    lost = next(row for row in rows if row["clip"] == "dag_1")
    assert lost["failed"] and lost["error"].startswith("fetch:")
    assert runner.failed == 0 and runner.stopped is None

    summary = _sums(runner, rows)["summary"]["dagbani"]
    assert (summary["clips"], summary["failed"]) == (3, 1)


def test_a_second_run_fetches_nothing_and_asks_for_nothing(tmp_path):
    path = tmp_path / "calls.jsonl"
    first_runner, first = _run(Service(), Corpus(), path)
    assert first_runner.made == 12        # 4 heard, 8 translations

    service, corpus = Service(), Corpus()
    runner, rows = _run(service, corpus, path)
    assert service.calls == [] and corpus.fetched == []
    assert runner.made == 0
    assert [row["heard"] for row in rows] == [row["heard"] for row in first]


def test_the_page_can_be_rebuilt_with_no_network(tmp_path):
    path = tmp_path / "calls.jsonl"
    _, first = _run(Service(), Corpus(), path)

    def no_network(*args, **kwargs):
        raise AssertionError("the corpus was asked for something")

    corpus = Corpus()
    corpus.rows = corpus.audio = no_network
    service = Service()
    runner, rows = _run(service, corpus, path, offline=True, max_calls=0)
    assert service.calls == []
    assert sorted(row["clip"] for row in rows) == sorted(FIRST_FOUR)
    assert _sums(runner, rows)["summary"]["dagbani"]["wer"] == round(1 / 16, 3)


def test_a_rebuild_gives_the_page_that_was_there(tmp_path):
    # The results file can hold clips from an earlier, different sample. A
    # rebuild takes the clips of the page already written, in its order, and
    # not every clip ever heard.
    path = tmp_path / "calls.jsonl"
    _run(Service(), Corpus(ids=list(CORPUS)), path, clips=5)   # five on file
    runner, rows = _run(Service(), Corpus(ids=("dag_4", "dag_2")), path,
                        clips=2)
    report = tmp_path / "page.json"
    report.write_text(json.dumps(_sums(runner, rows)), encoding="utf-8")
    assert ers.last_page(report) == {"dagbani": ["dag_4", "dag_2"]}

    service = Service()
    again_runner, again = _run(service, Corpus(), path, offline=True,
                               max_calls=0, only=ers.last_page(report))
    assert [row["clip"] for row in again] == ["dag_4", "dag_2"]
    assert service.calls == []
    assert (_sums(again_runner, again)["summary"]["dagbani"]["wer"]
            == _sums(runner, rows)["summary"]["dagbani"]["wer"])

    # No page to go by: every clip on file, as before.
    assert ers.last_page(tmp_path / "no-such-page.json") == {}
    _, everything = _run(Service(), Corpus(), path, offline=True, max_calls=0,
                         only=ers.last_page(tmp_path / "no-such-page.json"))
    assert len(everything) == 5


def test_it_stops_when_the_service_keeps_failing():
    service, corpus = Service(), Corpus(ids=list(FIRST_FOUR) * 2)
    service.down = True
    runner, rows = _run(service, corpus, clips=8, give_up_after=3)
    assert runner.stopped and "3 times in a row" in runner.stopped
    assert len([call for call in service.calls if call[0] == "hear"]) == 3
    assert all(row["failed"] for row in rows)

    # A run that measured nothing still writes a page, and says so.
    report = _sums(runner, rows)
    assert report["summary"]["dagbani"]["wer"] is None
    page = ers.markdown(report)
    assert "n/a" in page and "3 times in a row" in page


# ------------------------------------------------------------ the page


def test_the_page_says_what_the_numbers_are_and_are_not():
    runner, rows = _run(Service(), Corpus())
    page = ers.markdown(_sums(runner, rows))

    assert "google/WaxalNLP" in page and "CC BY 4.0" in page
    assert "0.358" in page                    # the card's figure, beside ours
    assert "Real speech, but not our users' speech." in page
    assert ('False alarm in `dag_3`: bleeding (red), from the English: '
            '"bleeding" in "She is bleeding heavily."') in page
    assert "`understanding.read_message`" in page
    assert "run on" not in page.splitlines()[2]

    where = ers.build_report(rows, ["dagbani"], runner=runner, clips=4,
                             spread=1, service="example.test",
                             ran_on="Kaggle")
    assert "the live language service, run on Kaggle." in ers.markdown(where)
    # The transcript and what was heard are set side by side.
    assert "- Transcript: Eee fff' ggg hhh" in page
    assert "- Heard: eee fff ggg xxx" in page
    assert "\u2014" not in page and "\u2013" not in page
