"""Whether what she said was yes, or no, or neither.

The decider is built to say "neither" readily, and these tests hold it to
that: a wrong "no" to "are you bleeding?" is a danger sign denied on her
behalf by a machine, and "neither" costs her one keypress.

Pure functions and a data file. Nothing here touches the network or the
database.
"""
import json

import pytest

from app.language import tekyerema, yesno

LANGUAGES = ("dagbani", "kusaal", "twi", "ewe", "hausa")


# ------------------------------------------------------------ plain answers


@pytest.mark.parametrize("language,said,english,answer", [
    # What the service's own recogniser wrote when its own voice said them.
    ("twi", "ane", "I don't know.", "yes"),
    ("twi", "aane", "Yes", "yes"),
    ("twi", "Aane, me ho ye.", "Yes, I'm fine.", "yes"),
    ("twi", "daabi", "No", "no"),
    ("twi", "daabi menni", "No, I don't have it.", "no"),
    ("twi", "Dabi.", "No", "no"),
    ("hausa", "haka ne", "That's how it is.", "yes"),
    ("hausa", "na'am", "yes", "yes"),
    ("hausa", "a'a ba ka bani", "No, you didn't give it to me.", "no"),
    ("hausa", "aa", "no", "no"),
    ("ewe", "ao menye fifia o", "No, not now.", "no"),
    ("dagbani", "Iin.", "Yes.", "yes"),
    ("dagbani", "iin, m mali", "Yes, I have.", "yes"),
    ("dagbani", "aayi, m ka", "No, I don't.", "no"),
    ("kusaal", "ɛɛn, m mɔr", "yes, I have", "yes"),
    ("kusaal", "ayei, m ka'", "no, I am not", "no"),
    # English is accepted in every language.
    ("dagbani", "Yes", "Yes", "yes"),
    ("hausa", "No, no.", "No, no.", "no"),
    ("english", "Yes, that is right.", None, "yes"),
    ("english", "Yeah.", None, "yes"),
    ("english", "No it is not.", None, "no"),
    ("english", "No, no, no, no", None, "no"),
])
def test_a_plain_answer_is_understood(language, said, english, answer):
    decision = yesno.decide(said, language, english)
    assert decision.understood == answer, decision.evidence()
    assert decision.digit == {"yes": "1", "no": "2"}[answer]
    assert decision.matched, "the word that decided it is named"


@pytest.mark.parametrize("language,said,english", [
    # Nothing at all.
    ("dagbani", "", None),
    ("twi", "   ", ""),
    ("hausa", "...", None),
    # Words that are not an answer.
    ("twi", "me ho ye", "I am fine."),
    ("english", "I am bleeding", None),
    ("english", "Maybe", None),
    ("english", "Okay", None),
    # An answer word that is not how she began.
    ("english", "I said yes", None),
    ("twi", "me se daabi", "I said no"),
    # Both.
    ("english", "yes no", None),
    ("twi", "aane daabi", "Yes, no"),
    # "No problem" agrees; it does not refuse.
    ("english", "No problem", None),
    ("twi", "no wahala", None),
    # What the recogniser really wrote for a Dagbani and a Kusaal yes and no.
    # None of it is in the table, and none of it may be guessed at.
    ("dagbani", "yila", "to be quiet"),
    ("dagbani", "ayi", "two"),
    ("dagbani", "aa yi", "removed"),
    ("kusaal", "yɛɛt", "to say, say"),
    ("kusaal", "ke", "to be"),
    # One letter is never an answer: the recogniser wrote "e" for the Ewe
    # yes and for the Ewe no alike.
    ("ewe", "e", "e"),
    ("ewe", "ɛ̃", "yes"),
    ("hausa", "e", "e"),
    ("hausa", "i", "i"),
])
def test_anything_less_than_plain_is_neither(language, said, english):
    decision = yesno.decide(said, language, english)
    assert decision.understood is None, decision.evidence()
    assert decision.digit is None
    assert decision.why


# ------------------------------------------------------------ the second opinion


def test_a_translation_alone_never_decides():
    """The case that set the rule. The service's recogniser wrote the Hausa
    yes "na'am" as "na'a", and its translator reads "na'a" back as "No". A
    decider that trusted the translation would have recorded her yes as a
    denial."""
    decision = yesno.decide("na'a", "hausa", "No")
    assert decision.understood is None
    assert decision.translation == "no"
    assert "translation alone" in decision.why


