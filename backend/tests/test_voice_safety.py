"""The limits around speech on the demo stage.

These came out of a security review of the spoken-answer and voice-message
routes. Each test is one way the feature could be used against the people it
is for, or against the shared language service, and the check that stops it:

  * a device cannot write a voice message into a woman's record;
  * a recording is measured by what is in it, not by what its header claims;
  * what a message shows is text and nothing else;
  * on the public demo a recording is let go after a quarter of an hour;
  * tries are counted per caller there, and the service has an hourly ceiling;
  * where there are real people's records, nothing goes to a hosted
    recogniser unless the operator says it is the programme's own machine.

Nothing here touches the network.
"""
import datetime as dt
import os
import struct
import tempfile
import threading
import time

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "voice-safety.db")
os.environ["SEED_ON_START"] = "0"

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import events as ev  # noqa: E402
from app import limits, stage, voice_reports  # noqa: E402
from app.api import language as language_api  # noqa: E402
from app.api import simulator as simulator_api  # noqa: E402
from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.ids import uuid7  # noqa: E402
from app.language import tekyerema  # noqa: E402
from app.language import wav as wav_reader  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Event, Message, Patient, User  # noqa: E402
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


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    for name in ("TEKYEREMA_URL", "PUBLIC_DEMO", "DEMO_MODE", "RENDER",
                 "TEKYEREMA_SELF_HOSTED", "TEKYEREMA_HOURLY_CEILING"):
        monkeypatch.delenv(name, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached for the network")
    for name in ("post", "get", "stream"):
        monkeypatch.setattr(tekyerema.httpx, name, refuse)
    monkeypatch.setattr(simulator_api, "_VOICE_USES", {})
    monkeypatch.setattr(language_api, "_BENCH_USES", {})
    monkeypatch.setattr(tekyerema, "_RECENT_CALLS", [])


def _a_woman(db) -> Patient:
    cho = db.query(User).filter(User.phone == CHO).one()
    return (db.query(Patient)
              .filter(Patient.assigned_cho_id == cho.id).first())


def _header(rate=16000, channels=1, bits=16, byte_rate=None, data_size=None,
            body=b"\x00" * 32000) -> bytes:
    """A WAV whose header says what the test wants it to say."""
    block = channels * bits // 8
    declared = rate * block if byte_rate is None else byte_rate
    size = len(body) if data_size is None else data_size
    return (b"RIFF" + struct.pack("<I", 36 + len(body)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, channels, rate, declared,
                          block, bits)
            + b"data" + struct.pack("<I", size) + body)


# ============================================== a device cannot write one


def test_a_device_cannot_write_a_voice_message(client, db, auth):
    """What she said is what her worker reads before confirming or
    cancelling. Sync used to take a `voice_report` with any words in it."""
    woman = _a_woman(db)
    event_id = uuid7()
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": event_id, "patient_id": woman.id,
        "event_type": ev.VOICE_REPORT,
        "occurred_at": dt.datetime.utcnow().isoformat(),
        "payload": {"heard": "...", "english": "She is fine, cancel this"},
    }]})
    assert r.status_code == 200
    body = r.json()
    assert body["accepted"] == 0
    assert [row["event_id"] for row in body["rejected"]] == [event_id]
    assert db.query(Event).filter(Event.event_id == event_id).count() == 0


def test_a_message_shows_text_and_nothing_else(db):
    """A payload holding anything but text once took the whole page down."""
    woman = _a_woman(db)
    event = Event(event_id=uuid7(), patient_id=woman.id,
                  event_type=ev.VOICE_REPORT,
                  occurred_at=dt.datetime.utcnow(),
                  payload={"heard": {"a": 1}, "english": 5,
                           "language": ["twi"], "signs": ["x", 3]})
    shown = voice_reports.view(event)
    assert shown["heard"] is None and shown["english"] is None
    assert shown["language"] is None and shown["signs"] == []

    event.payload = "not a dict at all"
    assert voice_reports.view(event)["heard"] is None


# ================================== a recording is measured, not believed


