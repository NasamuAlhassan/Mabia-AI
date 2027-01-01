"""Reading danger signs out of what a woman said.

find_signs is the one place where her own words become something the risk
engine has a name for, so every rule in it is pinned here from both sides: the
ways a woman might say it, and the sentences that only look like it. A phrase
in the second list matters as much as one in the first -- a worker who is sent
"bleeding" for every mention of a blood test stops opening the alerts.

Nothing here touches the network or the database. The function is pure.
"""
import pytest

from app.engines.risk import AMBER_SIGNS, RED_SIGNS
from app.understanding import (RULES, RULES_VERSION, find_signs, normalise,
                               reason_codes, red_signs)


def codes(text):
    return [sign["code"] for sign in find_signs(text)]


# ----------------------------------------------------- said, and to be found


SAID = [
    # Wordings the evaluation's own source sentences use.
    ("It is hard for me to breathe.", "difficulty_breathing"),
    ("I fell down and I did not know where I was.", "unconscious"),
    # bleeding
    ("I am bleeding.", "bleeding"),
    ("I'm bleeding from the birth canal", "bleeding"),
    ("Blood is coming out of me", "bleeding"),
    ("There is blood coming from my private part", "bleeding"),
    ("I saw blood this morning when I woke up", "bleeding"),
    ("I have been losing blood since last night", "bleeding"),
    ("The bleeding will not stop", "bleeding"),
    ("I bled a lot in the night", "bleeding"),
    ("blood is flowing down my legs", "bleeding"),
    ("I noticed some blood on my cloth", "bleeding"),
    ("No I am bleeding", "bleeding"),
    ("No, I am bleeding.", "bleeding"),
    ("I do not know why I am bleeding", "bleeding"),
    ("I am not well and I am bleeding", "bleeding"),
    ("The bleeding has not stopped", "bleeding"),
    ("I am still bleeding, it hasn't stopped since yesterday", "bleeding"),
    # severe headache or blurred vision
    ("I have a very bad headache", "severe_headache"),
    ("My head hurts so much", "severe_headache"),
    ("my head is aching seriously", "severe_headache"),
    ("I have had a headache for three days", "severe_headache"),
    ("The headache will not go away", "severe_headache"),
    ("I have a severe pain in my head", "severe_headache"),
    ("My vision is blurred", "severe_headache"),
    ("I cannot see well", "severe_headache"),
    ("My eyes are blurry and I see spots", "severe_headache"),
    ("Everything I see is cloudy", "severe_headache"),
    ("I am seeing double", "severe_headache"),
    # convulsions
    ("I had a fit this morning", "convulsions"),
    ("I have been having convulsions", "convulsions"),
    ("I had a seizure last night", "convulsions"),
    ("My whole body was shaking and I fell down", "convulsions"),
    ("I fell down and started shaking", "convulsions"),
    ("I was shaking uncontrollably", "convulsions"),
    ("She says I had fits while I slept", "convulsions"),
    # fever
    ("I have a fever", "fever"),
    ("My body is very hot", "fever"),
    ("I feel feverish and weak", "fever"),
    ("My temperature is high", "fever"),
    ("I have had a high temperature since yesterday", "fever"),
    ("my body is burning", "fever"),
    # the baby moving less
    ("The baby is not moving", "reduced_fetal_movement"),
    ("My baby has stopped moving", "reduced_fetal_movement"),
    ("The baby is moving much less than before", "reduced_fetal_movement"),
    ("I cannot feel the baby", "reduced_fetal_movement"),
    ("I have not felt the baby kick since yesterday", "reduced_fetal_movement"),
    ("The child in my womb no longer moves", "reduced_fetal_movement"),
    ("My baby's movements have reduced", "reduced_fetal_movement"),
    ("the baby hardly moves now", "reduced_fetal_movement"),
    ("The baby has been very quiet today", "reduced_fetal_movement"),
    ("I don't feel any movement", "reduced_fetal_movement"),
    ("the child is not playing in my stomach", "reduced_fetal_movement"),
    # waters broken
    ("My water has broken", "water_broken"),
    ("My waters broke but there is no pain", "water_broken"),
    ("Water is leaking from my private part", "water_broken"),
    ("Fluid is coming out from between my legs", "water_broken"),
    # severe abdominal pain
    ("I have severe pain in my stomach", "severe_abdominal_pain"),
    ("My stomach hurts so much", "severe_abdominal_pain"),
    ("My belly is paining me badly", "severe_abdominal_pain"),
    ("I have a terrible stomach ache", "severe_abdominal_pain"),
    ("The pain in my lower abdomen will not stop", "severe_abdominal_pain"),
    ("my stomach has been hurting all night", "severe_abdominal_pain"),
    # difficulty breathing
    ("I cannot breathe well", "difficulty_breathing"),
    ("I am short of breath", "difficulty_breathing"),
    ("It is hard to breathe", "difficulty_breathing"),
    ("My breathing is very difficult", "difficulty_breathing"),
    ("I have trouble breathing when I lie down", "difficulty_breathing"),
    # loss of consciousness
    ("I fainted this morning", "unconscious"),
    ("I collapsed in the market", "unconscious"),
    ("I passed out yesterday", "unconscious"),
    ("I lost consciousness", "unconscious"),
    # swelling of face and hands
    ("My face and hands are swollen", "swelling"),
    ("My face is swelling", "swelling"),
    ("I have swelling in my hands", "swelling"),
    ("my whole body is swollen", "swelling"),
    # persistent vomiting
    ("I keep vomiting", "severe_vomiting"),
    ("I vomit everything I eat", "severe_vomiting"),
    ("I have been vomiting all day", "severe_vomiting"),
    ("I cannot stop vomiting", "severe_vomiting"),
    ("I throw up many times a day", "severe_vomiting"),
    # painful urination
    ("It hurts when I urinate", "painful_urination"),
    ("I feel pain when passing urine", "painful_urination"),
    ("My urine burns", "painful_urination"),
    ("There is a burning when I pee", "painful_urination"),
]


