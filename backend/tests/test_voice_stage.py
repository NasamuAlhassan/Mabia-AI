"""She can speak: spoken answers and spoken messages on the demo stage.

Two routes, and the promises each one has to keep:

  * a spoken yes or no does exactly what the matching key does, and anything
    less than a plain yes or no does nothing at all;
  * a spoken message always reaches her health worker -- with a danger sign,
    without one, and when the recording could not be put into words -- and a
    machine's reading of it never sends anything to her family or a driver;
  * a danger sign is looked for in her own words as well as in the English
    made of them, a sign found either way is named and says which way, and
    neither way sends anything a health worker has not confirmed.

Nothing here touches the network. The language service is stood in for by a
small table of what it "hears" and what it "translates".
"""
import datetime as dt
import json
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "voice.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import events as ev  # noqa: E402
from app import her_words  # noqa: E402
from app import settings_store as store  # noqa: E402
from app import voice_reports  # noqa: E402
from app.api import simulator as simulator_api  # noqa: E402
from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.language import pipeline, samples, tekyerema  # noqa: E402
from app.language import wav as wav_reader  # noqa: E402
from app.main import app  # noqa: E402
from app.telephony import turns  # noqa: E402
from app.models import (CallSession, Dispatch, Emergency, Event, Message,  # noqa: E402
                        Patient, PatientState, User)
from tests.conftest import wav  # noqa: E402

CHO = "+233200000001"
SPACE = "https://space.test"


@pytest.fixture(scope="module")
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    from app.seed import seed
    seed(session)
    session.commit()
    app.dependency_overrides[get_db] = lambda: session
    yield session
    app.dependency_overrides.clear()
    session.close()


@pytest.fixture(scope="module")
def client(db):
    return TestClient(app)