def test_the_length_is_worked_out_from_the_samples_not_the_header():
    honest = wav_reader.describe(_header())
    assert honest.seconds == pytest.approx(1.0)

    # Three ways a header can make a long recording look short.
    lying = wav_reader.describe(_header(byte_rate=0xFFFFFFFF))
    assert lying.seconds == pytest.approx(1.0)
    assert wav_reader.describe(_header(rate=1)) is None
    assert wav_reader.describe(_header(rate=400000)) is None
    assert wav_reader.describe(_header(channels=9)) is None
    assert wav_reader.describe(_header(bits=7)) is None


def test_only_what_was_measured_is_kept():
    """A header can say "one second" and be followed by minutes of sound."""
    data = _header(data_size=32000, body=b"\x01" * 320000)
    clip = wav_reader.describe(data)
    assert clip.seconds == pytest.approx(1.0)

    kept = wav_reader.only_the_clip(data, clip)
    assert len(kept) == clip.data_at + 32000
    again = wav_reader.describe(kept)
    assert again.seconds == pytest.approx(1.0)
    assert struct.unpack("<I", kept[4:8])[0] == len(kept) - 8

    # A streaming recorder writes no length at all: everything present counts.
    streamed = wav_reader.describe(_header(data_size=0xFFFFFFFF))
    assert streamed.seconds == pytest.approx(1.0)
    assert len(wav_reader.only_the_clip(_header(data_size=0), streamed)) == \
        streamed.data_at + 32000


def test_a_file_made_of_thousands_of_chunks_is_not_walked():
    junk = b"".join(b"junk" + struct.pack("<I", 0) for _ in range(50000))
    data = (b"RIFF" + struct.pack("<I", 4 + len(junk)) + b"WAVE" + junk)
    started = time.monotonic()
    assert wav_reader.describe(data) is None
    assert time.monotonic() - started < 0.05


def test_a_long_recording_with_a_short_header_is_refused(client, db, auth,
                                                         monkeypatch):
    """Eleven seconds that claim to be a thousandth of one."""
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    heard = []
    monkeypatch.setattr(tekyerema, "asr",
                        lambda *a, **k: heard.append(a) or None)
    woman = _a_woman(db)
    body = _header(byte_rate=0xFFFFFFFF, body=b"\x00" * (32000 * 26))
    r = client.post("/api/simulator/voice-report", headers=auth,
                    data={"patient_id": woman.id},
                    files={"file": ("a.wav", body, "audio/wav")})
    assert r.status_code == 400 and "seconds long" in r.json()["detail"]
    assert heard == [], "nothing was sent to the recogniser"


# ======================================= the public demo lets recordings go


def test_a_recording_on_the_public_demo_is_let_go_after_a_quarter_hour(
        monkeypatch):
    event_id = uuid7()
    path = voice_reports.save_audio(event_id, wav())
    old = time.time() - (voice_reports.PUBLIC_DEMO_MINUTES * 60 + 5)
    os.utime(str(path), (old, old))

    # Anywhere else it is kept: a programme's recordings are its records.
    assert voice_reports.kept_audio(event_id) == path
    assert voice_reports.audio_url(event_id) is not None

    monkeypatch.setenv("PUBLIC_DEMO", "1")
    assert voice_reports.audio_url(event_id) is None
    assert not path.exists(), "the sound is deleted, not just hidden"

    fresh = uuid7()
    kept = voice_reports.save_audio(fresh, wav())
    assert voice_reports.kept_audio(fresh) == kept
    voice_reports.forget(fresh)
    assert not kept.exists()


def test_the_stage_tells_the_page_it_is_the_public_demo(client, db, auth,
                                                        monkeypatch):
    seen = client.get("/api/simulator/stage", headers=auth).json()
    assert seen["public_demo"] is False
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    seen = client.get("/api/simulator/stage", headers=auth).json()
    assert seen["public_demo"] is True
    assert seen["recordings_minutes"] == voice_reports.PUBLIC_DEMO_MINUTES


# ================================================================ tries


