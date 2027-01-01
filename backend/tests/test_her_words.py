"""Reading danger signs out of her own words, in her own language.

Two things are pinned here. The matcher: that a listed word counts only as a
whole word, that a long word may be one letter out and a short one may not,
that the recogniser's own spellings are taken exactly, that "how bad" and
"not" are read only where the table says how. And the table that ships:
that every entry says where it came from, that no language claims a review
it has not had, and that what the service's recogniser really wrote for the
sentences the table was built from is found.

The matcher is tested on a practice table of invented words, so that a
speaker correcting the real table never breaks a test about the mechanics.

Nothing here touches the network or the database.
"""
import json

import pytest

from app import her_words, understanding
from app.engines.risk import AMBER_SIGNS, RED_SIGNS
from app.language import yesno

LANGUAGES = ("dagbani", "kusaal", "twi", "ewe", "hausa")

# Invented words. "blodo" and "febaro" are long enough to be a letter out;
# "feba" and "koma" are not.
PRACTICE = {
    "version": "practice.1",
    "languages": {
        "practice": {
            "reviewed": False,
            "signs": {
                "bleeding": [
                    {"word": "blodo", "means": "blood", "from": "invented",
                     "heard_as": [{"word": "bolo do", "from": "invented"}],
                     "unless_next_to": [{"word": "presa", "from": "invented"},
                                        {"word": "bilong dokta",
                                         "from": "invented"}]},
                    {"word": "blodo i flo", "means": "blood is flowing",
                     "from": "invented"},
                ],
                "fever": [
                    {"word": "feba", "means": "fever", "from": "invented",
                     "heard_as": [{"word": "pebaro", "from": "invented"}]},
                ],
                "unconscious": [
                    {"word": "koma", "means": "fainted", "from": "invented"},
                    {"word": "komal", "means": "fell senseless",
                     "from": "invented"},
                ],
                "severe_headache": [
                    {"word": "kapo dolo", "means": "headache",
                     "from": "invented", "needs_how_bad": True},
                    {"word": "aimist", "means": "blurred sight",
                     "from": "invented"},
                ],
                "difficulty_breathing": [
                    {"word": "nai gat bref", "means": "cannot breathe",
                     "from": "invented"},
                ],
                "swelling": [
                    {"word": "e", "means": "one letter, never taken",
                     "from": "invented"},
                ],
                "painful_urination": [
                    {"word": "pipi", "means": "urine", "from": "invented",
                     "only_with": [
                         {"word": "paen", "means": "pain", "from": "invented",
                          "heard_as": [{"word": "pen", "from": "invented"}]},
                         {"word": "bonem", "means": "burns",
                          "from": "invented"}]},
                ],
            },
            "how_bad": [
                {"word": "tumas", "means": "very much", "from": "invented",
                 "heard_as": [{"word": "tu mas", "from": "invented"}]},
            ],
            "negation": {
                "before": [{"word": "nai", "from": "invented"},
                           {"word": "nai gat", "from": "invented"}],
                "reach": 2,
                "stops": [{"word": "bat", "from": "invented"}],
                "from": "invented",
            },
        },
        "plain": {
            "reviewed": False,
            "signs": {"bleeding": [{"word": "blodo", "means": "blood",
                                    "from": "invented"}]},
            "negation": {"handled": False, "why": "no evidence"},
        },
    },
}