def test_a_translation_that_disagrees_takes_the_decision_away():
    decision = yesno.decide("ɛɛn", "kusaal", "no")
    assert decision.understood is None
    assert (decision.words, decision.translation) == ("yes", "no")


def test_a_translation_that_says_nothing_either_way_leaves_her_words_standing():
    # "ane" is the recogniser's spelling of the Twi yes; the translator reads
    # it as "I don't know", which is neither a yes nor a no.
    decision = yesno.decide("ane", "twi", "I don't know.")
    assert decision.understood == "yes"
    assert decision.translation is None


def test_without_a_translation_her_words_decide():
    assert yesno.decide("daabi", "twi", None).understood == "no"


# ------------------------------------------------------------ guards


def test_english_no_in_a_twi_call_counts_only_when_it_is_all_she_said():
    # "no" is an everyday Twi word: the service's own Twi for "Yes, I am" is
    # "Aane, me ne no".
    assert yesno.decide("no", "twi").understood == "no"
    assert yesno.decide("no yɛ", "twi").understood is None
    assert yesno.decide("ane mene no", "twi").understood == "yes"
    # In an English call it is how a no begins.
    assert yesno.decide("no I am not", "english").understood == "no"


def test_marks_case_and_punctuation_do_not_matter():
    assert yesno.normalise("  A'a, BA haka ba ne! ") == ["aa", "ba", "haka",
                                                        "ba", "ne"]
    assert yesno.normalise("Ɛ̃ɛ̃n") == ["ɛɛn"], "the letter stays, the mark goes"
    assert yesno.normalise("Na\u2019am") == ["naam"]
    assert yesno.normalise("1 2 3") == []
    assert yesno.decide("DAABI!!", "twi").understood == "no"
    assert yesno.decide("A\u2019a", "hausa").understood == "no"


# ------------------------------------------------------------ the table


def _table():
    return json.loads(yesno.WORDS_FILE.read_text(encoding="utf-8"))


def test_every_language_the_recogniser_hears_has_a_row():
    rows = _table()["languages"]
    for language in tekyerema.TK_CODE:
        assert language in rows, language
    for language in LANGUAGES:
        row = rows[language]
        assert row["reviewed"] is False, (
            "{} is marked reviewed; that is for a speaker to set".format(language))
        assert row["reviewed_by"] is None
        assert not yesno.reviewed(language)
        for answer in ("yes", "no"):
            for item in row[answer]:
                assert item["word"].strip()
                assert item["from"].strip(), (
                    "{} {!r} does not say where it came from".format(
                        language, item["word"]))


def test_no_word_means_both_and_no_word_is_one_letter():
    for language in LANGUAGES + ("english",):
        entries = yesno.table(language)
        seen = {}
        for entry in entries:
            assert not (len(entry.tokens) == 1 and len(entry.tokens[0]) == 1)
            assert seen.setdefault(entry.tokens, entry.polarity) == entry.polarity, (
                "{} lists {!r} as both yes and no".format(language, entry.word))


def test_a_one_letter_word_is_refused_even_if_someone_lists_it(tmp_path,
                                                               monkeypatch):
    data = _table()
    data["languages"]["ewe"]["yes"] = [{"word": "ɛ̃", "from": "a test"}]
    path = tmp_path / "words.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(yesno, "WORDS_FILE", path)
    yesno.reload()
    try:
        assert yesno.decide("ɛ̃", "ewe", "yes").understood is None
    finally:
        monkeypatch.undo()
        yesno.reload()


def test_words_the_probe_ruled_out_are_not_in_the_table():
    """Each of these looked like a candidate and failed a check: see the
    not_included notes in the data file."""
    ruled_out = {"dagbani": ["ayi", "anahi", "ii"],
                 "kusaal": ["anaasi", "yee", "ayi"],
                 "hausa": ["na'a", "i", "babu"],
                 "ewe": ["e", "ee", "oo", "awo", "eye"],
                 "twi": ["ye", "yoo"]}
    for language, words in ruled_out.items():
        for word in words:
            assert yesno.decide(word, language).understood is None, (
                language, word)


def test_an_unknown_language_still_hears_english():
    assert yesno.decide("yes", "frafra").understood == "yes"
    assert yesno.decide("ɛɛn", "frafra").understood is None
    assert yesno.words("frafra") == {"yes": [], "no": [], "reviewed": False}


def test_the_decision_carries_its_evidence():
    evidence = yesno.decide("daabi menni", "twi", "No, I don't have it.").evidence()
    assert evidence == {"words": "no", "translation": "no",
                        "matched": ["daabi"], "why": 'She began with "daabi".'}