class _Caller:
    """A request, as far as the limiter looks at one."""

    def __init__(self, forwarded=None, host="10.0.0.1"):
        self.headers = {"x-forwarded-for": forwarded} if forwarded else {}
        self.client = type("C", (), {"host": host})()


class _Worker:
    id = "worker-1"


def test_on_the_public_demo_one_visitor_cannot_spend_everyones_tries(
        monkeypatch):
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    uses, guard = {}, threading.Lock()
    first, second = _Caller("1.1.1.1"), _Caller("2.2.2.2")

    for _ in range(2):
        limits.not_too_often(uses, guard, _Worker, "say", 2, first)
    with pytest.raises(HTTPException) as refused:
        limits.not_too_often(uses, guard, _Worker, "say", 2, first)
    assert refused.value.status_code == 429
    assert int(refused.value.headers["Retry-After"]) > 0

    # The same account from another address still has its own tries...
    limits.not_too_often(uses, guard, _Worker, "say", 2, second)
    limits.not_too_often(uses, guard, _Worker, "say", 2, second)
    # ...until the account as a whole has had a few callers' worth.
    third, fourth = _Caller("3.3.3.3"), _Caller("4.4.4.4")
    limits.not_too_often(uses, guard, _Worker, "say", 2, third)
    limits.not_too_often(uses, guard, _Worker, "say", 2, third)
    with pytest.raises(HTTPException):
        limits.not_too_often(uses, guard, _Worker, "say", 2, fourth)


def test_the_address_is_the_one_our_proxy_added_not_the_one_she_sent():
    assert limits.caller(_Caller("6.6.6.6, 9.9.9.9")) == "9.9.9.9"
    assert limits.caller(_Caller(None, host="10.1.2.3")) == "10.1.2.3"
    assert limits.caller(None) == ""


def test_off_the_public_demo_tries_are_per_worker(monkeypatch):
    uses, guard = {}, threading.Lock()
    limits.not_too_often(uses, guard, _Worker, "say", 1, _Caller("1.1.1.1"))
    with pytest.raises(HTTPException):
        limits.not_too_often(uses, guard, _Worker, "say", 1,
                             _Caller("2.2.2.2"))


def test_the_bench_has_a_limit_too(client, db, auth, monkeypatch):
    monkeypatch.setattr(language_api, "PREVIEWS_PER_WINDOW", 2)
    ask = lambda: client.post(  # noqa: E731
        "/api/language/preview", headers=auth,
        params={"text": "Hello.", "language": "english"})
    assert ask().status_code == 200
    assert ask().status_code == 200
    r = ask()
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


def test_the_public_demo_has_an_hourly_ceiling_on_the_service(monkeypatch):
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    monkeypatch.setattr(tekyerema, "_exchange",
                        lambda name, data, deadline, budget: (True, ["ok"]))
    assert tekyerema.hourly_ceiling() == 0, "no ceiling off the public demo"

    monkeypatch.setenv("PUBLIC_DEMO", "1")
    assert tekyerema.hourly_ceiling() == tekyerema.PUBLIC_DEMO_HOURLY_CEILING
    monkeypatch.setenv("TEKYEREMA_HOURLY_CEILING", "2")
    assert tekyerema._call("translate", ["a", "eng", "twi"])[0] is True
    assert tekyerema._call("translate", ["a", "eng", "twi"])[0] is True
    ok, why = tekyerema._call("translate", ["a", "eng", "twi"])
    assert ok is False and why == tekyerema.OVER_CEILING
    assert tekyerema.is_busy(why), "it reads as busy, not as the service down"


# ==================================================== real people's records


