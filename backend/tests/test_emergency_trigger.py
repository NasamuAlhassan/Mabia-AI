"""What makes a call raise an emergency.

A finished check-in re-derives the woman's whole risk. For someone whose
standing risk is already red -- a low arm measurement and a long, poor road --
that verdict is red before a question is asked, and acting on it opened an
emergency after a call in which she said she was well. These tests hold the
rule: an emergency is raised for something she reported on the call.

Each test here needs a woman nobody has rung yet, so this file keeps its own
freshly seeded database rather than sharing one with the stage's story.
"""
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "trigger.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Emergency, Patient  # noqa: E402

CHO = "+233200000001"


@pytest.fixture()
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


@pytest.fixture()
def client(db):
    return TestClient(app)


@pytest.fixture()
def auth(client):
    r = client.post("/api/auth/login", json={"phone": CHO, "pin": "1234"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(autouse=True)
def _no_language_service(monkeypatch):
    """Nothing here may reach the network."""
    from app.language import tekyerema

    for name in ("TEKYEREMA_URL", "GHANANLP_API_KEY", "ALLOW_UNREVIEWED_AUDIO",
                 "DEMO_MODE"):
        monkeypatch.delenv(name, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached for the network")
    monkeypatch.setattr(tekyerema.httpx, "post", refuse)
    monkeypatch.setattr(tekyerema.httpx, "get", refuse)


def _stage(client, auth, patient):
    r = client.get("/api/simulator/stage", headers=auth,
                   params={"patient_id": patient.id})
    assert r.status_code == 200, r.text
    return r.json()


def _phone(stage, slot):
    return next(p for p in stage["phones"] if p["slot"] == slot)


def _press(client, auth, session_id, digit=None):
    r = client.post("/api/simulator/press", headers=auth,
                    json={"session_id": session_id, "digit": digit})
    assert r.status_code == 200, r.text
    return r.json()


def _keys(body):
    return [part["key"] for part in body["turn"]["parts"]]


def _answered_call(client, auth, patient):
    """Ring her, have her answer and agree to talk; returns the call's id."""
    r = client.post("/api/simulator/call", headers=auth,
                    json={"patient_id": patient.id})
    assert r.status_code == 200, r.text
    session_id = r.json()["session_id"]
    _press(client, auth, session_id)
    _press(client, auth, session_id, "1")
    return session_id


def test_a_call_in_which_she_reports_nothing_raises_no_emergency(client, db, auth):
    hawa = db.query(Patient).filter(Patient.name == "Hawa Sulemana").one()
    before = _stage(client, auth, hawa)
    assert before["patient"]["risk"] == "red", "fixture expects a standing red"
    assert before["emergency"] is None, "fixture expects nothing open for her"

    session_id = _answered_call(client, auth, hawa)
    for _ in range(5):                                 # no to all five signs
        body = _press(client, auth, session_id, "2")
    assert _keys(body) == ["birth_plan"]
    body = _press(client, auth, session_id, "1")
    assert body["turn"]["outcome"] == "completed"
    assert "closing" in _keys(body) and "red_closing" not in _keys(body)

    db.expire_all()
    assert db.query(Emergency).filter(
        Emergency.patient_id == hawa.id).count() == 0, \
        "a call in which she said she was well opened an emergency"
    after = _stage(client, auth, hawa)
    assert after["emergency"] is None
    assert not [m for m in _phone(after, "worker")["messages"]
                if "Hawa" in m["body"]], "her worker was alerted about nothing"
    assert _phone(after, "driver")["call"] is None
    # Her standing risk is untouched: she is still at the top of the list.
    assert after["patient"]["risk"] == "red"


def test_a_milder_sign_from_a_woman_far_from_care_still_raises_one(client, db, auth):
    """Fever alone is a visit this week. Fever an hour from care on a poor road
    cannot wait a week, and she has just reported it, so this one is raised."""
    hawa = db.query(Patient).filter(Patient.name == "Hawa Sulemana").one()
    session_id = _answered_call(client, auth, hawa)
    for digit in ("2", "2", "2", "1", "2"):            # yes to fever only
        body = _press(client, auth, session_id, digit)
    assert _keys(body) == ["birth_plan"]
    _press(client, auth, session_id, "1")

    stage = _stage(client, auth, hawa)
    assert stage["emergency"] is not None
    assert stage["emergency"]["status"] == "pending_validation"
    assert "sign.fever" in stage["emergency"]["reasons"]
    assert "access.remote" in stage["emergency"]["reasons"]
    assert any(m["kind"] == "red_alert" and "Hawa" in m["body"]
               for m in _phone(stage, "worker")["messages"])


def test_a_red_sign_raises_one_whoever_she_is(client, db, auth):
    """The plain case, kept beside the other two so the rule reads whole."""
    memuna = db.query(Patient).filter(Patient.name == "Memuna Iddris").one()
    assert _stage(client, auth, memuna)["patient"]["risk"] != "red"
    session_id = _answered_call(client, auth, memuna)
    body = _press(client, auth, session_id, "1")       # yes to bleeding
    for _ in range(8):
        if _keys(body) == ["birth_plan"]:
            break
        body = _press(client, auth, session_id, "2")
    _press(client, auth, session_id, "1")

    stage = _stage(client, auth, memuna)
    assert stage["emergency"] is not None
    assert "sign.bleeding" in stage["emergency"]["reasons"]