@pytest.fixture
def practice(tmp_path, monkeypatch):
    path = tmp_path / "danger_words.json"
    path.write_text(json.dumps(PRACTICE, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(her_words, "WORDS_FILE", path)
    her_words.reload()
    yield
    monkeypatch.undo()
    her_words.reload()


def codes(text, language="practice"):
    return [sign["code"] for sign in her_words.find_signs(text, language)]


# ------------------------------------------------------------ whole words


def test_a_listed_word_is_found_and_says_which_word_it_was(practice):
    (sign,) = her_words.find_signs("Mi si blodo tude.", "practice")
    assert sign == {"code": "bleeding", "label": RED_SIGNS["bleeding"],
                    "severity": "red", "matched": "blodo", "word": "blodo",
                    "means": "blood"}


def test_a_word_is_never_found_inside_a_longer_word(practice):
    assert codes("mi blodoman") == []
    assert codes("unblodo") == []
    assert codes("febaland komatose") == []
    assert codes("feba") == ["fever"]


def test_a_phrase_is_the_same_whole_words_in_the_same_order(practice):
    assert codes("nai gat bref") == ["difficulty_breathing"]
    assert codes("mi nai gat bref gud") == ["difficulty_breathing"]
    assert codes("bref gat nai") == []
    assert codes("nai gat wan bref") == []
    assert codes("nai gatbref") == []
    # The longer reading is the one reported.
    (sign,) = her_words.find_signs("blodo i flo", "practice")
    assert sign["word"] == "blodo i flo" and sign["matched"] == "blodo i flo"


def test_how_it_is_written_does_not_matter(practice):
    for text in ("BLODO", "Blodo!", "  blodo  ", "blòdó", "blo'do", "blodo."):
        assert codes(text) == ["bleeding"], text
    assert her_words.find_signs("blodo", "practice") == \
        her_words.find_signs("blodo", "practice")


# ------------------------------------------------------------ one letter out


@pytest.mark.parametrize("heard", ["blode", "blodoo", "blod", "bloto", "xblodo"])
def test_a_long_word_may_be_one_letter_out(practice, heard):
    (sign,) = her_words.find_signs("mi si " + heard, "practice")
    assert sign["code"] == "bleeding"
    assert sign["matched"] == heard, "what she was heard to say"
    assert sign["word"] == "blodo", "what it was taken for"


@pytest.mark.parametrize("heard", [
    "blede",      # two letters changed
    "bldoo",      # two letters swapped
    "blo",        # two missing
    "blodooo",    # two added
])
def test_but_not_two(practice, heard):
    assert codes("mi si " + heard) == []


@pytest.mark.parametrize("heard", ["febo", "febaa", "feb", "peba", "kom", "komo"])
def test_a_short_word_must_be_exact(practice, heard):
    """One letter changed in a four-letter word is another word."""
    assert codes(heard) == []


def test_only_one_word_of_a_phrase_may_be_out(practice):
    assert codes("blodo i flo") == ["bleeding"]
    assert her_words.find_signs("blode i flo", "practice")[0]["word"] == \
        "blodo i flo"
    # "flo" is short, so it must be exact; the word alone is still found.
    assert her_words.find_signs("blodo i flu", "practice")[0]["word"] == "blodo"
    assert codes("blode i flu") == ["bleeding"]
    assert her_words.find_signs("blode i flu", "practice")[0]["word"] == "blodo"


def test_a_word_on_the_list_is_only_ever_itself(practice):
    """A heard word the table knows is never taken for a different listed
    word a letter away. "koma" and "komal" are both listed and are never
    confused; here a second long word is added a letter from "blodo"."""
    assert her_words.find_signs("koma", "practice")[0]["word"] == "koma"
    assert her_words.find_signs("komal", "practice")[0]["word"] == "komal"
    path = her_words.WORDS_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    data["languages"]["practice"]["signs"]["fever"].append(
        {"word": "blodi", "means": "a different word", "from": "invented"})
    path.write_text(json.dumps(data), encoding="utf-8")
    her_words.reload()
    assert codes("blodi") == ["fever"], "not bleeding, though one letter off"
    assert codes("blodo") == ["bleeding"]
    # A word the table does not know may still be a letter from either.
    assert codes("blode") == ["bleeding", "fever"]


# ------------------------------------------------------------ heard as


def test_the_recognisers_own_spelling_is_taken_exactly(practice):
    (sign,) = her_words.find_signs("mi si bolo do", "practice")
    assert (sign["code"], sign["matched"], sign["word"]) == (
        "bleeding", "bolo do", "blodo")
    assert codes("pebaro") == ["fever"]
    # No further allowance on a spelling that is already a letter or two out.
    assert codes("pebar") == [] and codes("pebaroo") == []
    assert codes("bolo dol") == []


# ------------------------------------------------------------ how bad


def test_three_signs_are_only_named_with_how_bad(practice):
    assert codes("mi gat kapo dolo") == []
    assert codes("mi gat kapo dolo tumas") == ["severe_headache"]
    assert codes("tumas kapo dolo") == ["severe_headache"]
    assert codes("kapo dolo i de tu mas") == ["severe_headache"]
    (sign,) = her_words.find_signs("mi gat kapo dolo tumas", "practice")
    assert sign["matched"] == "kapo dolo tumas"
    assert sign["word"] == "kapo dolo"
    # Too far away to be about the headache.
    far = "kapo dolo " + "wan " * 7 + "tumas"
    assert codes(far) == []
    # Blurred sight stands without it, as in the English reading.
    assert codes("mi gat aimist") == ["severe_headache"]


def test_an_entry_may_count_only_beside_a_word_of_its_own(practice):
    """ "Urine" is not a danger sign. "Urine" beside "pain" is."""
    assert codes("mi go pipi") == []
    assert codes("paen taem mi pipi") == ["painful_urination"]
    assert codes("mi pipi na hem i bonem") == ["painful_urination"]
    assert codes("pipi pen") == ["painful_urination"], "as the recogniser spells it"
    assert codes("pipi bonen") == ["painful_urination"], "a long word, one letter out"
    assert codes("paen") == [], "and the other word alone is nothing"
    (sign,) = her_words.find_signs("mi filim paen taem mi pipi", "practice")
    assert sign["matched"] == "paen taem mi pipi"
    assert (sign["word"], sign["means"]) == ("pipi", "urine")
    assert codes("pipi " + "wan " * 7 + "paen") == []
    # "How bad" is not one of its words.
    assert codes("pipi tumas") == []


def test_a_neighbour_can_make_a_word_something_else(practice):
    """Blood pressure is not bleeding."""
    assert codes("dokta i lukim blodo presa") == []
    assert codes("presa blodo i antap") == []
    assert codes("blodo bilong dokta") == []
    assert codes("bolo do presa") == [], "the recogniser's spelling too"
    # Only right beside it.
    assert codes("blodo i gat presa") == ["bleeding"]
    # And the one mention is set aside, not the whole message.
    assert codes("blodo presa i orait bat mi si blodo") == ["bleeding"]


# ------------------------------------------------------------ not


def test_a_denial_takes_a_match_back_only_where_the_table_says_how(practice):
    assert codes("mi nai blodo") == []
    assert codes("nai gat feba") == []
    assert codes("mi nai si eni blodo") == [], "two words is within reach"
    assert codes("mi nai si eni smol blodo") == ["bleeding"], "three is not"
    # A word that begins a new thought ends the denial.
    assert codes("mi nai gud bat blodo") == ["bleeding"]
    assert codes("nai feba bat mi si blodo") == ["bleeding"]
    # A denial reaches forward only.
    assert codes("blodo nai") == ["bleeding"]
    # A phrase that has its own "not" in it is not taken back by it.
    assert codes("mi nai gat bref") == ["difficulty_breathing"]

    # The same words in a language whose table says nothing about denial.
    assert codes("mi nai blodo", "plain") == ["bleeding"]
    assert her_words.words("plain")["denials_read"] is False
    assert her_words.words("practice")["denials_read"] is True


def test_a_denied_word_is_kept_for_her_worker_and_raises_nothing(practice):
    """The "not" is read from one short word. If that reading is wrong a real
    sign is gone, so what was heard is written down for her worker."""
    (note,) = her_words.find_denied("mi nai blodo", "practice")
    assert (note["code"], note["word"], note["means"], note["denied_by"]) == (
        "bleeding", "blodo", "blood", "nai")
    assert note["label"] == RED_SIGNS["bleeding"]
    assert codes("mi nai blodo") == []

    # Named plainly somewhere else in the message: a sign, and only a sign.
    assert codes("mi nai blodo bat mi si blodo") == ["bleeding"]
    assert her_words.find_denied("mi nai blodo bat mi si blodo",
                                 "practice") == []
    # A word that would not have been a sign anyway is not a denied sign.
    assert her_words.find_denied("mi nai kapo dolo", "practice") == []
    assert [n["code"] for n in her_words.find_denied(
        "mi nai kapo dolo tumas", "practice")] == ["severe_headache"]
    # No table of denials, no words, no language: nothing.
    assert her_words.find_denied("mi nai blodo", "plain") == []
    assert her_words.find_denied("", "practice") == []
    assert her_words.find_denied(None, None) == []

    # Beside a message: not repeated when either reading names the sign, and
    # never for a call in English, whose words the rules read.
    assert [n["code"] for n in understanding.said_with_not(
        "mi nai blodo", "practice", [])] == ["bleeding"]
    assert understanding.said_with_not(
        "mi nai blodo", "practice", [{"code": "bleeding"}]) == []
    assert understanding.said_with_not("I am not bleeding", "english", []) == []


# ------------------------------------------------------------ the results


def test_emergencies_first_in_the_engines_order(practice):
    found = her_words.find_signs("feba, koma, blodo", "practice")
    assert [s["code"] for s in found] == ["bleeding", "unconscious", "fever"]
    assert [s["severity"] for s in found] == ["red", "red", "amber"]
    assert found[2]["label"] == AMBER_SIGNS["fever"]
    assert set(found[0]) == {"code", "label", "severity", "matched", "word",
                             "means"}


def test_one_letter_is_never_a_word(practice):
    assert codes("e") == [] and codes("mi e") == []
    assert "swelling" not in her_words.covered("practice")
    assert her_words.covered("practice") == [
        "bleeding", "severe_headache", "difficulty_breathing", "unconscious",
        "fever", "painful_urination"]


def test_it_takes_anything_and_a_language_with_no_table_finds_nothing(practice):
    assert her_words.find_signs(None, "practice") == []
    assert her_words.find_signs("", "practice") == []
    assert her_words.find_signs("1234 !!! ...", "practice") == []
    assert her_words.find_signs("blodo", "english") == []
    assert her_words.find_signs("blodo", "frafra") == []
    assert her_words.find_signs("blodo", None) == []
    assert her_words.covered("frafra") == []
    assert her_words.reviewed("frafra") is False
    assert her_words.version() == "practice.1"


# ------------------------------------------------------------ both readings


def test_a_sign_found_either_way_is_named_and_says_which_way(practice):
    found = understanding.read_message(
        "mi si blodo", "practice", "I have a fever since yesterday.")
    assert [(s["code"], s["via"]) for s in found] == [
        ("bleeding", "her_words"), ("fever", "english")]
    bleeding, fever = found
    assert bleeding == {
        "code": "bleeding", "label": RED_SIGNS["bleeding"], "severity": "red",
        "matched": "blodo", "via": "her_words", "word": "blodo",
        "means": "blood", "english_matched": None}
    assert fever == {
        "code": "fever", "label": AMBER_SIGNS["fever"], "severity": "amber",
        "matched": "fever", "via": "english", "word": None, "means": None,
        "english_matched": None}
    assert understanding.red_signs(found) == ["bleeding"]
    assert understanding.reason_codes(found) == ["sign.bleeding", "sign.fever"]


def test_found_both_ways_is_her_words_with_the_english_beside_it(practice):
    (sign,) = understanding.read_message("mi si blodo", "practice",
                                         "I am bleeding.")
    assert sign["via"] == "her_words"
    assert (sign["matched"], sign["english_matched"]) == ("blodo", "bleeding")


def test_neither_reading_takes_away_what_the_other_found(practice):
    # The English denies it; her words name it. It is named.
    assert [s["code"] for s in understanding.read_message(
        "mi si blodo", "practice", "I am not bleeding.")] == ["bleeding"]
    # Her words deny it; the English names it. It is named.
    (sign,) = understanding.read_message("mi nai blodo", "practice",
                                         "I am bleeding.")
    assert (sign["code"], sign["via"]) == ("bleeding", "english")


def test_her_words_are_read_with_no_english_at_all(practice):
    for english in (None, ""):
        (sign,) = understanding.read_message("blodo", "practice", english)
        assert (sign["code"], sign["via"]) == ("bleeding", "her_words")
    assert understanding.read_message(None, "practice", None) == []
    assert understanding.read_message("", "practice", "") == []


def test_a_call_in_english_has_one_reading(practice):
    (sign,) = understanding.read_message("I am bleeding.", "english",
                                         "I am bleeding.")
    assert sign["via"] == "english" and sign["word"] is None
    # And English words are not looked up in another language's table.
    assert understanding.read_message("blodo", "english", "blodo") == []


# ------------------------------------------------------------ the table


def _rows():
    data = json.loads(her_words.WORDS_FILE.read_text(encoding="utf-8"))
    return data, data["languages"]


def test_the_table_that_ships_says_where_every_word_came_from():
    data, languages = _rows()
    assert data["version"] == her_words.version()
    for promise in ("about", "how_it_was_made", "reviewed_means",
                    "heard_as_means", "needs_how_bad_means", "only_with_means",
                    "unless_next_to_means", "matching", "not_read",
                    "wordings_looked_at"):
        assert data.get(promise), promise
    assert sorted(languages) == sorted(LANGUAGES)
    known = {rule.code for rule in understanding.RULES}
    assert known <= set(RED_SIGNS) | set(AMBER_SIGNS)

    for language, row in languages.items():
        assert row["reviewed"] is False, (
            language + ": no speaker has signed this off yet")
        assert row["reviewed_by"] is None
        assert set(row["signs"]) <= known, language
        for code, items in row["signs"].items():
            assert items, (language, code, "an empty list is left out")
            for item in items:
                where = (language, code, item.get("word"))
                assert item["word"].strip() and item["means"].strip(), where
                assert len(item["from"]) > 20, where
                tokens = yesno.normalise(item["word"])
                assert 1 <= len(tokens) <= 5, where
                assert not (len(tokens) == 1 and len(tokens[0]) < 3), where
                for other in ((item.get("heard_as") or [])
                              + (item.get("only_with") or [])
                              + (item.get("unless_next_to") or [])):
                    assert other["word"].strip(), where
                    assert len(other["from"]) > 20, where
        for item in row.get("how_bad") or []:
            assert item["word"].strip() and len(item["from"]) > 20, language
        denial = row["negation"]
        if denial.get("before") or denial.get("after"):
            assert len(denial["from"]) > 20, language
            for item in ((denial.get("before") or [])
                         + (denial.get("after") or [])
                         + (denial.get("stops") or [])):
                assert len(item["from"]) > 20, (language, item)
        else:
            assert denial["handled"] is False and len(denial["why"]) > 20, (
                language + ": says plainly that a denial is not read")
        # Every sign is either covered or accounted for.
        left_out = {item.get("sign") for item in row.get("not_included") or []}
        for code in known:
            assert code in row["signs"] or code in left_out, (
                language, code, "neither listed nor explained")
        for item in row.get("not_included") or []:
            assert len(item["why"]) > 20, (language, item)
        # A sign that needs "how bad" can only be found where the language
        # has a how-bad word.
        needy = [item for items in row["signs"].values() for item in items
                 if item.get("needs_how_bad")]
        if needy:
            assert row.get("how_bad"), language


def test_the_table_and_the_matcher_agree_on_what_is_usable():
    _, languages = _rows()
    for language, row in languages.items():
        assert her_words.covered(language) == [
            code for code in list(RED_SIGNS) + list(AMBER_SIGNS)
            if code in row["signs"]], language
        listed = her_words.words(language)
        assert listed["reviewed"] is False
        for code, items in row["signs"].items():
            assert sorted(listed["signs"][code]) == sorted(
                item["word"] for item in items), (language, code)
        # Every listed word, and every spelling of it the recogniser is
        # known by, finds its own sign when it is all she said -- unless it
        # counts only beside another word, and then it finds it beside one.
        how_bad = [item["word"] for item in row.get("how_bad") or []]
        for code, items in row["signs"].items():
            for item in items:
                beside = ""
                if item.get("needs_how_bad"):
                    beside += " " + how_bad[0]
                if item.get("only_with"):
                    beside += " " + item["only_with"][0]["word"]
                spellings = [item["word"]] + [
                    variant["word"] for variant in item.get("heard_as") or []]
                for said in spellings:
                    if beside:
                        assert code not in [s["code"] for s in
                                            her_words.find_signs(said, language)]
                    found = her_words.find_signs(said + beside, language)
                    assert code in [s["code"] for s in found], (language, said)


# ------------------------------------------------------------ the evidence
#
# What the table was built from, held to it. Each line below is something the
# language service really wrote on 2027-01-01: its own translation of an
# English sentence, or what its recogniser made of its own voice saying one.
# They are the first wording of each sign in the evaluation, the stage's own
# samples and the probe's sentences; none is a held-out wording. The answers
# are kept in docs/evaluation/. If a correction to the table breaks a line
# here, the line says which piece of evidence no longer agrees with it.


FOUND = [
    # Twi: the case that began this. The recogniser had the word for blood;
    # the translator made "My body is my blood and my throat is my pain".
    ("twi", "me ho yɛ me mogya na me tirimu yɛ me ya pa", ["bleeding"]),
    ("twi", "me ho yɛ me mogya", ["bleeding"]),
    ("twi", "ɔrhye mogya", ["bleeding"]),
    ("twi", "me tim yɛ me ya paa", ["severe_headache"]),
    ("twi", "Me tirim yɛ me ya paa.", ["severe_headache"]),
    ("twi", "me nsuo no abubu", ["water_broken"]),
    ("twi", "ne ho hyehyɛ me", ["fever"]),
    ("twi", "ne ho hyehye me na m ani ne me nsa ayɛ me hyew", ["fever"]),
    ("twi", "Ɔwɔ atiridii.", ["fever"]),
    # Hausa, as the recogniser wrote it.
    ("hausa", "suna zu ba da jini", ["bleeding"]),
    ("hausa", "tana zu ba da jini", ["bleeding"]),
    ("hausa", "ina zubar da jini kuma ina da ciwon kai mai tsanani",
     ["bleeding", "severe_headache"]),
    ("hausa", "suna da zazabi", ["fever"]),
    # Hausa, as the service wrote it. The recogniser lost these; a voice it
    # hears better would not.
    ("hausa", "Jariri na bai yi motsi ba tun jiya.", ["reduced_fetal_movement"]),
    ("hausa", "Jaririn ba ya motsi.", ["reduced_fetal_movement"]),
    ("hausa", "Ruwa na ya karye.", ["water_broken"]),
    ("hausa", "Ba zan iya numfashi da kyau ba.", ["difficulty_breathing"]),
    ("hausa", "wahalar numfashi", ["difficulty_breathing"]),
    ("hausa", "Ina da zazzabi kuma fuskata da hannuna sun kumbura.",
     ["fever", "swelling"]),
    ("hausa", "Fuskarta ta kumbura.", ["swelling"]),
    ("hausa", "Ina ci gaba da amai.", ["severe_vomiting"]),
    ("hausa", "Tana amai sosai.", ["severe_vomiting"]),
    ("hausa", "Yana ciwo idan na yi fitsari.", ["painful_urination"]),
    # Ewe.
    ("ewe", "yevu le ɖiɖim eye ta le eve yemevie", ["bleeding"]),
    ("ewe", "Nye ʋu le ɖiɖim eye ta le veyem vevie.",
     ["bleeding", "severe_headache"]),
    ("ewe", "Nye vidzĩ meʋu o tso etsɔ.", ["reduced_fetal_movement"]),
    ("ewe", "nyetsigba", ["water_broken"]),
    ("ewe", "Nye tsi gbã.", ["water_broken"]),
    # Dagbani and Kusaal: the call script's own questions.
    ("dagbani", "A dɔɣiri kambɔŋ ni ʒim mali a?", ["bleeding"]),
    ("dagbani", "A mali zuɣuyaali talima bee ʒiɛ\u2019 titali?",
     ["severe_headache"]),
    ("dagbani", "A mali fiiba?", ["fever"]),
    ("kusaal", "Fʋ mɔr ziim nɛ du'a la ni?", ["bleeding"]),
    ("kusaal", "M ziim.", ["bleeding"]),
]


@pytest.mark.parametrize("language,said,expected", FOUND)
def test_what_the_table_was_built_from_is_found(language, said, expected):
    found = her_words.find_signs(said, language)
    assert [sign["code"] for sign in found] == expected, (said, found)
    for sign in found:
        assert sign["matched"] and sign["word"] and sign["means"]


NOT_FOUND = [
    # A denial, where the table says how the language denies. These are the
    # recogniser's own words for the service's "I am not bleeding" and the
    # like, and for the stage's "not bleeding" sample.
    ("hausa", "ba na zuba da jini"),
    ("hausa", "ba na zuba da jini sina so in tambaya lokacin ziyarar tatta da ba"),
    ("hausa", "ba ta zu ba da jini"),
    ("hausa", "ba ta da zazabi"),
    ("hausa", "ba ni da ciwonkai"),
    ("hausa", "Babu jini."),
    ("twi", "ɛnyɛ me mogya na ɛbɔ me"),
    ("twi", "ɛnyɛ me mogya na ɛbɔ me mepɛ sɛ mebisa berɛ a me nsrahwɛ a edi "
            "hɔ no bɛyɛ"),
    ("twi", "Ɔnyɛ atiridii."),
    ("ewe", "Ta mele veyem o."),
    ("ewe", "Nyemele ʋu kum o."),
    ("kusaal", "M pʋ ziim."),
    ("dagbani", "n bi zohi"),
    # A word that only looks like the sign.
    ("hausa", "hawan jini"),                 # blood pressure
    ("hausa", "an duba hawan jini na"),
    ("ewe", "ʋu"),                           # blood, and a car
    ("ewe", "ʋu ƒe agbɔsɔsɔ"),
    # Not bad enough to be the engine's sign, as in the English reading.
    ("hausa", "Ina da ciwon kai."),
    ("hausa", "ciwon ciki"),
    ("hausa", "Ba na amai."),
    ("hausa", "na yi fitsari"),
    ("hausa", "kafata ta kumbura"),          # swollen, and not her face or hands
    ("twi", "ti yɛ me ya"),
    ("twi", "me tirimu yɛ me ya pa"),        # "pa" is "good", not "very much"
    ("ewe", "Ta le veyem."),
    # Sentences with no sign in them, as the recogniser wrote them.
    ("hausa", "ina jin daɗi a yau"),
    ("hausa", "naburi da kirana"),
    ("hausa", "sana so in tabaya lokacin ziyarar tatta daba"),
    ("twi", "me ho yɛ me dennɛ"),
    ("twi", "medaase sɛ wofrɛ me"),
    ("twi", "mepɛ sɛ mebisa berɛ a mensrahwɛ a edi hɔ no bɛyɛ"),
    ("twi", "menne me tiri mu"),
    ("ewe", "neye dzidzi egbe"),
    ("kusaal", "bɔɔd ye m buosidi m saŋa kanɛ ka m na lɛb la"),
    ("dagbani", "ni n boŋɔ n nyɛla balli n ma"),
    # What the recogniser made of the listed words when the machine voice
    # said them and it did not get them. Nothing is guessed from these.
    ("dagbani", "a doɣari kanboŋ ni n mala"),
    ("dagbani", "n malihim"),
    ("dagbani", "n ma chiiba"),
    ("kusaal", "zie"),
    ("kusaal", "mɔr ziin nɛ dua la ni"),
    ("hausa", "rina da gazabi kuma fuskata da hannuna sun kun ba"),
    ("hausa", "bazai iyanin fashi da kyau ba"),
    ("hausa", "tana ma sosai"),
    ("twi", "ɔwɔkyedi"),
    ("ewe", "neƒle ɖiɖi"),
]


@pytest.mark.parametrize("language,said", NOT_FOUND)
def test_what_is_denied_or_only_looks_like_it_is_not_found(language, said):
    assert her_words.find_signs(said, language) == [], (
        said, her_words.find_signs(said, language))


def test_a_denial_ends_where_her_next_statement_begins():
    """Every word here is one the service itself used. "I do not have a
    headache but I am bleeding" is bleeding."""
    assert [s["code"] for s in her_words.find_signs(
        "ba ni da ciwon kai amma ina zubar da jini", "hausa")] == ["bleeding"]
    assert [s["code"] for s in her_words.find_signs(
        "babu zazzabi kuma ina zubar da jini", "hausa")] == ["bleeding"]
    assert [s["code"] for s in her_words.find_signs(
        "ɛnyɛ atiridii na mogya", "twi")] == ["bleeding"]
    # A denial reaches one word and no further, with or without a word that
    # begins a new statement: "not" said earlier is about something else.
    assert [s["code"] for s in her_words.find_signs(
        "Ba ni da zazzabi. Ina zubar da jini.", "hausa")] == ["bleeding"]
    assert [s["code"] for s in her_words.find_signs(
        "ba ni da zazzabi zubar da jini", "hausa")] == ["bleeding"]
    assert [s["code"] for s in her_words.find_signs(
        "ɛnyɛ me ho yɛ mogya", "twi")] == ["bleeding"]
    # And a bare "ba" is not a denial: it is part of how the recogniser
    # writes "zubar da jini".
    (sign,) = her_words.find_signs("zu ba da jini", "hausa")
    assert (sign["code"], sign["word"]) == ("bleeding", "zubar da jini")


def test_a_denied_phrase_takes_the_words_inside_it_with_it():
    """The recogniser wrote "she is not bleeding" as "ba ta zu ba da jini".
    The denial is one word from the phrase and four from "jini"; it is not
    then read as a mention of blood, which would have been a false alarm on
    the very sentence that denies it."""
    assert her_words.find_signs("ba ta zu ba da jini", "hausa") == []
    assert her_words.find_signs("ba na zubar da jini", "hausa") == []
    # Only the words inside what was denied. Said again without the "not",
    # it is found: two of the service's own sentences, one after the other.
    (sign,) = her_words.find_signs(
        "Ba na zubar da jini. Ina zubar da jini.", "hausa")
    assert (sign["code"], sign["matched"]) == ("bleeding", "zubar da jini")


def test_the_word_that_matched_is_given_with_what_it_means():
    (sign,) = her_words.find_signs("tana zu ba da jini", "hausa")
    assert sign == {
        "code": "bleeding", "label": RED_SIGNS["bleeding"], "severity": "red",
        "matched": "zu ba da jini", "word": "zubar da jini",
        "means": "bleeding (shedding blood)"}
    (sign,) = her_words.find_signs("suna da zazabi", "hausa")
    assert (sign["matched"], sign["word"], sign["means"]) == (
        "zazabi", "zazzabi", "fever")


def test_what_each_language_can_be_read_for():
    """A sign that is not here cannot be found in her own words, however
    clearly she says it. Short on purpose: see not_included in the file."""
    assert her_words.covered("hausa") == [
        "bleeding", "severe_headache", "reduced_fetal_movement",
        "water_broken", "severe_abdominal_pain", "difficulty_breathing",
        "fever", "swelling", "severe_vomiting", "painful_urination"]
    assert her_words.covered("twi") == [
        "bleeding", "severe_headache", "water_broken", "fever"]
    assert her_words.covered("ewe") == [
        "bleeding", "severe_headache", "reduced_fetal_movement",
        "water_broken"]
    assert her_words.covered("dagbani") == [
        "bleeding", "severe_headache", "fever"]
    assert her_words.covered("kusaal") == ["bleeding"]
    for language in LANGUAGES:
        assert her_words.words(language)["denials_read"] is True
        assert her_words.reviewed(language) is False
    assert her_words.covered("english") == []