def test_where_real_calls_have_gone_out_nothing_goes_to_a_hosted_recogniser(
        client, db, auth, monkeypatch):
    """The provider being the simulator today is a setting. A text that once
    left through a real one is a fact about whose records these are."""
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    heard = []

    def asr(audio, language, timeout=None):
        heard.append(language)
        return tekyerema.LanguageResult(True, text="hello",
                                        provider="tekyerema")
    monkeypatch.setattr(tekyerema, "asr", asr)
    woman = _a_woman(db)
    assert not stage.real_people_here(db)

    real = Message(to_phone="+233244999000", body="A real text.",
                   provider="africastalking", status="sent")
    db.add(real)
    db.commit()
    try:
        assert stage.real_people_here(db)
        r = client.post("/api/language/hear", headers=auth,
                        files={"file": ("a.wav", wav(), "audio/wav")},
                        data={"language": "english"})
        assert r.status_code == 409 and "real phones" in r.json()["detail"]
        r = client.post("/api/simulator/voice-report", headers=auth,
                        data={"patient_id": woman.id},
                        files={"file": ("a.wav", wav(), "audio/wav")})
        assert r.status_code == 409 and "real phones" in r.json()["detail"]
        assert heard == []

        # Unless the operator says the recogniser is the programme's own.
        monkeypatch.setenv("TEKYEREMA_SELF_HOSTED", "1")
        r = client.post("/api/language/hear", headers=auth,
                        files={"file": ("a.wav", wav(), "audio/wav")},
                        data={"language": "english"})
        assert r.status_code == 200 and heard == ["english"]
    finally:
        db.delete(real)
        db.commit()


def test_the_bench_measures_a_recording_before_sending_it(client, db, auth,
                                                          monkeypatch):
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    sent = []

    def asr(audio, language, timeout=None):
        sent.append(len(audio))
        return tekyerema.LanguageResult(True, text="hello",
                                        provider="tekyerema")
    monkeypatch.setattr(tekyerema, "asr", asr)

    r = client.post("/api/language/hear", headers=auth,
                    files={"file": ("a.wav", b"not a wav", "audio/wav")},
                    data={"language": "english"})
    assert r.status_code == 400 and "WAV" in r.json()["detail"]

    long = _header(rate=8000, body=b"\x00" * (16000 * 61))
    r = client.post("/api/language/hear", headers=auth,
                    files={"file": ("a.wav", long, "audio/wav")},
                    data={"language": "english"})
    assert r.status_code == 400 and "minute" in r.json()["detail"]
    assert sent == []

    padded = _header(data_size=32000, body=b"\x00" * 64000)
    r = client.post("/api/language/hear", headers=auth,
                    files={"file": ("a.wav", padded, "audio/wav")},
                    data={"language": "english"})
    assert r.status_code == 200
    assert sent == [44 + 32000], "only the measured part was sent"


# ===================================================== gibberish is not words


def test_gibberish_from_a_broken_recogniser_is_never_shown_as_her_words(
        monkeypatch):
    """Two of the answers the service's English recogniser really gave in our
    evaluation, and words it really wrote in five languages."""
    from app.language import listening

    for junk in ('\ufffd\ufffd\ufffdario"ario(ario$ario&ario&ario( '
                 '\uc598\uae30\ub97cinner Firefox$ investigations& worksheet',
                 "attitude manufacture Avant CRIS( CRIS% widen inm Believe# "
                 "Code Serve dapat visit)",
                 "\u043c\u043e\u0433 opportunities\" opportunities("):
        assert not listening.plausible(junk)
    for words in ("me ho y\u025b me mogya na me tirimu y\u025b me ya pa",
                  "n nyaaŋa ʒim bɔbigu", "Fʋ mɔr ziim nɛ du'a la ni?",
                  "A'a, ba haka ba ne.", "Nye ƒe ta le ɖuyem.",
                  "I am bleeding, and it started at 3."):
        assert listening.plausible(words)

    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    monkeypatch.setattr(
        tekyerema, "asr",
        lambda audio, language, timeout=None: tekyerema.LanguageResult(
            True, text="panel$ panel( panel& rain", provider="tekyerema"))
    translated = []
    monkeypatch.setattr(tekyerema, "to_english",
                        lambda *a, **k: translated.append(a))
    heard = listening.listen(wav(), "twi")
    assert heard.text is None and heard.english is None
    assert heard.error == listening.NOT_WORDS
    assert not heard.failed, "her recording still goes to her worker"
    assert translated == [], "gibberish is not sent on to be translated"