@pytest.mark.parametrize("text,code", SAID)
def test_what_she_said_is_found(text, code):
    found = find_signs(text)
    assert code in [sign["code"] for sign in found], (text, found)


# ------------------------------------------- near misses, which must not be


NOT_SAID = [
    # taken back
    "No bleeding.",
    "I am not bleeding.",
    "I'm not bleeding",
    "There is no bleeding at all",
    "The bleeding has stopped.",
    "The bleeding stopped yesterday",
    "I have stopped bleeding",
    "I have not seen any blood",
    "I have no fever",
    "I do not have a fever",
    "No fever, bleeding or headache",
    "I don't have fever or bleeding",
    "The fever is gone",
    "the fever has gone away now",
    "I never had convulsions",
    "I have not fainted",
    "no headache and no fever",
    "My head does not hurt",
    "I can breathe well, no problem with breathing",
    "without any bleeding",
    "I am free of fever now",
    # only looks like it
    "My blood pressure was checked at the clinic",
    "They took a blood test last week",
    "My brother will give blood if it is needed",
    "I have found a blood donor",
    "I have a nose bleed sometimes",
    "I took my yellow fever card to the clinic",
    "The weather is very hot today",
    "I drank hot water this morning",
    "I broke the water pot this morning",
    "The water pipe burst in our compound",
    "I drink a lot of water",
    "I am fit and well",
    "The dress does not fit me any more",
    "I have a headache",                      # no word for how bad
    "I have a slight headache",
    "My head hurts a little",
    "The headache is not too bad",
    "I have a headache and I am very tired",  # the "very" is about something else
    "My stomach is big now",
    "I have a small stomach ache",
    "I am hungry and my stomach is empty",
    "I vomited once this morning",            # once is not persistent
    "I feel like vomiting",
    "I urinate often at night",
    "My feet are swollen",                    # feet alone is not the sign
    "I feel a bit dizzy",
    "I am breathing well",
    "I can see well",
    "I am tired and I want to sleep",
    # the baby is fine
    "The baby is moving well",
    "The baby is kicking a lot",
    "The baby has not stopped moving",
    "The baby never stops kicking",
    "The baby is still moving",
    "I can feel the baby moving",
    # somebody else, some other time, or only supposed
    "My husband has a very bad headache",
    "My sister is bleeding",
    "My mother fainted last year",
    "In my last pregnancy I bled a lot",
    "If I start bleeding I will call you",
    "The nurse told me to watch out for fever",
    "What should I do in case of bleeding",
    # nothing to do with any of it
    "Thank you for calling me",
    "I am fine, everything is well",
    "I need money for transport to the clinic",
    "When is my next visit",
    "I have taken my iron tablets every day",
    "",
    "   ",
]