@pytest.fixture(scope="module")
def auth(client):
    r = client.post("/api/auth/login", json={"phone": CHO, "pin": "1234"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


class Service:
    """The language service, answering from a table.

    `heard` is what the recogniser writes, `english` what the translator
    makes of it, `local` what it makes of English; each may be a string or a
    function of what was sent. An `..._error` makes that call fail.
    """

    def __init__(self):
        self.heard = "aane"
        self.english = "Yes"
        self.local = "Mogya refi me mu."
        self.clip = wav(32000)           # two seconds of "speech"
        self.hear_error = None
        self.english_error = None
        self.local_error = None
        self.speak_error = None
        self.calls = []

    def _answer(self, value, *args):
        return value(*args) if callable(value) else value

    def asr(self, audio, language, timeout=None):
        self.calls.append(("asr", language, audio))
        if self.hear_error:
            return tekyerema.LanguageResult(False, provider="tekyerema",
                                            error=self.hear_error)
        return tekyerema.LanguageResult(
            True, text=self._answer(self.heard, audio, language),
            provider="tekyerema")

    def to_english(self, text, language, timeout=None):
        self.calls.append(("to_english", language, text))
        if self.english_error:
            return tekyerema.LanguageResult(False, provider="tekyerema",
                                            error=self.english_error)
        return tekyerema.LanguageResult(
            True, text=self._answer(self.english, text, language),
            provider="tekyerema")

    def translate(self, text, language, timeout=None):
        self.calls.append(("translate", language, text))
        if self.local_error:
            return tekyerema.LanguageResult(False, provider="tekyerema",
                                            error=self.local_error)
        return tekyerema.LanguageResult(
            True, text=self._answer(self.local, text, language),
            provider="tekyerema")

    def synthesise(self, text, language, timeout=None):
        self.calls.append(("synthesise", language, text))
        if self.speak_error:
            return tekyerema.LanguageResult(False, provider="tekyerema",
                                            error=self.speak_error)
        return tekyerema.LanguageResult(True, audio=self.clip,
                                        provider="tekyerema")

    def made(self, name):
        return [call for call in self.calls if call[0] == name]


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    """No language service unless a test stands one up, nothing reaches the
    network, and nobody has used up their tries."""
    for name in ("TEKYEREMA_URL", "GHANANLP_API_KEY", "ALLOW_UNREVIEWED_AUDIO",
                 "DEMO_MODE", "PUBLIC_DEMO", "RENDER",
                 "TEKYEREMA_ENGLISH_VOICE", "TEKYEREMA_ENGLISH_HEARING"):
        monkeypatch.delenv(name, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached for the network")
    for name in ("post", "get", "stream"):
        monkeypatch.setattr(tekyerema.httpx, name, refuse)
    monkeypatch.setattr(simulator_api, "_VOICE_USES", {})


# The table her own words are read against in these tests. It is this
# file's own, so that a speaker correcting the table that ships cannot change
# what is expected here. Twi, because that is the language of the women these
# tests make: "mogya" is blood, as the language service itself has it, and
# "atiridii" stands in for a fever word.
WORDS = {
    "version": "stage-tests.1",
    "languages": {"twi": {
        "reviewed": False,
        "signs": {
            "bleeding": [{"word": "mogya", "means": "blood",
                          "from": "these tests"}],
            "fever": [{"word": "atiridii", "means": "fever",
                       "from": "these tests"}]},
        "negation": {"handled": False, "why": "these tests"},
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


@pytest.fixture
def service(monkeypatch):
    fake = Service()
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    for name in ("asr", "to_english", "translate", "synthesise"):
        monkeypatch.setattr(tekyerema, name, getattr(fake, name))
    return fake


_NUMBER = iter(range(100, 999))


def _woman(db, language="twi", **more):
    """A woman of this worker's own, made for one test.

    Made here and not taken from the seeded caseload by name: the seed is the
    demo's story and changes with it.
    """
    cho = db.query(User).filter(User.phone == CHO).one()
    number = next(_NUMBER)
    fields = dict(
        name="Test Woman {}".format(number),
        phone="+233244000{}".format(number), language=language,
        community="Kpale", consent=True, consent_at=dt.datetime.utcnow(),
        lmp=dt.date.today() - dt.timedelta(weeks=28),
        minutes_to_facility=20, assigned_cho_id=cho.id,
        facility_id=cho.facility_id, status="active")
    fields.update(more)
    woman = Patient(**fields)
    db.add(woman)
    db.commit()
    return woman


def _call(client, auth, woman):
    r = client.post("/api/simulator/call", headers=auth,
                    json={"patient_id": woman.id})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def _press(client, auth, session_id, digit=None):
    r = client.post("/api/simulator/press", headers=auth,
                    json={"session_id": session_id, "digit": digit})
    assert r.status_code == 200, r.text
    return r.json()


def _say(client, auth, session_id, audio=None, **form):
    files = {"file": ("answer.wav", audio if audio is not None else wav(16000),
                      "audio/wav")} if "sample" not in form else None
    return client.post("/api/simulator/say", headers=auth,
                       data={"session_id": session_id, **form}, files=files)


def _report(client, auth, woman, audio=None, **form):
    files = {"file": ("message.wav",
                      audio if audio is not None else wav(64000),
                      "audio/wav")} if "sample" not in form else None
    return client.post("/api/simulator/voice-report", headers=auth,
                       data={"patient_id": woman.id, **form}, files=files)


def _stage(client, auth, woman):
    r = client.get("/api/simulator/stage", headers=auth,
                   params={"patient_id": woman.id})
    assert r.status_code == 200, r.text
    return r.json()


def _session(db, session_id):
    db.expire_all()
    return db.get(CallSession, session_id)


def _texts(db, woman, kind=None):
    query = db.query(Message).filter(Message.patient_id == woman.id)
    if kind:
        query = query.filter(Message.kind == kind)
    return [m.body for m in query.order_by(Message.created_at, Message.id)]


def _events(db, woman, kind):
    return (db.query(Event).filter(Event.patient_id == woman.id,
                                   Event.event_type == kind).all())


# =================================================== a spoken yes or no


def test_a_spoken_yes_does_exactly_what_key_1_does(client, db, auth, service):
    """Two women, the same call. One presses 1 at "is this a good time", the
    other says yes. Everything that comes back is the same, because from the
    decision on it is the same code."""
    pressed, spoke = _woman(db), _woman(db)
    by_key = _call(client, auth, pressed)
    by_voice = _call(client, auth, spoke)
    _press(client, auth, by_key)
    _press(client, auth, by_voice)

    service.heard, service.english = "ane", "I don't know."
    keyed = _press(client, auth, by_key, "1")
    r = _say(client, auth, by_voice)
    assert r.status_code == 200, r.text
    said = r.json()

    heard = said.pop("heard")
    assert said == keyed, "a spoken yes and key 1 must be indistinguishable"
    assert heard["understood"] == "yes"
    assert heard["text"] == "ane" and heard["english"] == "I don't know."
    assert heard["language"] == "twi" and heard["provider"] == "tekyerema"
    assert isinstance(heard["ms"], int)
    assert heard["sample"] is False and heard["audio_url"] is None
    assert heard["evidence"]["matched"] == ["ane"]

    a, b = _session(db, by_key), _session(db, by_voice)
    assert a.state == b.state == "danger"
    assert [e["prompt"] for e in b.transcript if "prompt" in e] == [
        "answered", "spoken", "consent"]
    consent = b.transcript[-1]
    assert consent["pressed"] == "1", "recorded as the key it stood for"
    note = next(e for e in b.transcript if e.get("prompt") == "spoken")
    assert note["pressed"] is None and note["understood"] == "yes"
    assert note["text"] == "ane"

    # The recogniser was sent her recording in her language, and the words
    # were put into English for the second opinion.
    assert [(c[0], c[1]) for c in service.calls] == [
        ("asr", "twi"), ("to_english", "twi")]


def test_a_spoken_no_to_a_danger_sign_is_a_denial_and_a_yes_is_a_report(
        client, db, auth, service):
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    _press(client, auth, session_id, "1")
    first, second = _session(db, session_id).answers["asked_signs"][:2]

    service.heard, service.english = "daabi", "No"
    r = _say(client, auth, session_id)
    assert r.status_code == 200 and r.json()["heard"]["understood"] == "no"
    assert _session(db, session_id).answers["danger"] == {first: False}

    service.heard, service.english = "aane", "Yes"
    r = _say(client, auth, session_id)
    assert r.json()["heard"]["understood"] == "yes"
    assert _session(db, session_id).answers["danger"] == {first: False,
                                                         second: True}


@pytest.mark.parametrize("heard,english", [
    ("me ho ye", "I am fine."),         # words, but not an answer
    ("aane daabi", "Yes, no"),          # both
    ("", ""),                           # the recogniser heard nothing
])
def test_not_understood_moves_nothing_and_is_not_an_error(
        client, db, auth, service, heard, english):
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    asked = _press(client, auth, session_id, "1")
    before = _session(db, session_id)
    state, answers, cursor = before.state, dict(before.answers), before.cursor

    service.heard, service.english = heard, english
    r = _say(client, auth, session_id)
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["heard"]["understood"] is None
    assert body["turn"] == asked["turn"], "the same question comes back"
    assert body["xml"] == asked["xml"]
    assert body["ended"] is False
    after = _session(db, session_id)
    assert (after.state, after.answers, after.cursor) == (state, answers, cursor)
    assert not [e for e in after.transcript
                if str(e.get("prompt", "")).startswith("danger_")], (
        "nothing was recorded as her answer")
    note = after.transcript[-1]
    assert note["prompt"] == "spoken" and note["understood"] is None

    # The keypad still works, straight after.
    moved = _press(client, auth, session_id, "2")
    assert moved["turn"] != asked["turn"]


def test_a_translation_that_reads_as_no_is_not_taken_as_her_answer(
        client, db, auth, service):
    """What the live service really did with the Hausa for yes: its
    recogniser wrote "na'am" as "na'a" and its translator read that as "No".
    Acting on it would have recorded a woman's yes as a denial."""
    woman = _woman(db, language="hausa")
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    _press(client, auth, session_id, "1")

    service.heard, service.english = "na'a", "No"
    body = _say(client, auth, session_id).json()
    assert body["heard"]["understood"] is None
    assert body["heard"]["evidence"]["translation"] == "no"
    assert "danger" not in _session(db, session_id).answers


def test_a_failed_translation_leaves_her_own_words_to_decide(
        client, db, auth, service):
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    service.heard = "daabi"
    service.english_error = "Tekyerema could not finish translate: boom"

    r = _say(client, auth, session_id)
    assert r.status_code == 200, r.text
    heard = r.json()["heard"]
    assert heard["understood"] == "no" and heard["english"] is None
    assert "translate" in heard["error"]
    assert _session(db, session_id).outcome == "rescheduled"


@pytest.mark.parametrize("error,status", [
    (tekyerema.UNAVAILABLE + ": ConnectError reaching the Space", 503),
    (tekyerema.BUSY_MESSAGE, 503),
    ("Tekyerema could not finish asr_b64: out of memory", 502),
])
def test_a_language_service_that_cannot_be_reached_is_an_error_not_an_answer(
        client, db, auth, service, error, status):
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    asked = _press(client, auth, session_id)
    service.hear_error = error

    r = _say(client, auth, session_id)
    assert r.status_code == status, r.text
    assert r.json()["detail"] == error
    after = _session(db, session_id)
    assert after.state == "greet" and after.ended_at is None
    assert not [e for e in after.transcript if e.get("prompt") == "spoken"]
    assert _press(client, auth, session_id, "1")["turn"] != asked["turn"]


def test_only_a_yes_or_no_question_can_be_answered_aloud(client, db, auth,
                                                         service):
    woman = _woman(db)
    session_id = _call(client, auth, woman)

    # Still ringing: there is no question yet.
    r = _say(client, auth, session_id)
    assert r.status_code == 409 and "ringing" in r.json()["detail"]

    # Ended.
    _press(client, auth, session_id)
    _press(client, auth, session_id, "2")
    r = _say(client, auth, session_id)
    assert r.status_code == 409 and "ended" in r.json()["detail"]

    # The hotline's first question is a menu of three.
    r = client.post("/api/simulator/flash", headers=auth,
                    json={"patient_id": woman.id})
    assert r.status_code == 200, r.text
    hotline = r.json()["session_id"]
    menu = _press(client, auth, hotline)
    assert menu["turn"]["speakable"] is False
    r = _say(client, auth, hotline)
    assert r.status_code == 409
    assert "not a yes or no question" in r.json()["detail"]
    # Once she has said it is an emergency, the danger questions are.
    assert _press(client, auth, hotline, "1")["turn"]["speakable"] is True

    assert not service.calls, "nothing was sent to the service for any of it"
    r = _say(client, auth, "no-such-call")
    assert r.status_code == 404


def test_the_turn_says_whether_it_can_be_answered_aloud(client, db, auth,
                                                        monkeypatch):
    woman, other = _woman(db), _woman(db, language="frafra")
    session_id = _call(client, auth, woman)
    unheard = _call(client, auth, other)

    # No language service: no Speak key, anywhere.
    assert _press(client, auth, session_id)["turn"]["speakable"] is False

    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    stage = _stage(client, auth, woman)
    turn = next(p for p in stage["phones"] if p["slot"] == "mother")["call"]["turn"]
    assert turn["speakable"] is True
    assert turn["expects"] == "digit", "and the keypad is still there"

    # A language the service has no recogniser for.
    assert _press(client, auth, unheard)["turn"]["speakable"] is False
    r = _say(client, auth, unheard)
    assert r.status_code == 409 and "Frafra" in r.json()["detail"]

    # A turn that only tells her something takes no answer of either kind.
    goodbye = _press(client, auth, session_id, "2")
    assert goodbye["turn"]["speakable"] is False
    assert goodbye["turn"]["expects"] == "none"


def test_speech_is_refused_unless_the_phones_are_the_ones_on_screen(
        client, db, auth, service):
    """The privacy rule. With a real provider selected the "phone" is a real
    woman's, and nothing she says is sent to a hosted recogniser."""
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    before = len(_events(db, woman, ev.VOICE_REPORT))

    store.set_value(db, "telephony_provider", store.AFRICASTALKING)
    db.commit()
    try:
        for r in (_say(client, auth, session_id), _report(client, auth, woman),
                  _say(client, auth, session_id, sample="yes"),
                  _report(client, auth, woman, sample="feeling_well")):
            assert r.status_code == 409, r.text
            assert "demo stage only" in r.json()["detail"]
            assert "real call" in r.json()["detail"]
    finally:
        store.set_value(db, "telephony_provider", store.SIMULATOR)
        db.commit()

    assert not service.calls, "her voice went nowhere"
    assert len(_events(db, woman, ev.VOICE_REPORT)) == before
    assert not list(voice_reports.folder().glob("*.wav")) or all(
        db.get(Event, path.stem) is not None
        for path in voice_reports.folder().glob("*.wav"))


def test_only_a_short_wav_is_accepted(client, db, auth, service):
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)

    webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 4000
    for send in (lambda audio: _say(client, auth, session_id, audio),
                 lambda audio: _report(client, auth, woman, audio)):
        r = send(webm)
        assert r.status_code == 400 and "WAV" in r.json()["detail"]
        r = send(b"")
        assert r.status_code == 400
        # 8000 Hz, 16-bit: 16000 bytes a second.
        r = send(wav(16000 * 40))
        assert r.status_code == 400 and "seconds" in r.json()["detail"]

    # Ten seconds is the ceiling for an answer and well inside a message's.
    assert _say(client, auth, session_id, wav(16000 * 12)).status_code == 400
    assert _report(client, auth, woman, wav(16000 * 12)).status_code == 200

    # Neither, and both.
    r = client.post("/api/simulator/say", headers=auth,
                    data={"session_id": session_id})
    assert r.status_code == 400
    r = client.post("/api/simulator/say", headers=auth,
                    data={"session_id": session_id, "sample": "yes"},
                    files={"file": ("a.wav", wav(16000), "audio/wav")})
    assert r.status_code == 400
    assert _say(client, auth, session_id, sample="maybe").status_code == 400

    assert len(service.made("asr")) == 1, "only the one good message was sent"


def test_speech_needs_a_sign_in(client, db):
    assert client.post("/api/simulator/say",
                       data={"session_id": "x"}).status_code in (401, 403)
    assert client.post("/api/simulator/voice-report",
                       data={"patient_id": "x"}).status_code in (401, 403)
    assert client.get("/api/simulator/voice-samples").status_code in (401, 403)
    assert client.get(
        "/api/simulator/samples/twi/yes").status_code in (401, 403)
    assert client.get("/api/voice-reports/0123456789/audio"
                      ).status_code in (401, 403)


def test_there_is_a_limit_on_how_often(client, db, auth, service, monkeypatch):
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    monkeypatch.setattr(simulator_api, "SAY_PER_WINDOW", 2)
    monkeypatch.setattr(simulator_api, "REPORTS_PER_WINDOW", 1)
    service.heard, service.english = "me ho ye", "I am fine."

    assert _say(client, auth, session_id).status_code == 200
    assert _say(client, auth, session_id).status_code == 200
    r = _say(client, auth, session_id)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    assert "keypad" in r.json()["detail"]

    assert _report(client, auth, woman).status_code == 200
    r = _report(client, auth, woman, sample="feeling_well")
    assert r.status_code == 429
    assert len(service.made("asr")) == 3, "a refused try costs the service nothing"

    # A recording that is refused for what it is does not use up a try.
    monkeypatch.setattr(simulator_api, "_VOICE_USES", {})
    monkeypatch.setattr(simulator_api, "SAY_PER_WINDOW", 1)
    assert _say(client, auth, session_id, b"not a wav").status_code == 400
    assert _say(client, auth, session_id).status_code == 200


# =================================================== sample answers


def test_a_sample_answer_goes_the_whole_way_round(client, db, auth, service):
    """For a hall with no microphone. The word comes from the platform's own
    table, the machine voice says it, and that clip takes the very path a
    recording takes: nothing is short-circuited."""
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    service.heard, service.english = "ane", "I don't know."

    r = _say(client, auth, session_id, sample="yes")
    assert r.status_code == 200, r.text
    heard = r.json()["heard"]

    assert [(c[0], c[1], c[2]) for c in service.calls[:1]] == [
        ("synthesise", "twi", "Aane.")], "the table's own word, spoken"
    assert service.made("asr")[0][2] == service.clip, (
        "the recogniser was given the very clip the voice made")
    assert heard["sample"] is True and heard["said"] == "Aane."
    assert heard["understood"] == "yes" and heard["text"] == "ane"
    assert heard["audio_url"] == "/api/simulator/samples/twi/yes"
    assert _session(db, session_id).state == "danger"

    played = client.get(heard["audio_url"], headers=auth)
    assert played.status_code == 200
    assert played.content == service.clip
    assert played.headers["content-type"] == "audio/wav"

    # Kept: a second press does not wait for the voice again.
    service.heard, service.english = "daabi", "No"
    r = _say(client, auth, session_id, sample="no")
    assert r.json()["heard"]["understood"] == "no"
    r = _say(client, auth, session_id, sample="no")
    assert r.status_code == 200
    assert [c[2] for c in service.made("synthesise")] == ["Aane.", "Daabi."]
    assert pipeline.in_machine_folder(samples.clip_path("twi", "no"))


def test_a_sample_that_is_not_understood_says_so(client, db, auth, service):
    """The honest case. The service's recogniser does not hear its own
    voice's Dagbani "Iin" as written, and the stage shows that."""
    woman = _woman(db, language="dagbani")
    session_id = _call(client, auth, woman)
    asked = _press(client, auth, session_id)
    service.heard, service.english = "yila", "to be quiet"

    body = _say(client, auth, session_id, sample="yes").json()
    assert body["heard"]["said"] == "Iin."
    assert body["heard"]["text"] == "yila"
    assert body["heard"]["understood"] is None
    assert body["turn"] == asked["turn"]


def test_where_no_word_is_safe_there_is_no_sample(client, db, auth, service):
    # The Ewe yes is one letter to the recogniser, and is never acted on.
    woman = _woman(db, language="ewe")
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)
    r = _say(client, auth, session_id, sample="yes")
    assert r.status_code == 409 and "keypad" in r.json()["detail"]
    assert not service.calls

    service.speak_error = tekyerema.UNAVAILABLE + ": HTTP 503"
    r = _say(client, auth, session_id, sample="no")
    assert r.status_code == 503
    assert client.get("/api/simulator/samples/ewe/no",
                      headers=auth).status_code == 404
    assert client.get("/api/simulator/samples/ewe/..%2Fx",
                      headers=auth).status_code == 404


# =================================================== a spoken message


def test_a_red_sign_raises_an_emergency_that_waits_for_the_worker(
        client, db, auth, service):
    woman = _woman(db)
    recording = wav(16000 * 6)
    service.heard = "mogya refi me mu na me ti yɛ me ya paa"
    service.english = "I am bleeding and my head hurts so much."

    r = _report(client, auth, woman, recording)
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["heard"]["text"] == service.heard
    assert body["heard"]["english"] == service.english
    assert body["heard"]["language"] == "twi"
    assert body["heard"]["provider"] == "tekyerema"
    assert isinstance(body["heard"]["ms"], int)
    assert [(s["code"], s["severity"]) for s in body["signs"]] == [
        ("bleeding", "red"), ("severe_headache", "red")]
    assert body["signs"][0]["label"] == "Severe vaginal bleeding"
    # Found both ways: in her own words, which come first, and in the English.
    assert body["signs"][0] == {
        "code": "bleeding", "label": "Severe vaginal bleeding",
        "severity": "red", "matched": "mogya", "via": "her_words",
        "word": "mogya", "means": "blood", "english_matched": "bleeding"}
    # Found in the English only: this table has no word for a headache.
    assert body["signs"][1]["via"] == "english"
    assert body["signs"][1]["matched"] == "head hurts so much"
    assert body["signs"][1]["word"] is None
    assert body["status"] == "transcribed"
    assert body["audio_url"] == "/api/voice-reports/{}/audio".format(
        body["event_id"])
    assert body["heard"]["audio_url"] == body["audio_url"]

    # An emergency, through the same door as a keypad report, waiting.
    emergency = db.get(Emergency, body["emergency_id"])
    assert emergency.status == "pending_validation"
    assert emergency.source == "voice"
    assert emergency.reason_codes == ["sign.bleeding", "sign.severe_headache"]
    assert emergency.validated_at is None
    assert not db.query(Dispatch).filter(
        Dispatch.emergency_id == emergency.id).count(), "no driver is rung"

    # Her worker is told, and nobody else: not her family, not the facility.
    cho = db.query(User).filter(User.phone == CHO).one()
    sent = db.query(Message).filter(Message.patient_id == woman.id).all()
    assert [(m.kind, m.to_phone) for m in sent] == [("red_alert", cho.phone)]
    assert sent[0].body.startswith("RED: {}".format(woman.name))
    assert "Open Mabia to confirm" in sent[0].body

    # On her record as a message, and not as a clinical observation.
    (event,) = _events(db, woman, ev.VOICE_REPORT)
    assert event.event_id == body["event_id"]
    for field in ("heard", "english", "language", "signs", "audio_url"):
        assert event.payload[field] == {
            "heard": service.heard, "english": service.english,
            "language": "twi", "signs": body["signs"],
            "audio_url": body["audio_url"]}[field]
    assert event.payload["emergency_id"] == emergency.id
    assert event.payload["words_version"] == "stage-tests.1"
    assert event.payload["rules_version"]
    assert event.payload["provider"] == "tekyerema"
    assert event.payload["source"] == "recording"
    assert event.payload["worker_notified"] is True
    assert event.actor_id == cho.id
    assert not _events(db, woman, ev.DANGER_SIGNS), (
        "a machine's reading is not written down as her danger signs")
    db.expire_all()
    state = db.get(PatientState, woman.id)
    assert state.risk_level == "red" and state.red_open is True

    # The recording: kept, served to her worker, and nowhere public.
    kept = voice_reports.audio_path(body["event_id"])
    assert kept.read_bytes() == recording
    assert pipeline.in_machine_folder(kept)
    played = client.get(body["audio_url"], headers=auth)
    assert played.status_code == 200 and played.content == recording
    assert played.headers["content-type"] == "audio/wav"
    assert client.get(body["audio_url"]).status_code in (401, 403)
    assert client.get("/audio/_machine/_voice_reports/{}.wav".format(
        body["event_id"])).status_code == 404

    # What the worker is shown before she confirms.
    (listed,) = [e for e in client.get("/api/emergencies", headers=auth).json()
                 if e["id"] == emergency.id]
    voice = listed["voice"]
    assert voice["heard"] == service.heard
    assert voice["english"] == service.english
    assert voice["language"] == "twi"
    assert [{k: s[k] for k in ("code", "label", "matched")}
            for s in voice["signs"]] == [
        {"code": "bleeding", "label": "Severe vaginal bleeding",
         "matched": "mogya"},
        {"code": "severe_headache",
         "label": listed["voice"]["signs"][1]["label"],
         "matched": "head hurts so much"}]
    assert [s["via"] for s in voice["signs"]] == ["her_words", "english"]
    assert voice["signs"] == body["signs"]
    assert voice["audio_url"] == body["audio_url"]
    assert voice["event_id"] == body["event_id"]
    assert listed["voice_reports"] == [voice]
    assert listed["source"] == "voice"

    stage = _stage(client, auth, woman)
    assert stage["emergency"]["voice"] == voice

    detail = client.get("/api/patients/" + woman.id, headers=auth).json()
    assert detail["emergencies"][0]["voice"] == voice
    assert detail["voice_reports"] == [voice]
    on_record = next(e for e in detail["events"] if e["type"] == "voice_report")
    assert on_record["payload"]["heard"] == service.heard
    assert on_record["payload"]["audio_url"] == body["audio_url"]

    # The story, in order: she spoke, then the emergency was raised.
    timeline = stage["timeline"]
    spoken = next(i for i in timeline if i["kind"] == "voice")
    raised = next(i for i in timeline if i["kind"] == "emergency")
    assert timeline.index(raised) < timeline.index(spoken), "newest first"
    assert spoken["slot"] == "mother"
    assert spoken["text"] == (
        '{} left a spoken message. She said: "{}". In English: "{}" '
        'Heard as: Severe vaginal bleeding, {}.'.format(
            woman.name.split()[0], service.heard, service.english,
            voice["signs"][1]["label"]))
    assert spoken["voice"]["kind"] == "message"
    assert spoken["voice"]["heard"] == service.heard
    assert spoken["voice"]["audio_url"] == body["audio_url"]
    assert "voice" not in raised, "only what she said aloud carries it"

    # Only now, when a person confirms, is anyone else told.
    r = client.post("/api/emergencies/{}/validate".format(emergency.id),
                    headers=auth)
    assert r.status_code == 200 and r.json()["status"] != "pending_validation"
    assert r.json()["voice"] == voice


def test_no_sign_is_still_a_message_and_her_worker_is_still_told(
        client, db, auth, service):
    woman = _woman(db)
    service.heard = "me ho yɛ nnɛ"
    service.english = "I am feeling well today. Thank you for calling me."

    body = _report(client, auth, woman).json()
    assert body["signs"] == [] and body["emergency_id"] is None
    assert body["status"] == "transcribed"
    assert body["worker_notified"] is True
    assert not db.query(Emergency).filter(
        Emergency.patient_id == woman.id).count()

    (text,) = _texts(db, woman, "alert")
    assert text.startswith("Mabia: {} left a spoken message.".format(woman.name))
    assert text == ("Mabia: {} left a spoken message. No danger sign was "
                    "recognised in it. Listen to it in Mabia. Call her: {}"
                    .format(woman.name, woman.phone))
    assert len(text) < 160, "one text message, not two"
    assert not _texts(db, woman, "red_alert")

    (event,) = _events(db, woman, ev.VOICE_REPORT)
    assert event.payload["signs"] == [] and event.payload["emergency_id"] is None

    spoken = next(i for i in _stage(client, auth, woman)["timeline"]
                  if i["kind"] == "voice")
    assert "Heard as: no danger sign." in spoken["text"]
    assert spoken["voice"]["signs"] == []
    detail = client.get("/api/patients/" + woman.id, headers=auth).json()
    assert [r["event_id"] for r in detail["voice_reports"]] == [body["event_id"]]
    assert detail["emergencies"] == []


def test_a_sign_she_denies_is_not_a_sign(client, db, auth, service):
    woman = _woman(db)
    service.english = "I am not bleeding. I want to ask when my next visit is."
    body = _report(client, auth, woman).json()
    assert body["signs"] == [] and body["emergency_id"] is None


def test_an_amber_sign_tells_her_worker_without_raising_an_emergency(
        client, db, auth, service):
    woman = _woman(db)
    service.english = "I have a fever since yesterday."

    body = _report(client, auth, woman).json()
    assert [(s["code"], s["severity"]) for s in body["signs"]] == [
        ("fever", "amber")]
    assert body["emergency_id"] is None
    (text,) = _texts(db, woman, "alert")
    assert "left a spoken message that mentions: Fever" in text
    assert not db.query(Emergency).filter(
        Emergency.patient_id == woman.id).count()


@pytest.mark.parametrize("error", [
    tekyerema.UNAVAILABLE + ": ReadTimeout reaching the Space",
    tekyerema.BUSY_MESSAGE,
    "Tekyerema could not finish asr_b64: out of memory",
])
def test_a_recording_that_cannot_be_transcribed_is_still_saved_and_delivered(
        client, db, auth, service, error):
    woman = _woman(db)
    recording = wav(16000 * 5)
    service.hear_error = error

    r = _report(client, auth, woman, recording)
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["status"] == "not_transcribed"
    assert body["heard"]["text"] is None and body["heard"]["english"] is None
    assert body["heard"]["error"] == error
    assert body["signs"] == [] and body["emergency_id"] is None
    assert body["worker_notified"] is True

    assert voice_reports.audio_path(body["event_id"]).read_bytes() == recording
    assert client.get(body["audio_url"], headers=auth).content == recording
    (text,) = _texts(db, woman, "alert")
    assert "left a spoken message that could not be transcribed" in text
    (event,) = _events(db, woman, ev.VOICE_REPORT)
    assert event.payload["status"] == "not_transcribed"
    assert event.payload["error"] == error

    spoken = next(i for i in _stage(client, auth, woman)["timeline"]
                  if i["kind"] == "voice")
    assert "could not be transcribed" in spoken["text"]
    assert spoken["voice"]["audio_url"] == body["audio_url"]


def test_words_that_cannot_be_translated_are_kept_and_delivered(
        client, db, auth, service):
    woman = _woman(db)
    service.heard = "me ho yɛ nnɛ"
    service.english_error = tekyerema.UNAVAILABLE + ": ReadTimeout"

    body = _report(client, auth, woman).json()
    assert body["status"] == "not_translated"
    assert body["heard"]["text"] == "me ho yɛ nnɛ"
    assert body["heard"]["english"] is None
    assert body["signs"] == [] and body["emergency_id"] is None
    (text,) = _texts(db, woman, "alert")
    assert "left a spoken message" in text
    spoken = next(i for i in _stage(client, auth, woman)["timeline"]
                  if i["kind"] == "voice")
    assert "could not be translated, so the recording went" in spoken["text"]


# =================================================== her own words


def test_a_sign_in_her_own_words_is_found_when_the_translation_loses_it(
        client, db, auth, service):
    """What the evaluation measured, and the reason her words are read at
    all. The recogniser wrote the word for blood; the translator made "My
    body is my blood and my throat is my pain" of it, in which the rules for
    English find nothing."""
    woman = _woman(db)
    service.heard = "me ho yɛ me mogya na me tirimu yɛ me ya pa"
    service.english = "My body is my blood and my throat is my pain."

    body = _report(client, auth, woman).json()
    assert body["signs"] == [{
        "code": "bleeding", "label": "Severe vaginal bleeding",
        "severity": "red", "matched": "mogya", "via": "her_words",
        "word": "mogya", "means": "blood", "english_matched": None}]
    assert body["status"] == "transcribed"
    assert body["heard"]["english"] == service.english, "still shown, as a gloss"

    # The same emergency a keypad answer or an English reading raises, and
    # it waits for the same person.
    emergency = db.get(Emergency, body["emergency_id"])
    assert emergency.status == "pending_validation"
    assert emergency.source == "voice"
    assert emergency.reason_codes == ["sign.bleeding"]
    assert emergency.validated_at is None
    assert not db.query(Dispatch).filter(
        Dispatch.emergency_id == emergency.id).count(), "no driver is rung"
    cho = db.query(User).filter(User.phone == CHO).one()
    sent = db.query(Message).filter(Message.patient_id == woman.id).all()
    assert [(m.kind, m.to_phone) for m in sent] == [("red_alert", cho.phone)], (
        "her worker is told, and nobody else")
    assert "Open Mabia to confirm" in sent[0].body
    assert not _events(db, woman, ev.DANGER_SIGNS), (
        "a machine's reading is not written down as her danger signs")

    (event,) = _events(db, woman, ev.VOICE_REPORT)
    assert event.payload["signs"] == body["signs"]
    assert event.payload["words_version"] == "stage-tests.1"

    # What the worker is shown before she confirms says which way it was
    # found, and which of her words did it.
    (listed,) = [e for e in client.get("/api/emergencies", headers=auth).json()
                 if e["id"] == emergency.id]
    assert listed["voice"]["signs"] == body["signs"]
    assert listed["voice"]["heard"] == service.heard
    assert listed["voice"]["english"] == service.english
    spoken = next(i for i in _stage(client, auth, woman)["timeline"]
                  if i["kind"] == "voice")
    assert spoken["text"].endswith("Heard as: Severe vaginal bleeding.")
    assert spoken["voice"]["signs"][0]["via"] == "her_words"

    # Only when a person confirms is anyone else told.
    r = client.post("/api/emergencies/{}/validate".format(emergency.id),
                    headers=auth)
    assert r.status_code == 200 and r.json()["status"] != "pending_validation"

    # And if she cancels it instead, nothing of it stays.
    other = _woman(db)
    again = _report(client, auth, other).json()
    r = client.post("/api/emergencies/{}/cancel".format(again["emergency_id"]),
                    headers=auth, json={"reason": "false_alarm"})
    assert r.status_code == 200, r.text
    assert [m.kind for m in db.query(Message).filter(
        Message.patient_id == other.id).all()] == ["red_alert"]
    assert not db.query(Dispatch).filter(
        Dispatch.emergency_id == again["emergency_id"]).count()
    db.expire_all()
    assert db.get(PatientState, other.id).red_open is False


def test_her_own_words_are_read_even_when_they_cannot_be_translated(
        client, db, auth, service):
    woman = _woman(db)
    service.heard = "mogya refi me mu"
    service.english_error = tekyerema.UNAVAILABLE + ": ReadTimeout"

    body = _report(client, auth, woman).json()
    assert body["status"] == "not_translated"
    assert body["heard"]["english"] is None
    assert [(s["code"], s["via"], s["matched"]) for s in body["signs"]] == [
        ("bleeding", "her_words", "mogya")]
    emergency = db.get(Emergency, body["emergency_id"])
    assert emergency.status == "pending_validation"
    assert emergency.reason_codes == ["sign.bleeding"]
    assert not db.query(Dispatch).filter(
        Dispatch.emergency_id == emergency.id).count()
    assert len(_texts(db, woman, "red_alert")) == 1
    spoken = next(i for i in _stage(client, auth, woman)["timeline"]
                  if i["kind"] == "voice")
    assert spoken["text"].endswith(
        "It could not be translated. Heard in her own words as: Severe "
        "vaginal bleeding. The recording went to her health worker to "
        "listen to.")


def test_a_danger_word_she_denies_raises_nothing_and_is_shown_to_her_worker(
        client, db, auth, service, tmp_path, monkeypatch):
    """"Ɛnyɛ" is an ordinary Twi word. Read as "not" it takes the blood away,
    and if that is wrong nobody would ever know. So it is written down."""
    # This file's table reads no denials. This test needs one that does.
    table = json.loads(json.dumps(WORDS))
    table["languages"]["twi"]["negation"] = {
        "before": [{"word": "ɛnyɛ", "from": "this test"}], "reach": 1,
        "from": "this test"}
    path = tmp_path / "denials.json"
    path.write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(her_words, "WORDS_FILE", path)
    her_words.reload()

    woman = _woman(db)
    service.heard = "ɛnyɛ me mogya na ɛbɔ me"
    service.english = "It is not my blood that is beating me."

    body = _report(client, auth, woman).json()
    assert body["signs"] == []
    assert body["emergency_id"] is None
    assert not db.query(Emergency).filter(
        Emergency.patient_id == woman.id).count()
    assert body["denied_words"] == [{
        "code": "bleeding", "label": "Severe vaginal bleeding",
        "word": "mogya", "means": "blood", "denied_by": "ɛnyɛ"}]
    # Her worker is still told there is a message to listen to.
    assert len(_texts(db, woman, "alert")) == 1

    # A message filed before this was written down has nothing to show.
    event = db.query(Event).filter(
        Event.event_id == body["event_id"]).one()
    payload = dict(event.payload)
    payload.pop("denied_words")
    event.payload = payload
    assert voice_reports.view(event)["denied_words"] == []
    event.payload = dict(payload, denied_words=[{"word": 3}, "x", None])
    assert voice_reports.view(event)["denied_words"] == []


def test_an_amber_sign_in_her_own_words_tells_her_worker_and_raises_nothing(
        client, db, auth, service):
    woman = _woman(db)
    service.heard = "atiridii aka me"
    service.english = "I have been caught."

    body = _report(client, auth, woman).json()
    assert [(s["code"], s["severity"], s["via"]) for s in body["signs"]] == [
        ("fever", "amber", "her_words")]
    assert body["emergency_id"] is None
    assert not db.query(Emergency).filter(
        Emergency.patient_id == woman.id).count()
    (text,) = _texts(db, woman, "alert")
    assert "left a spoken message that mentions: Fever" in text


def test_a_sign_in_the_english_only_still_counts_and_says_so(
        client, db, auth, service):
    woman = _woman(db)
    service.heard = "me yare"
    service.english = "I fainted this morning."
    body = _report(client, auth, woman).json()
    assert [(s["code"], s["via"], s["word"]) for s in body["signs"]] == [
        ("unconscious", "english", None)]
    assert body["emergency_id"]


def test_a_woman_whose_language_has_no_table_is_read_in_english_alone(
        client, db, auth, service):
    woman = _woman(db, language="ewe")
    service.heard = "mogya"                 # a Twi word, in an Ewe call
    service.english = "I am feeling well today."
    body = _report(client, auth, woman).json()
    assert body["signs"] == [] and body["emergency_id"] is None
    assert body["worker_notified"] is True


def test_a_message_filed_before_her_words_were_read_is_shown_as_english(db):
    """A sign on an older message has no `via`. It was found in the English,
    and the page is told so instead of being handed nothing."""
    woman = _woman(db)
    event = ev.append(db, patient_id=woman.id, actor_id="system",
                      event_type=ev.VOICE_REPORT, payload={
                          "heard": "mogya", "english": "I am bleeding.",
                          "language": "twi", "status": "transcribed",
                          "signs": [{"code": "bleeding",
                                     "label": "Severe vaginal bleeding",
                                     "severity": "red",
                                     "matched": "bleeding"}]})
    db.commit()
    assert voice_reports.view(event)["signs"] == [{
        "code": "bleeding", "label": "Severe vaginal bleeding",
        "severity": "red", "matched": "bleeding", "via": "english",
        "word": None, "means": None, "english_matched": None}]


def test_with_no_language_service_at_all_the_message_still_arrives(
        client, db, auth):
    woman, unheard = _woman(db), _woman(db, language="frafra")

    body = _report(client, auth, woman).json()
    assert body["status"] == "not_transcribed"
    assert "No language service is configured" in body["heard"]["error"]
    assert len(_texts(db, woman, "alert")) == 1
    assert client.get(body["audio_url"], headers=auth).status_code == 200

    body = _report(client, auth, unheard).json()
    assert body["status"] == "not_transcribed"
    assert "Frafra" in body["heard"]["error"]
    assert len(_texts(db, unheard, "alert")) == 1


def test_a_second_message_about_an_open_case_reaches_her_worker_too(
        client, db, auth, service):
    woman = _woman(db)
    service.english = "I am bleeding."
    first = _report(client, auth, woman).json()

    # The same sign again: no second emergency, but not silence either.
    again = _report(client, auth, woman).json()
    assert again["emergency_id"] == first["emergency_id"]
    assert db.query(Emergency).filter(
        Emergency.patient_id == woman.id).count() == 1
    (told,) = _texts(db, woman, "alert")
    assert "mentions: Severe vaginal bleeding" in told
    assert "Her case is still pending validation" in told

    # A new sign on the open case is the worker's "WORSE" text.
    service.english = "I am bleeding and I fainted this morning."
    worse = _report(client, auth, woman).json()
    assert worse["emergency_id"] == first["emergency_id"]
    assert any(body.startswith("WORSE:") for body in _texts(db, woman, "red_alert"))

    view = client.get("/api/emergencies/" + first["emergency_id"],
                      headers=auth).json()
    assert [r["event_id"] for r in view["voice_reports"]] == [
        worse["event_id"], again["event_id"], first["event_id"]]
    assert view["voice"]["event_id"] == worse["event_id"], "the latest"


def test_a_sample_message_goes_the_whole_way_round(client, db, auth, service):
    woman = _woman(db)
    listed = client.get("/api/simulator/voice-samples", headers=auth).json()
    assert {"key": "bleeding_headache",
            "english": "I am bleeding and I have a very bad headache."} in listed
    assert all(set(row) == {"key", "english"} for row in listed)
    assert len(listed) >= 3

    service.local = "Mogya refi me mu na me ti yɛ me ya paa."
    service.heard = "mogya refi me mu na me ti yɛ me ya pa"
    service.english = "I'm bleeding and I have a severe headache."

    r = _report(client, auth, woman, sample="bleeding_headache")
    assert r.status_code == 200, r.text
    body = r.json()

    assert [(c[0], c[2]) for c in service.calls[:2]] == [
        ("translate", "I am bleeding and I have a very bad headache."),
        ("synthesise", service.local)]
    assert service.made("asr")[0][2] == service.clip
    assert service.made("to_english")[0][2] == service.heard
    assert body["heard"]["sample"] is True
    assert body["heard"]["said"] == service.local
    assert [s["code"] for s in body["signs"]] == ["bleeding", "severe_headache"]
    assert body["emergency_id"]
    # Her "voice" is the clip that was recognised, and the worker can play it.
    assert client.get(body["heard"]["audio_url"],
                      headers=auth).content == service.clip
    (event,) = _events(db, woman, ev.VOICE_REPORT)
    assert event.payload["source"] == "sample"
    assert event.payload["sample"] == "bleeding_headache"

    # A second woman, the same sample: the clip is not made again.
    other = _woman(db)
    assert _report(client, auth, other, sample="bleeding_headache"
                   ).status_code == 200
    assert len(service.made("synthesise")) == 1
    assert len(service.made("asr")) == 2, "but it is recognised afresh"

    assert _report(client, auth, woman, sample="no_such").status_code == 404
    assert _report(client, auth, woman, sample="yes").status_code == 404


def test_the_english_of_every_sample_names_the_signs_it_says_it_does():
    import json
    from app import understanding

    data = json.loads(samples.SAMPLES_FILE.read_text(encoding="utf-8"))
    assert [row["key"] for row in data["samples"]] == [
        row["key"] for row in samples.messages()]
    for row in data["samples"]:
        found = [s["code"] for s in understanding.find_signs(row["english"])]
        assert found == row["expects"], row["key"]
    assert any(not row["expects"] for row in data["samples"]), (
        "a sample with no danger sign in it, to show that path too")


def test_a_message_about_someone_else_s_patient_is_not_hers_to_hear(
        client, db, auth, service):
    woman = _woman(db)
    service.english = "I am bleeding."
    body = _report(client, auth, woman).json()

    # Moved out of this worker's reach: another worker, another facility.
    other = db.query(User).filter(User.id != woman.assigned_cho_id,
                                  User.facility_id != woman.facility_id).first()
    if other is None:
        pytest.skip("the seed has nobody at another facility")
    woman.assigned_cho_id, woman.facility_id = other.id, other.facility_id
    db.commit()

    assert client.get(body["audio_url"], headers=auth).status_code == 404
    assert client.get("/api/voice-reports/" + body["event_id"],
                      headers=auth).status_code == 404
    assert _report(client, auth, woman).status_code == 404


def test_only_a_voice_message_s_own_id_reaches_the_disk(client, db, auth):
    assert voice_reports.audio_path("../../etc/passwd") is None
    assert voice_reports.audio_path("") is None
    assert voice_reports.audio_path("abc") is None
    with pytest.raises(ValueError):
        voice_reports.save_audio("../x", b"RIFF")
    for bad in ("..%2F..%2Fx", "not-an-id", "0" * 40):
        assert client.get("/api/voice-reports/{}/audio".format(bad),
                          headers=auth).status_code == 404

    # An event of another kind, even with a recording beside it, is not one.
    woman = _woman(db)
    other = ev.append(db, patient_id=woman.id, event_type=ev.NURSE_ROUTED,
                      payload={})
    db.commit()
    voice_reports.save_audio(other.event_id, wav())
    assert client.get("/api/voice-reports/{}/audio".format(other.event_id),
                      headers=auth).status_code == 404


def test_the_stage_keeps_a_bounded_number_of_recordings(client, db, auth,
                                                        monkeypatch):
    monkeypatch.setattr(voice_reports, "MAX_KEPT", 3)
    woman = _woman(db)
    made = [_report(client, auth, woman).json() for _ in range(5)]
    kept = [m for m in made if voice_reports.audio_url(m["event_id"])]
    assert len(list(voice_reports.folder().glob("*.wav"))) == 3
    assert made[-1] in kept

    # A message whose recording has gone still shows, and says so.
    gone = next(m for m in made if m not in kept)
    r = client.get("/api/voice-reports/{}/audio".format(gone["event_id"]),
                   headers=auth)
    assert r.status_code == 404 and "no longer kept" in r.json()["detail"]
    view = client.get("/api/voice-reports/" + gone["event_id"],
                      headers=auth).json()
    assert view["audio_url"] is None and view["status"] == "not_transcribed"

    assert voice_reports.forget_all() == 3
    assert not list(voice_reports.folder().glob("*.wav"))


def test_speech_works_on_the_public_demo_within_its_bounds(
        client, db, auth, service, monkeypatch):
    """Anyone may walk in to the public demo, and may speak to it. What
    bounds it there is what bounds it everywhere: WAV, short, a few tries."""
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    woman = _woman(db)
    session_id = _call(client, auth, woman)
    _press(client, auth, session_id)

    service.heard, service.english = "aane", "Yes"
    assert _say(client, auth, session_id).json()["heard"]["understood"] == "yes"
    assert _say(client, auth, session_id, sample="no").status_code == 200
    service.english = "I am bleeding."
    body = _report(client, auth, woman).json()
    assert body["emergency_id"]
    assert client.get(body["audio_url"], headers=auth).status_code == 200
    assert client.get("/api/simulator/voice-samples",
                      headers=auth).status_code == 200

    assert _say(client, auth, session_id, wav(16000 * 40)).status_code == 400
    monkeypatch.setattr(simulator_api, "REPORTS_PER_WINDOW", 1)
    assert _report(client, auth, woman).status_code == 429
    # And a body over the ceiling is refused before it is read.
    r = client.post("/api/simulator/voice-report", headers=auth,
                    data={"patient_id": woman.id},
                    files={"file": ("big.wav", wav(7 * 1024 * 1024),
                                    "audio/wav")})
    assert r.status_code == 413


# =================================================== the listening itself


def test_listening_goes_through_the_shared_places_and_deadlines(monkeypatch):
    """Both calls use the client every other caller uses, with the patience
    of someone waiting at a screen -- which is what gets them the short queue
    and the busy answer instead of a hung request."""
    from app.language import listening

    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    seen = []

    def call(name, data, timeout=None):
        seen.append((name, timeout))
        if name == "asr_b64":
            return True, ["mogya"]
        return True, ['{"translation": "blood", "covered": true}']
    monkeypatch.setattr(tekyerema, "_call", call)

    heard = listening.listen(wav(), "twi")
    assert (heard.text, heard.english) == ("mogya", "blood")
    assert [name for name, _ in seen] == ["asr_b64", "translate"]
    assert all(timeout == tekyerema.INTERACTIVE_TIMEOUT for _, timeout in seen)
    assert tekyerema._waiting_at_a_screen(tekyerema.INTERACTIVE_TIMEOUT)

    # The two calls together have a ceiling of their own.
    seen.clear()
    heard = listening.listen(wav(), "twi", budget=25.0)
    assert [round(timeout) for _, timeout in seen] == [25, 25]
    assert all(tekyerema._waiting_at_a_screen(t) for _, t in seen)
    seen.clear()
    heard = listening.listen(wav(), "twi", budget=1.0)
    assert [name for name, _ in seen] == ["asr_b64"], "no time left to translate"
    assert heard.text == "mogya" and heard.english is None
    assert "no time left" in heard.error and not heard.failed

    # Every place taken: the busy answer, at once, and no exception.
    monkeypatch.setattr(tekyerema, "_call",
                        lambda *a, **k: (False, tekyerema.BUSY_MESSAGE))
    heard = listening.listen(wav(), "twi")
    assert heard.failed and heard.busy and heard.text is None
    assert listening.status_for(heard.error) == 503

    # English is not sent to the recogniser until the owner says it can be
    # trusted. That is a reason, not a failure of the service.
    monkeypatch.setattr(tekyerema, "_call", lambda *a, **k: (True, ["Yes."]))
    heard = listening.listen(wav(), "english")
    assert (heard.text, heard.english) == (None, None)
    assert heard.error == tekyerema.ENGLISH_HEARING_OFF and not heard.failed

    # Once it is, English needs no translation.
    monkeypatch.setenv("TEKYEREMA_ENGLISH_HEARING", "1")
    heard = listening.listen(wav(), "english")
    assert (heard.text, heard.english, heard.translate_ms) == ("Yes.", "Yes.",
                                                               None)
    monkeypatch.delenv("TEKYEREMA_ENGLISH_HEARING")

    # A client that raises is a failure, not a crash.
    def explode(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(tekyerema, "asr", explode)
    heard = listening.listen(wav(), "twi")
    assert heard.failed and "RuntimeError" in heard.error


def test_an_english_message_is_kept_for_her_worker_and_not_written_down(
        client, db, auth, service):
    """The English recogniser writes down something else, so nothing of hers
    is sent to it. The recording still reaches her worker."""
    woman = _woman(db, language="english")
    r = _report(client, auth, woman)
    assert r.status_code == 200, r.text
    body = r.json()
    assert service.made("asr") == []
    assert body["signs"] == [] and body["emergency_id"] is None
    assert body["heard"]["text"] is None
    assert body["heard"]["error"] == tekyerema.ENGLISH_HEARING_OFF

    kept = client.get("/api/voice-reports/{}".format(body["event_id"]),
                      headers=auth)
    assert kept.status_code == 200
    assert client.get("/api/voice-reports/{}/audio".format(body["event_id"]),
                      headers=auth).status_code == 200


def test_english_has_no_sample_messages_and_no_spoken_answers(
        client, db, auth, service):
    offered = client.get("/api/simulator/voice-samples", headers=auth,
                         params={"language": "english"})
    assert offered.status_code == 200 and offered.json() == []
    assert client.get("/api/simulator/voice-samples", headers=auth,
                      params={"language": "twi"}).json() != []
    assert not turns.can_hear("english")
    assert turns.can_hear("twi")

    woman = _woman(db, language="english")
    r = _report(client, auth, woman, sample="bleeding_headache")
    assert r.status_code == 409 and "Record a message" in r.json()["detail"]
    assert service.made("synthesise") == [] and service.made("asr") == []


def test_english_is_listened_to_once_the_owner_turns_it_on(
        client, db, auth, service, monkeypatch):
    monkeypatch.setenv("TEKYEREMA_ENGLISH_HEARING", "1")
    service.heard = "I am bleeding."
    woman = _woman(db, language="english")
    body = _report(client, auth, woman).json()
    assert [call[1] for call in service.made("asr")] == ["english"]
    assert body["heard"]["text"] == "I am bleeding."
    assert [sign["code"] for sign in body["signs"]] == ["bleeding"]
    assert turns.can_hear("english")
    assert client.get("/api/simulator/voice-samples", headers=auth,
                      params={"language": "english"}).json() != []


def test_to_english_asks_the_service_for_the_other_direction(monkeypatch):
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    sent = []

    def call(name, data, timeout=None):
        sent.append((name, data))
        return True, ['{"translation": "I am bleeding.", "covered": true}']
    monkeypatch.setattr(tekyerema, "_call", call)

    result = tekyerema.to_english("Ina zubar da jini.", "hausa")
    assert result.ok and result.text == "I am bleeding."
    assert sent == [("translate", ["Ina zubar da jini.", "hau", "eng"])]

    assert tekyerema.to_english("Hello", "english").text == "Hello"
    assert len(sent) == 1, "English is not sent anywhere"
    assert not tekyerema.to_english("x", "frafra").ok
    assert not tekyerema.to_english("  ", "hausa").ok
    monkeypatch.delenv("TEKYEREMA_URL")
    assert not tekyerema.to_english("x", "hausa").ok


# =================================================== reading a WAV header


def test_a_wav_says_how_long_it_is():
    clip = wav_reader.describe(wav(16000 * 3))
    assert (clip.rate, clip.channels, clip.bits) == (8000, 1, 16)
    assert clip.seconds == pytest.approx(3.0)

    assert wav_reader.describe(b"") is None
    assert wav_reader.describe(b"RIFF" + b"\x00" * 100) is None
    assert wav_reader.describe(b"OggS" + b"\x00" * 100) is None
    assert wav_reader.describe(wav()[:40]) is None


def test_a_wav_is_measured_by_what_is_there_not_by_what_it_claims():
    import struct

    body = b"\x00" * 32000
    fmt = struct.pack("<HHIIHH", 3, 1, 16000, 64000, 4, 32)   # 32-bit float

    def riff(*chunks):
        data = b"WAVE" + b"".join(chunks)
        return b"RIFF" + struct.pack("<I", len(data)) + data

    def chunk(name, payload, size=None):
        return (name + struct.pack("<I", len(payload) if size is None else size)
                + payload + (b"\x00" if len(payload) % 2 else b""))

    # A float recording with a LIST chunk before the data, as browsers write.
    clip = wav_reader.describe(riff(chunk(b"fmt ", fmt),
                                    chunk(b"LIST", b"INFOodd"),
                                    chunk(b"data", body)))
    assert clip.bits == 32 and clip.seconds == pytest.approx(0.5)

    # A streamed recording whose header never learnt its own length.
    for claimed in (0, 0xFFFFFFFF):
        clip = wav_reader.describe(riff(chunk(b"fmt ", fmt),
                                        chunk(b"data", body, size=claimed)))
        assert clip.seconds == pytest.approx(0.5)

    # A header that claims an hour over half a second of samples.
    clip = wav_reader.describe(riff(chunk(b"fmt ", fmt),
                                    chunk(b"data", body, size=64000 * 3600)))
    assert clip.seconds == pytest.approx(0.5)

    # No format before the data: not something to trust.
    assert wav_reader.describe(riff(chunk(b"data", body))) is None
