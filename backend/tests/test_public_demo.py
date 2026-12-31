"""The public demo.

The hosted demo's sign-in is printed in the README, on purpose: anyone may
walk in. So there "signed in" is not a permission, and every route behind a
sign-in is a route a stranger can call. Most of them are meant to be. These
tests hold the few that are not -- the ones that would let one visitor change
the demo for the next, or reach a real handset -- and hold that the switch is
off everywhere else, so that a laptop and a real programme behave as before.
"""
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "public.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import config  # noqa: E402
from app import settings_store as store  # noqa: E402
from app.api import auth as auth_api  # noqa: E402
from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CallbackRequest, CallSession, Message, Patient, Phrase  # noqa: E402
from app.telephony import service as tel  # noqa: E402
from tests.conftest import wav  # noqa: E402

CHO = "+233200000001"
LOCKED = ("Switched off on the public demo, so that one visitor cannot "
          "change it for the next.")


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
def _an_ordinary_deployment(monkeypatch):
    """Nothing says "public demo" unless a test does, and no language service."""
    for name in ("PUBLIC_DEMO", "RENDER", "DEMO_MODE", "WEBHOOK_TOKEN",
                 "TEKYEREMA_URL", "GHANANLP_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(auth_api, "_ATTEMPTS", {})


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEMO", "1")


# ---------------------------------------------------------------- the switch


def test_the_switch_is_on_for_the_hosted_demo_and_nowhere_else(monkeypatch):
    # A laptop: not on Render.
    monkeypatch.setenv("SEED_ON_START", "1")
    assert config.public_demo() is False

    # The hosted demo: on Render, seeded on start, the built-in SQLite file.
    monkeypatch.setenv("RENDER", "true")
    assert config.public_demo() is True

    # A real programme on the same host has turned seeding off...
    monkeypatch.setenv("SEED_ON_START", "0")
    assert config.public_demo() is False
    monkeypatch.setenv("SEED_ON_START", "1")
    # ...or brought a database of its own.
    monkeypatch.setattr(config.settings, "database_url",
                        "postgresql://somewhere/programme")
    assert config.public_demo() is False

    # And saying so outright wins, either way.
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    assert config.public_demo() is True
    monkeypatch.undo()
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("SEED_ON_START", "1")
    monkeypatch.setenv("PUBLIC_DEMO", "0")
    assert config.public_demo() is False


def test_the_mode_can_be_read_without_signing_in(client, monkeypatch):
    assert client.get("/api/health").json()["mode"] == "standard"
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    body = client.get("/api/health").json()
    assert body["mode"] == "public_demo" and body["ok"] is True


def test_the_screens_are_told_so_they_can_explain_themselves(
        client, db, auth, monkeypatch):
    assert client.get("/api/setup", headers=auth).json()["public_demo"] is False
    assert client.get("/api/language/status",
                      headers=auth).json()["public_demo"] is False
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    assert client.get("/api/setup", headers=auth).json()["public_demo"] is True
    assert client.get("/api/language/status",
                      headers=auth).json()["public_demo"] is True


# ------------------------------------------------- nothing reaches a handset


def test_the_provider_is_the_simulator_whatever_anything_says(
        client, db, auth, monkeypatch):
    """A saved setting and an environment variable both say Africa's Talking.
    On the public demo neither is believed."""
    store.set_value(db, "telephony_provider", store.AFRICASTALKING)
    store.set_value(db, "at_api_key", "a-real-key")
    store.set_value(db, "at_voice_number", "+233200000999")
    db.commit()
    monkeypatch.setenv("TELEPHONY_PROVIDER", store.AFRICASTALKING)
    try:
        assert tel.provider_for(db).name == "africastalking"

        monkeypatch.setenv("PUBLIC_DEMO", "1")
        assert store.get(db, "telephony_provider") == store.SIMULATOR
        assert tel.provider_for(db).name == "simulator"
        readiness = client.get("/api/setup", headers=auth).json()["readiness"]
        assert readiness["provider"] == "simulator" and readiness["live"] is False

        # A text and a call both stay on the machine.
        message = tel.send_sms(db, "+233240000001", "Nothing leaves.", kind="test")
        assert message.provider == "simulator" and message.status == "sent"
        amina = db.query(Patient).filter(Patient.name == "Amina Fuseini").one()
        session, result = tel.start_call(db, phone=amina.phone,
                                         patient_id=amina.id)
        assert result.ok and session.provider == "simulator"
        assert client.get("/api/simulator/stage",
                          headers=auth).json()["enabled"] is True
        db.delete(session)
        db.delete(message)
    finally:
        store.set_value(db, "telephony_provider", store.SIMULATOR)
        store.set_value(db, "at_api_key", "")
        store.set_value(db, "at_voice_number", "")
        db.commit()


def test_the_provider_callbacks_are_closed_where_no_provider_exists(
        client, db, monkeypatch):
    """With the simulator there is nobody to call back: the on-screen phones
    reach the handlers directly. What is left on the public address is a
    stranger posting keys into calls, or minting call-back requests."""
    flash = {"sessionId": "stranger-1", "isActive": "1", "direction": "inbound",
             "callerNumber": "+233555000111"}
    ussd = {"sessionId": "stranger-2", "phoneNumber": CHO, "text": "1"}

    monkeypatch.setenv("PUBLIC_DEMO", "1")
    owed = db.query(CallbackRequest).count()
    assert client.post("/api/telephony/voice", data=flash).status_code == 403
    r = client.post("/api/telephony/ussd", data=ussd)
    assert r.status_code == 403 and "Amina" not in r.text
    assert db.query(CallbackRequest).count() == owed

    # A deployment that has set the shared secret still takes its callbacks.
    monkeypatch.setenv("WEBHOOK_TOKEN", "s3cret")
    assert client.post("/api/telephony/ussd?token=s3cret",
                       data=ussd).status_code == 200
    assert client.post("/api/telephony/ussd?token=wrong",
                       data=ussd).status_code == 403

    # And an ordinary deployment is as it was.
    monkeypatch.delenv("PUBLIC_DEMO")
    monkeypatch.delenv("WEBHOOK_TOKEN")
    assert client.post("/api/telephony/ussd", data=ussd).status_code == 200


# ------------------------------------------ what one visitor cannot change


def _a_line(db):
    from app.language import pipeline
    pipeline.sync_catalogue(db, "dagbani")
    db.commit()
    return (db.query(Phrase)
              .filter(Phrase.language == "dagbani", Phrase.key == "closing").one())


def _locked_routes(client, auth, phrase):
    clip = {"file": ("take.wav", wav(), "audio/wav")}
    audio = "/api/language/phrases/{}/audio".format(phrase.id)
    return [
        ("PUT /api/setup", lambda: client.put(
            "/api/setup", headers=auth,
            json={"values": {"telephony_provider": "africastalking"}})),
        ("POST /api/setup/test-call", lambda: client.post(
            "/api/setup/test-call", headers=auth)),
        ("POST /api/setup/test-sms", lambda: client.post(
            "/api/setup/test-sms", headers=auth)),
        ("PUT a phrase", lambda: client.put(
            "/api/language/phrases/{}".format(phrase.id), headers=auth,
            json={"translated_text": "Something a visitor typed."})),
        ("upload a recording", lambda: client.post(audio, headers=auth, files=clip)),
        ("delete a recording", lambda: client.delete(audio, headers=auth)),
        ("POST /api/language/translate", lambda: client.post(
            "/api/language/translate", headers=auth,
            params={"language": "dagbani"})),
        ("POST /api/language/speak", lambda: client.post(
            "/api/language/speak", headers=auth,
            params={"language": "dagbani"})),
    ]


def test_a_visitor_cannot_change_the_demo_for_the_next_one(
        client, db, auth, public):
    phrase = _a_line(db)
    before = (phrase.translated_text, phrase.status, phrase.audio_path,
              phrase.audio_source)
    messages, calls = db.query(Message).count(), db.query(CallSession).count()

    for name, send in _locked_routes(client, auth, phrase):
        r = send()
        assert r.status_code == 403, "{} answered {}".format(name, r.status_code)
        assert r.json() == {"detail": LOCKED}, name

    db.expire_all()
    assert (phrase.translated_text, phrase.status, phrase.audio_path,
            phrase.audio_source) == before
    assert store.get(db, "telephony_provider") == store.SIMULATOR
    assert db.query(Message).count() == messages
    assert db.query(CallSession).count() == calls


def test_the_same_routes_are_open_on_any_other_deployment(client, db, auth):
    """A laptop and a real programme are not the public demo."""
    phrase = _a_line(db)
    for name, send in _locked_routes(client, auth, phrase):
        assert send().status_code != 403, name
    # Put back what that just changed.
    store.set_value(db, "telephony_provider", store.SIMULATOR)
    db.commit()


def test_the_story_itself_stays_open_to_every_visitor(client, db, auth, public):
    """Everything the stage does is the demo. None of it is switched off."""
    zeinab = db.query(Patient).filter(Patient.name == "Zeinab Mahama").one()

    assert client.get("/api/simulator/stage", headers=auth).status_code == 200
    r = client.post("/api/simulator/call", headers=auth,
                    json={"patient_id": zeinab.id})
    assert r.status_code == 200, r.text
    session_id = r.json()["session_id"]
    assert client.post("/api/simulator/press", headers=auth,
                       json={"session_id": session_id}).status_code == 200
    assert client.post("/api/simulator/hangup", headers=auth,
                       json={"session_id": session_id}).status_code == 200
    assert client.post("/api/simulator/ussd", headers=auth,
                       json={"session_id": "v", "text": ""}).status_code == 200
    assert client.post("/api/simulator/warm", headers=auth,
                       json={"patient_id": zeinab.id}).status_code == 200
    assert client.get("/api/simulator/audio/dagbani/danger_bleeding",
                      headers=auth).status_code == 200
    assert client.post("/api/language/preview", headers=auth, params={
        "text": "Hello.", "language": "english"}).status_code == 200
    assert client.get("/api/patients", headers=auth).status_code == 200
    assert client.get("/api/emergencies", headers=auth).status_code == 200
    assert client.get("/api/drivers", headers=auth).status_code == 200


# ----------------------------------------------------------------- sign-in


def _sign_in(client, phone, pin):
    return client.post("/api/auth/login", json={"phone": phone, "pin": pin})


def test_a_stranger_cannot_lock_every_visitor_out(client, db, public):
    """The seeded workers' PIN is printed in the README, so the lockout
    protects nothing there -- and ten wrong guesses would otherwise shut the
    only accounts the demo has, for a quarter of an hour, for everyone."""
    for _ in range(15):
        assert _sign_in(client, CHO, "9999").status_code == 401
    assert _sign_in(client, CHO, "1234").status_code == 200

    # A number that is not one of the demo's own is still protected.
    for _ in range(10):
        assert _sign_in(client, "+233209999999", "9999").status_code == 401
    assert _sign_in(client, "+233209999999", "9999").status_code == 429


def test_the_lockout_is_untouched_on_any_other_deployment(client, db):
    for _ in range(10):
        assert _sign_in(client, CHO, "9999").status_code == 401
    locked = _sign_in(client, CHO, "1234")
    assert locked.status_code == 429


# ------------------------------------------------ a call left open on screen


def test_a_call_left_open_cannot_carry_on_through_a_real_provider(
        client, db, auth):
    """Checked on every key, not only when the call was placed."""
    hawa = db.query(Patient).filter(Patient.name == "Hawa Sulemana").one()
    session_id = client.post("/api/simulator/call", headers=auth,
                             json={"patient_id": hawa.id}).json()["session_id"]
    assert client.post("/api/simulator/press", headers=auth,
                       json={"session_id": session_id}).status_code == 200

    store.set_value(db, "telephony_provider", store.AFRICASTALKING)
    db.commit()
    try:
        texts = db.query(Message).count()
        pressed = client.post("/api/simulator/press", headers=auth,
                              json={"session_id": session_id, "digit": "1"})
        hung = client.post("/api/simulator/hangup", headers=auth,
                           json={"session_id": session_id})
        assert pressed.status_code == 409 and hung.status_code == 409
        assert "Simulator" in pressed.json()["detail"]
        db.expire_all()
        call = db.get(CallSession, session_id)
        assert call.state == "greet" and call.ended_at is None
        assert db.query(Message).count() == texts
    finally:
        store.set_value(db, "telephony_provider", store.SIMULATOR)
        db.commit()

    assert client.post("/api/simulator/hangup", headers=auth,
                       json={"session_id": session_id}).status_code == 200