@pytest.mark.parametrize("text", NOT_SAID)
def test_what_only_looks_like_it_is_not_found(text):
    assert find_signs(text) == [], (text, find_signs(text))


# ------------------------------------------------------- more than one thing


def test_two_signs_in_one_message_are_both_found_emergencies_first():
    found = find_signs("I have a fever and I am bleeding. My head hurts badly.")
    assert [sign["code"] for sign in found] == [
        "bleeding", "severe_headache", "fever"]
    assert [sign["severity"] for sign in found] == ["red", "red", "amber"]


def test_a_denial_reaches_only_as_far_as_its_own_part_of_the_sentence():
    assert codes("I have no fever but I am bleeding") == ["bleeding"]
    assert codes("I am not bleeding but I have a fever") == ["fever"]
    assert codes("I am not feeling well I have a fever") == ["fever"]
    assert codes("I did not sleep, I was bleeding all night") == ["bleeding"]
    assert codes("The bleeding has stopped but now the baby is not "
                 "moving") == ["reduced_fetal_movement"]


def test_another_time_does_not_hide_what_is_happening_now():
    assert codes("In my last pregnancy I bled, and now I am bleeding "
                 "again") == ["bleeding"]


def test_somebody_else_does_not_hide_what_is_hers():
    assert codes("My husband says I am bleeding") == ["bleeding"]
    assert codes("My sister is well but I have a fever") == ["fever"]


def test_each_match_carries_the_words_that_matched_and_the_engines_label():
    found = find_signs("Since yesterday blood is coming out, "
                       "and my head hurts so much.")
    by_code = {sign["code"]: sign for sign in found}
    assert by_code["bleeding"]["matched"] == "blood is coming"
    assert by_code["bleeding"]["label"] == RED_SIGNS["bleeding"]
    assert "head hurts so much" in by_code["severe_headache"]["matched"]
    assert set(found[0]) == {"code", "label", "severity", "matched"}


def test_the_codes_are_the_engines_own_and_nothing_else():
    known = set(RED_SIGNS) | set(AMBER_SIGNS)
    assert {rule.code for rule in RULES} <= known
    # The five the keypad asks about are all readable from speech.
    from app.prompts import DANGER_QUESTIONS
    assert {key for key, _ in DANGER_QUESTIONS} <= {rule.code for rule in RULES}
    # Every sign said above is one the engine would act on.
    assert {code for _, code in SAID} <= known


def test_the_helpers_turn_findings_into_what_the_engine_takes():
    found = find_signs("I am bleeding and I have a fever")
    assert red_signs(found) == ["bleeding"]
    assert reason_codes(found) == ["sign.bleeding", "sign.fever"]
    assert red_signs(find_signs("I have a fever")) == []


def test_how_it_is_written_does_not_matter():
    for text in ("I AM BLEEDING", "i am bleeding", "I\u2019m bleeding!",
                 "  I am   bleeding  ", "I am bleeding\n"):
        assert codes(text) == ["bleeding"], text
    assert normalise("I can't, I won't; she DOESN'T") == \
        "i can not, i will not; she does not"


def test_it_is_pure_and_takes_anything():
    text = "I am bleeding"
    assert find_signs(text) == find_signs(text)
    assert find_signs(None) == []
    assert find_signs("\u00e9\u025b\u0254 1234 !!!") == []
    assert RULES_VERSION


def test_there_are_enough_phrases_to_mean_something():
    assert len(SAID) >= 60 and len(NOT_SAID) >= 40
    # Every rule is exercised from the positive side.
    assert {code for _, code in SAID} == {rule.code for rule in RULES}
