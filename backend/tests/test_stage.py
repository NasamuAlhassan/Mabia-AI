"""The demo stage.

One page, four handsets, one woman's story from the routine call to the
facility being warned. These tests walk that story the way the page does, and
each one holds the stage to the thing that would make it a lie if it broke:
that what it shows is what the real flow did, to the real rows, in order.

Nothing here touches the network. Where a clip has to be made, a stand-in for
the language service makes it.
"""
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "stage.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import events as ev  # noqa: E402
from app import settings_store as store  # noqa: E402
from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (CallSession, Dispatch, Driver, Emergency, Event,  # noqa: E402
                        Message, Patient, Phrase, User)

CHO = "+233200000001"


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
def _no_language_service(monkeypatch):
    """No service is configured unless a test stands one up, and nothing may
    reach the network either way."""
    from app.language import tekyerema

    for name in ("TEKYEREMA_URL", "GHANANLP_API_KEY", "ALLOW_UNREVIEWED_AUDIO",
                 "DEMO_MODE"):
        monkeypatch.delenv(name, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached for the network")
    monkeypatch.setattr(tekyerema.httpx, "post", refuse)
    monkeypatch.setattr(tekyerema.httpx, "get", refuse)
    monkeypatch.setattr(tekyerema.httpx, "stream", refuse)


def _woman(db, name):
    return db.query(Patient).filter(Patient.name == name).one()


def _stage(client, auth, patient=None):
    r = client.get("/api/simulator/stage", headers=auth,
                   params={"patient_id": patient.id} if patient else None)
    assert r.status_code == 200, r.text
    return r.json()


def _phone(stage, slot):
    return next(p for p in stage["phones"] if p["slot"] == slot)


def _call(client, auth, patient):
    r = client.post("/api/simulator/call", headers=auth,
                    json={"patient_id": patient.id})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def _press(client, auth, session_id, digit=None):
    r = client.post("/api/simulator/press", headers=auth,
                    json={"session_id": session_id, "digit": digit})
    assert r.status_code == 200, r.text
    return r.json()


def _keys(body):
    return [part["key"] for part in body["turn"]["parts"]]


def _sentences(stage):
    return [item["text"] for item in stage["timeline"]]


# ------------------------------------------------------------ the layout


def test_the_stage_lays_out_four_handsets_for_one_woman(client, db, auth):
    stage = _stage(client, auth)

    assert stage["enabled"] is True
    assert stage["demo"] is False, "a database that does not seed is not a demo"
    assert len(stage["patients"]) == 22
    assert set(stage["patients"][0]) == {
        "id", "name", "village", "weeks", "language", "language_label",
        "risk", "has_open_emergency"}

    # Amina is seeded with an emergency already open, so the story does not
    # start with her: it starts with a quiet record and a routine call.
    assert stage["patient"]["name"] == "Hawa Sulemana"
    assert stage["patient"]["language_label"] == "Dagbani"
    assert stage["patient"]["weeks"] == 36
    assert stage["emergency"] is None

    assert [p["slot"] for p in stage["phones"]] == [
        "mother", "family", "driver", "worker"]
    mother, family, driver, worker = stage["phones"]
    assert mother["phone"] == stage["patient"]["phone"]
    assert mother["detail"] == "Kpale, 36 weeks"
    assert family["name"] == "Fati Sulemana"
    assert family["detail"] == "Mother, emergency contact"
    # A car outranks a motorking in her own village.
    assert driver["name"] == "Alhassan Yakubu" and driver["detail"] == "Car, Kpale"
    assert worker["phone"] == CHO and worker["detail"] == "CHPS worker"
    for phone in stage["phones"]:
        assert phone["call"] is None and phone["last_call"] is None
        assert isinstance(phone["messages"], list)

    assert stage["desk"]["name"] == "Kpale CHPS Compound"
    assert stage["audio"] == {"language": "dagbani", "ready": stage["audio"]["ready"],
                              "total": stage["audio"]["total"], "warming": False,
                              "voice": "none", "error": None}
    assert stage["audio"]["total"] > 15


def test_a_woman_with_an_open_case_can_still_be_chosen(client, db, auth):
    amina = _woman(db, "Amina Fuseini")
    stage = _stage(client, auth, amina)

    assert stage["patient"]["id"] == amina.id
    assert stage["emergency"]["status"] == "pending_validation"
    assert _phone(stage, "family")["detail"] == "Husband, decides"
    # The man she named herself, ahead of the car.
    assert _phone(stage, "driver")["name"] == "Iddrisu Mohammed"
    # The alert the seed raised is on the worker's own handset.
    alerts = [m for m in _phone(stage, "worker")["messages"]
              if m["kind"] == "red_alert"]
    assert alerts and "Amina" in alerts[0]["body"]
    assert any("Emergency raised" in text for text in _sentences(stage))


def test_the_stage_is_scoped_like_every_other_record(client, db, auth):
    assert client.get("/api/simulator/stage").status_code == 401
    r = client.get("/api/simulator/stage", headers=auth,
                   params={"patient_id": "nobody"})
    assert r.status_code == 404

    from app.models import Facility
    from app.security import hash_pin
    elsewhere = Facility(name="Elsewhere CHPS", community="Elsewhere",
                         region="Volta", phone="+233200000777")
    db.add(elsewhere)
    db.flush()
    db.add(User(name="Outsider", phone="+233200000778",
                pin_hash=hash_pin("4321"), role="cho",
                facility_id=elsewhere.id))
    db.commit()
    token = client.post("/api/auth/login", json={
        "phone": "+233200000778", "pin": "4321"}).json()["token"]
    outsider = {"Authorization": "Bearer " + token}

    theirs = _stage(client, outsider)
    assert theirs["patients"] == [] and theirs["patient"] is None
    amina = _woman(db, "Amina Fuseini")
    for path, body in (("/api/simulator/call", {"patient_id": amina.id}),
                       ("/api/simulator/flash", {"patient_id": amina.id}),
                       ("/api/simulator/warm", {"patient_id": amina.id})):
        assert client.post(path, headers=outsider, json=body).status_code == 404
    r = client.get("/api/simulator/stage", headers=outsider,
                   params={"patient_id": amina.id})
    assert r.status_code == 404


# ------------------------------------------------------------- the story


def test_a_check_in_call_is_placed_for_one_woman_only(client, db, auth):
    """The scheduler rings everyone due. The stage rings the one chosen."""
    zeinab = _woman(db, "Zeinab Mahama")
    before = db.query(CallSession).count()
    session_id = _call(client, auth, zeinab)
    db.expire_all()
    assert db.query(CallSession).count() == before + 1

    call = db.get(CallSession, session_id)
    assert call.purpose == "outreach" and call.include_diet is False
    assert call.contact_id is None, "a demo call used up a scheduled contact"

    mother = _phone(_stage(client, auth, zeinab), "mother")
    assert mother["call"]["session_id"] == session_id
    assert mother["call"]["ringing"] is True and mother["call"]["turn"] is None
    assert mother["call"]["caller"] == "Mabia"

    # One call per handset.
    r = client.post("/api/simulator/call", headers=auth,
                    json={"patient_id": zeinab.id})
    assert r.status_code == 409


def test_each_turn_says_what_is_spoken_what_it_means_and_which_keys_count(
        client, db, auth):
    zeinab = _woman(db, "Zeinab Mahama")
    session_id = _phone(_stage(client, auth, zeinab), "mother")["call"]["session_id"]

    body = _press(client, auth, session_id)            # she picks up
    turn = body["turn"]
    assert _keys(body) == ["greet_consent"]
    assert turn["expects"] == "digit" and turn["ended"] is False
    assert turn["options"] == [
        {"digit": "1", "label": "Yes, I can talk"},
        {"digit": "2", "label": "Call me later"},
        {"digit": "9", "label": "Speak to a nurse"}]
    # Everything the old panel read is still there.
    for field in ("xml", "spoken", "english", "options", "connecting",
                  "state", "ended", "outcome"):
        assert field in body
    assert body["options"] == ["1", "2", "9"]

    body = _press(client, auth, session_id, "1")       # yes, a good time
    assert _keys(body) == ["escape_hint", "danger_bleeding"]
    bleeding = body["turn"]["parts"][1]
    # The Dagbani recording that ships with the build: heard in Dagbani,
    # glossed in English, and playable on a real call too.
    assert any(ch in bleeding["text"] for ch in "ɛɣŋʒɔ")
    assert "bleeding" in bleeding["english"].lower()
    assert bleeding["audio_url"] == "/api/simulator/audio/dagbani/danger_bleeding"
    assert bleeding["voice"] == "reviewed" and bleeding["held_back"] is False
    # No clip and no service configured: nothing to play, and it says so.
    hint = body["turn"]["parts"][0]
    assert hint["audio_url"] is None and hint["voice"] is None
    assert hint["held_back"] is False
    assert body["turn"]["options"][0] == {"digit": "1", "label": "Yes"}

    # A reload mid-call redraws the same turn.
    again = _phone(_stage(client, auth, zeinab), "mother")["call"]
    assert again["ringing"] is False and again["state"] == "danger"
    assert again["turn"] == body["turn"]


def test_a_red_answer_reaches_the_worker_and_nobody_else(client, db, auth):
    zeinab = _woman(db, "Zeinab Mahama")
    session_id = _phone(_stage(client, auth, zeinab), "mother")["call"]["session_id"]

    _press(client, auth, session_id, "1")              # yes to bleeding
    for _ in range(4):                                 # no to the other four
        body = _press(client, auth, session_id, "2")
    assert _keys(body) == ["birth_plan"]
    assert body["turn"]["options"][1] == {"digit": "2", "label": "Not yet"}

    body = _press(client, auth, session_id, "1")
    assert body["turn"]["ended"] is True and body["turn"]["outcome"] == "completed"
    assert body["turn"]["expects"] == "none" and body["turn"]["options"] == []
    assert "red_closing" in _keys(body) and "closing" not in _keys(body)

    stage = _stage(client, auth, zeinab)
    assert stage["emergency"]["status"] == "pending_validation"
    assert "sign.bleeding" in stage["emergency"]["reasons"]
    assert stage["patient"]["risk"] == "red"

    mother, family, driver, worker = stage["phones"]
    assert mother["call"] is None
    assert mother["last_call"]["outcome"] == "completed"
    alert = worker["messages"][0]
    assert alert["kind"] == "red_alert" and alert["body"].startswith("RED: Zeinab")
    # The gate: nobody else has been told, and nobody has been rung.
    assert family["messages"] == [] and driver["messages"] == []
    assert driver["call"] is None
    # She was told a person would call, not that a text would follow.
    assert mother["messages"] == []

    story = _sentences(stage)
    assert "She said yes to bleeding." in story
    assert "She said no to fever." in story
    assert any(text.startswith("Emergency raised for Zeinab") for text in story)
    assert any(text.startswith("Text to Fatima Abdulai") for text in story)
    # Newest first.
    times = [item["at"] for item in stage["timeline"]]
    assert times == sorted(times, reverse=True)


def test_confirming_tells_the_family_and_rings_the_first_driver(client, db, auth):
    zeinab = _woman(db, "Zeinab Mahama")
    emergency = _stage(client, auth, zeinab)["emergency"]
    r = client.post("/api/emergencies/{}/validate".format(emergency["id"]),
                    headers=auth)
    assert r.status_code == 200

    stage = _stage(client, auth, zeinab)
    family, driver = _phone(stage, "family"), _phone(stage, "driver")
    assert family["name"] == "Abu Mahama"
    assert [m["kind"] for m in family["messages"]] == ["circle_alert"]
    assert "health centre now" in family["messages"][0]["body"]

    assert driver["name"] == "Alhassan Yakubu"
    assert driver["call"]["purpose"] == "driver" and driver["call"]["ringing"]
    assert [m["kind"] for m in driver["messages"]] == ["dispatch"]
    assert stage["emergency"]["status"] == "dispatching"
    assert any("confirmed the emergency" in text for text in _sentences(stage))


def test_a_driver_who_declines_passes_the_call_to_the_next(client, db, auth):
    zeinab = _woman(db, "Zeinab Mahama")
    first = _phone(_stage(client, auth, zeinab), "driver")["call"]["session_id"]

    body = _press(client, auth, first)                 # he picks up
    assert _keys(body) == ["driver_request"]
    # He can accept or decline. He is not offered a nurse.
    assert body["turn"]["options"] == [
        {"digit": "1", "label": "Accept the trip"},
        {"digit": "2", "label": "Cannot go"}]
    assert body["options"] == ["1", "2"]

    body = _press(client, auth, first, "2")
    assert body["turn"]["ended"] is True and body["turn"]["outcome"] == "declined"

    stage = _stage(client, auth, zeinab)
    driver = _phone(stage, "driver")
    assert driver["name"] == "Iddrisu Mohammed", "the handset did not change hands"
    assert driver["call"]["ringing"] is True
    assert "Alhassan Yakubu cannot come, so the next driver is being rung." \
        in _sentences(stage)


def test_a_driver_who_never_picks_up_is_passed_over(client, db, auth):
    """Ring-out. There was no way to make a simulator handset not answer."""
    zeinab = _woman(db, "Zeinab Mahama")
    second = _phone(_stage(client, auth, zeinab), "driver")["call"]["session_id"]

    r = client.post("/api/simulator/hangup", headers=auth,
                    json={"session_id": second, "reason": "no_answer"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "outcome": "dropped"}

    db.expire_all()
    iddrisu = db.query(Driver).filter(Driver.name == "Iddrisu Mohammed").one()
    dispatch = (db.query(Dispatch)
                  .filter(Dispatch.driver_id == iddrisu.id,
                          Dispatch.emergency_id == db.get(
                              CallSession, second).emergency_id).one())
    assert dispatch.status == "no_answer"

    # Both of Kpale's own drivers have now been tried, so the cascade looks
    # to the next village: a motorking before a motorbike, and of the two
    # motorkings the one who has come more often when asked.
    stage = _stage(client, auth, zeinab)
    driver = _phone(stage, "driver")
    assert driver["name"] == "Yussif Neindow" and driver["call"]["ringing"]
    story = _sentences(stage)
    assert "Iddrisu Mohammed did not answer." in story
    assert "Iddrisu Mohammed did not answer, so the next driver is being rung." \
        in story

    # Hanging up a call that is already over changes nothing.
    again = client.post("/api/simulator/hangup", headers=auth,
                        json={"session_id": second, "reason": "hung_up"})
    assert again.json() == {"ok": True, "outcome": "dropped"}


def test_a_driver_who_accepts_warns_the_facility(client, db, auth):
    zeinab = _woman(db, "Zeinab Mahama")
    third = _phone(_stage(client, auth, zeinab), "driver")["call"]["session_id"]
    _press(client, auth, third)
    body = _press(client, auth, third, "1")
    assert body["turn"]["outcome"] == "accepted"
    assert _keys(body) == ["driver_accepted"]

    stage = _stage(client, auth, zeinab)
    assert stage["emergency"]["status"] == "transporting"
    assert stage["emergency"]["facility_notified_at"]
    desk = stage["desk"]["messages"]
    assert [m["kind"] for m in desk] == ["facility"]
    assert "Prepare now" in desk[0]["body"]

    driver = _phone(stage, "driver")
    assert driver["name"] == "Yussif Neindow" and driver["call"] is None
    assert driver["last_call"]["outcome"] == "accepted"
    story = _sentences(stage)
    assert "Yussif Neindow accepted and is on the way." in story
    assert any("was told she is coming" in text for text in story)


def test_the_facility_board_keeps_her_once_she_has_arrived(client, db, auth):
    """The board has an Arrived section, and the API never sent it a row."""
    zeinab = _woman(db, "Zeinab Mahama")
    emergency = _stage(client, auth, zeinab)["emergency"]
    r = client.post("/api/facility/{}/arrived".format(emergency["id"]),
                    headers=auth)
    assert r.status_code == 200

    rows = client.get("/api/facility/inbound", headers=auth).json()["inbound"]
    hers = [row for row in rows if row["id"] == emergency["id"]]
    assert hers and hers[0]["status"] == "arrived", \
        "recording her arrival removed her from the board"
    assert hers[0]["arrived_at"] and hers[0]["driver"]["name"] == "Yussif Neindow"

    r = client.post("/api/emergencies/{}/outcome".format(emergency["id"]),
                    headers=auth, json={"outcome": "care_received", "note": ""})
    assert r.status_code == 200
    rows = client.get("/api/facility/inbound", headers=auth).json()["inbound"]
    assert not [row for row in rows if row["id"] == emergency["id"]]

    stage = _stage(client, auth, zeinab)
    assert stage["emergency"] is None
    story = _sentences(stage)
    assert "Zeinab arrived at Kpale CHPS Compound." in story
    assert "Outcome recorded: she received care. The case is closed." in story


# ------------------------------------------------------------ hanging up


def test_hanging_up_mid_call_keeps_what_she_had_already_said(client, db, auth):
    hawa = _woman(db, "Hawa Sulemana")
    session_id = _call(client, auth, hawa)
    _press(client, auth, session_id)
    _press(client, auth, session_id, "1")              # a good time
    _press(client, auth, session_id, "1")              # yes, bleeding

    r = client.post("/api/simulator/hangup", headers=auth,
                    json={"session_id": session_id, "reason": "hung_up"})
    assert r.json() == {"ok": True, "outcome": "dropped"}

    stage = _stage(client, auth, hawa)
    assert stage["emergency"] is not None, \
        "she reported bleeding, hung up, and nobody was told"
    assert "sign.bleeding" in stage["emergency"]["reasons"]
    assert "Hawa hung up." in _sentences(stage)
    assert _phone(stage, "mother")["call"] is None


def test_a_call_nobody_answers_is_an_attempt_and_nothing_more(client, db, auth):
    memuna = _woman(db, "Memuna Iddris")
    session_id = _call(client, auth, memuna)
    r = client.post("/api/simulator/hangup", headers=auth,
                    json={"session_id": session_id, "reason": "no_answer"})
    assert r.json() == {"ok": True, "outcome": "dropped"}

    db.expire_all()
    attempts = [e for e in ev.load(db, memuna.id)
                if e.event_type == ev.CALL_ATTEMPTED
                and (e.payload or {}).get("session") == session_id]
    assert len(attempts) == 1 and attempts[0].payload["outcome"] == "unreachable"

    stage = _stage(client, auth, memuna)
    assert stage["emergency"] is None
    assert _phone(stage, "mother")["last_call"]["outcome"] == "dropped"
    assert "Memuna did not answer." in _sentences(stage)


def test_a_handset_that_is_not_on_this_screen_cannot_be_driven(client, db, auth):
    for path in ("/api/simulator/press", "/api/simulator/hangup"):
        r = client.post(path, headers=auth, json={"session_id": "no-such-call"})
        assert r.status_code == 404 and r.json() == {"detail": "No such call"}

    # A call placed through a real provider is somebody's real handset.
    memuna = _woman(db, "Memuna Iddris")
    db.add(CallSession(id="stage-real-call", patient_id=memuna.id,
                       direction="outbound", phone=memuna.phone,
                       provider="africastalking", purpose="outreach",
                       state="greet", answers={}, transcript=[]))
    db.commit()
    r = client.post("/api/simulator/hangup", headers=auth,
                    json={"session_id": "stage-real-call"})
    assert r.status_code == 404
    db.expire_all()
    assert db.get(CallSession, "stage-real-call").ended_at is None
    db.delete(db.get(CallSession, "stage-real-call"))
    db.commit()


# ------------------------------------------------------- the promised text


def test_she_is_sent_the_text_the_closing_line_promises(client, db, auth):
    """"We will send the date by message" was said on every call. None was."""
    memuna = _woman(db, "Memuna Iddris")
    session_id = _call(client, auth, memuna)
    _press(client, auth, session_id)
    _press(client, auth, session_id, "1")
    for _ in range(4):          # twelve weeks: fetal movement is not asked
        body = _press(client, auth, session_id, "2")
    assert _keys(body) == ["birth_plan"]
    body = _press(client, auth, session_id, "1")
    assert "closing" in _keys(body) and body["turn"]["outcome"] == "completed"

    stage = _stage(client, auth, memuna)
    inbox = _phone(stage, "mother")["messages"]
    assert [m["kind"] for m in inbox] == ["visit_reminder"]
    assert inbox[0]["body"].startswith("Mabia: thank you for talking with us")
    assert "Your next visit is on " in inbox[0]["body"]
    assert any(text.startswith("Text to Memuna Iddris: Mabia: thank you")
               for text in _sentences(stage))

    # A late keypress, or the provider retrying its last webhook, replays the
    # goodbye. It must not text her again.
    _press(client, auth, session_id, "1")
    db.expire_all()
    sent = (db.query(Message)
              .filter(Message.patient_id == memuna.id,
                      Message.kind == "visit_reminder").count())
    assert sent == 1


# ------------------------------------------------------------ the hotline


def test_a_flash_is_rung_back_at_once(client, db, auth):
    rahma = _woman(db, "Rahma Osman")
    r = client.post("/api/simulator/flash", headers=auth,
                    json={"patient_id": rahma.id})
    assert r.status_code == 200
    session_id = r.json()["session_id"]

    call = _phone(_stage(client, auth, rahma), "mother")["call"]
    assert call["session_id"] == session_id and call["purpose"] == "hotline"

    body = _press(client, auth, session_id)
    assert _keys(body) == ["hotline_greet", "hotline_menu"]
    assert [o["label"] for o in body["turn"]["options"]] == [
        "This is an emergency", "I need transport", "Speak to a nurse"]

    r = client.post("/api/simulator/flash", headers=auth,
                    json={"patient_id": rahma.id})
    assert r.status_code == 409


def test_asking_for_transport_twice_tells_her_worker_once(client, db, auth):
    """Pressing 2 again is what waiting looks like on a handset. Each press
    used to text the health worker afresh."""
    rahma = _woman(db, "Rahma Osman")
    session_id = _phone(_stage(client, auth, rahma), "mother")["call"]["session_id"]

    def told():
        db.expire_all()
        return (db.query(Message)
                  .filter(Message.patient_id == rahma.id,
                          Message.body.contains("asked for transport")).count(),
                db.query(Event)
                  .filter(Event.patient_id == rahma.id,
                          Event.event_type == ev.TRANSPORT_REQUESTED).count())

    before = told()
    body = _press(client, auth, session_id, "2")
    assert _keys(body) == ["driver_connecting"]
    ringing = body["turn"]["connecting"]
    assert [c["role"] for c in ringing] == ["driver"] * len(ringing)
    assert ringing[0]["name"] == "Alhassan Yakubu"
    assert body["turn"]["expects"] == "none"
    assert told() == (before[0] + 1, before[1] + 1)

    again = _press(client, auth, session_id, "2")
    assert again["turn"]["connecting"] == ringing, "the same drivers, in order"
    assert told() == (before[0] + 1, before[1] + 1), \
        "a second press told her health worker a second time"

    # The dialled leg is on her handset for as long as the call is up.
    call = _phone(_stage(client, auth, rahma), "mother")["call"]
    assert call["turn"]["connecting"] == ringing

    r = client.post("/api/simulator/hangup", headers=auth,
                    json={"session_id": session_id, "reason": "hung_up",
                          "answered": True})
    assert r.status_code == 200 and r.json()["ok"] is True
    # Whether the driver picked up is the stage's to say, and is told as such.
    assert ("Rahma was put through and they spoke. The call has ended."
            in _sentences(_stage(client, auth, rahma)))


def test_a_call_put_through_to_a_nurse_ends_with_her_worker_told(client, db, auth):
    """After a dial no further key ever comes. The alert that covers it could
    only be reached by a real network hanging up."""
    rahma = _woman(db, "Rahma Osman")
    session_id = _call(client, auth, rahma)
    _press(client, auth, session_id)
    body = _press(client, auth, session_id, "9")
    assert _keys(body) == ["nurse_connecting"]
    assert body["turn"]["connecting"] == [
        {"name": "Sister Ayisha", "phone": "+233200000003", "role": "nurse"}]

    before = db.query(Message).filter(Message.patient_id == rahma.id).count()
    client.post("/api/simulator/hangup", headers=auth,
                json={"session_id": session_id, "reason": "hung_up"})
    db.expire_all()
    newest = (db.query(Message).filter(Message.patient_id == rahma.id)
                .order_by(Message.created_at.desc()).first())
    assert db.query(Message).filter(
        Message.patient_id == rahma.id).count() == before + 1
    assert "was put through to a nurse" in newest.body


# ------------------------------------------------------------------ USSD


def test_the_workers_handset_reads_her_own_caseload_over_ussd(client, db, auth):
    def screen(text):
        r = client.post("/api/simulator/ussd", headers=auth,
                        json={"session_id": "demo-1", "text": text})
        assert r.status_code == 200, r.text
        return r.json()

    first = screen("")
    assert first["ended"] is False and first["text"].startswith("Mabia")
    assert "1. Red cases" in first["text"] and "CON" not in first["text"]

    reds = screen("1")
    assert reds["ended"] is False and "Amina" in reds["text"]

    detail = screen("1*1")
    assert detail["ended"] is True and "Call 0" in detail["text"]

    assert screen("7") == {"text": "Not a valid choice.", "ended": True}


# ----------------------------------------------------- a real provider


def test_the_stage_stands_down_when_calls_would_reach_real_handsets(
        client, db, auth):
    memuna = _woman(db, "Memuna Iddris")
    store.set_value(db, "telephony_provider", store.AFRICASTALKING)
    db.commit()
    try:
        assert _stage(client, auth) == {"enabled": False,
                                        "provider": "africastalking"}
        calls = db.query(CallSession).count()
        for path in ("/api/simulator/call", "/api/simulator/flash"):
            r = client.post(path, headers=auth, json={"patient_id": memuna.id})
            assert r.status_code == 409
        assert db.query(CallSession).count() == calls, \
            "the demo page placed a call through a real provider"
        assert client.post("/api/simulator/reset",
                           headers=auth).status_code == 403
    finally:
        store.set_value(db, "telephony_provider", store.SIMULATOR)
        db.commit()


# ------------------------------------------------------------------ voice


class _Borrowed:
    """The tests' one session, lent to a background job that would otherwise
    open its own and close it when done."""

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def close(self):
        pass


@pytest.fixture(scope="module", autouse=True)
def _clips_made_here_are_removed():
    """The audio sandbox is shared by the whole run. What this file makes in
    it would otherwise be found by tests that count clips."""
    yield
    import shutil
    from app.language import pipeline
    for language in ("ewe", "twi"):
        shutil.rmtree(pipeline.AUDIO_ROOT / language, ignore_errors=True)
        shutil.rmtree(pipeline.machine_root() / language, ignore_errors=True)


@pytest.fixture
def space(monkeypatch, db):
    """A stand-in for the language service. No network."""
    from app.language import tekyerema
    from app.language.khaya import LanguageResult
    from tests.conftest import wav

    monkeypatch.setenv("TEKYEREMA_URL", "https://space.test")
    seen = {"translate": [], "speak": [], "open_transaction": [], "down": False}
    gone = "Tekyerema is unavailable: could not reach https://space.test (ConnectError)"

    def translate(text, language, timeout=None):
        seen["translate"].append((text, language, timeout))
        seen["open_transaction"].append(db.in_transaction())
        if seen["down"]:
            return LanguageResult(False, provider="tekyerema", error=gone)
        return LanguageResult(True, text="[{}] {}".format(language, text),
                              provider="tekyerema")

    def synthesise(text, language, timeout=None):
        seen["speak"].append((text, language, timeout))
        seen["open_transaction"].append(db.in_transaction())
        if seen["down"]:
            return LanguageResult(False, provider="tekyerema", error=gone)
        return LanguageResult(True, audio=wav(), provider="tekyerema")

    monkeypatch.setattr(tekyerema, "translate", translate)
    monkeypatch.setattr(tekyerema, "synthesise", synthesise)
    return seen


def _clip(client, auth, language, key):
    return client.get("/api/simulator/audio/{}/{}".format(language, key),
                      headers=auth)


def test_a_missing_clip_is_made_once_and_then_served_from_disk(
        client, db, auth, space):
    from app.language import pipeline, tekyerema
    from app.telephony import ivr, turns
    from tests.conftest import wav

    assert pipeline.clip_on_disk("ewe", "danger_fever") is None
    r = _clip(client, auth, "ewe", "danger_fever")
    assert r.status_code == 200, r.text
    assert r.content == wav() and r.headers["content-type"] == "audio/wav"
    assert r.headers["x-mabia-voice"] == "machine"

    # Translated, then spoken, once each, and with the patience of someone
    # waiting at a screen rather than of a batch job.
    assert len(space["translate"]) == 1 and len(space["speak"]) == 1
    assert space["translate"][0][2] == tekyerema.INTERACTIVE_TIMEOUT
    assert space["speak"][0][2] == tekyerema.INTERACTIVE_TIMEOUT
    assert space["speak"][0][0].startswith("[ewe] Do you have a fever?")

    again = _clip(client, auth, "ewe", "danger_fever")
    assert again.status_code == 200 and again.content == wav()
    assert len(space["translate"]) == 1 and len(space["speak"]) == 1, \
        "the clip was made a second time instead of being read from disk"

    # Stored exactly as the batch job stores a machine clip.
    db.expire_all()
    phrase = (db.query(Phrase)
                .filter(Phrase.language == "ewe", Phrase.key == "danger_fever").one())
    assert phrase.audio_source == "tekyerema_tts"
    # In the machine folder, never beside the recordings that ship.
    assert phrase.audio_path == "_machine/ewe/danger_fever.wav"
    assert pipeline.recording_on_disk("ewe", "danger_fever") is None
    assert pipeline.in_machine_folder(pipeline.clip_on_disk("ewe", "danger_fever"))
    assert phrase.status == "translated" and phrase.provider == "tekyerema"
    assert pipeline.status(db, "ewe")["held_back"] == 1

    # Which is why a real call still reads her the English.
    said = "Do you have a fever? Press 1 for yes, 2 for no."
    assert ivr.say_or_play(db, "", "ewe", "danger_fever", said).startswith("<Say>")

    # And why the stage, which does play it, says what it is playing.
    part = turns.parts(db, "ewe", "<Response><Say>{}</Say></Response>".format(said))[0]
    assert part["key"] == "danger_fever" and part["text"].startswith("[ewe] ")
    assert part["audio_url"] == "/api/simulator/audio/ewe/danger_fever"
    assert part["voice"] == "machine" and part["held_back"] is True

    # Once a person has read the wording it is an ordinary clip everywhere.
    phrase.status = "reviewed"
    db.commit()
    part = turns.parts(db, "ewe", "<Response><Say>{}</Say></Response>".format(said))[0]
    assert part["voice"] == "reviewed" and part["held_back"] is False
    assert "<Play" in ivr.say_or_play(db, "", "ewe", "danger_fever", said)
    assert _clip(client, auth, "ewe", "danger_fever").headers["x-mabia-voice"] == "reviewed"
    phrase.status = "translated"
    db.commit()


def test_no_transaction_is_held_open_while_the_service_is_asked(
        client, db, auth, space):
    """A slow Space must not hold a lock a keypress is waiting for."""
    assert _clip(client, auth, "ewe", "danger_convulsions").status_code == 200
    assert space["open_transaction"] == [False, False]


def test_a_line_that_can_be_made_is_offered_before_it_exists(client, db, auth, space):
    from app.language import pipeline
    from app.telephony import turns

    assert pipeline.clip_on_disk("ewe", "birth_plan") is None
    part = turns.parts(db, "ewe", '<Response><Say>{}</Say></Response>'.format(
        "Have you set aside money, arranged transport, and found someone to "
        "give blood? Press 1 for yes, 2 for not yet."))[0]
    assert part["key"] == "birth_plan"
    assert part["audio_url"] == "/api/simulator/audio/ewe/birth_plan"
    assert part["voice"] == "machine" and part["held_back"] is True
    assert space["speak"] == [], "describing a turn made a clip"


def test_only_lines_of_the_script_in_languages_we_speak_are_served(
        client, db, auth, space):
    assert client.get("/api/simulator/audio/ewe/danger_fever").status_code == 401
    for language, key in (("ewe", "not_a_line"), ("ewe", "consent"),
                          ("english", "closing"), ("klingon", "closing"),
                          ("ewe", "..%2F..%2Fmabia"), ("gonja", "closing")):
        r = _clip(client, auth, language, key)
        assert r.status_code == 404, (language, key, r.status_code)
    assert space["speak"] == [] and space["translate"] == []


def test_a_recording_already_on_disk_needs_no_service_at_all(client, db, auth):
    """No Space configured. The Dagbani take that ships is still served."""
    r = _clip(client, auth, "dagbani", "danger_bleeding")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
    assert r.headers["x-mabia-voice"] == "reviewed"
    # And a line with no clip and nobody to make one is simply not there.
    assert _clip(client, auth, "frafra", "danger_fever").status_code == 404


def test_a_service_that_is_down_is_a_503_and_leaves_nothing_behind(
        client, db, auth, space):
    from app.language import pipeline

    space["down"] = True
    r = _clip(client, auth, "ewe", "reschedule")
    assert r.status_code == 503
    assert "unavailable" in r.json()["detail"].lower()
    assert pipeline.clip_on_disk("ewe", "reschedule") is None
    db.expire_all()
    phrase = (db.query(Phrase)
                .filter(Phrase.language == "ewe", Phrase.key == "reschedule").one())
    assert phrase.audio_path is None and "unavailable" in phrase.error.lower()


# ---------------------------------------------------------------- warm-up


@pytest.fixture
def inline_warmup(monkeypatch, db):
    """Run the background job in the test's own thread, on its own session."""
    from app.language import warmup

    started = []

    def spawn(job):
        started.append(job)
        job()
    monkeypatch.setattr(warmup, "spawn", spawn)
    monkeypatch.setattr(warmup, "WORKERS", 1)
    monkeypatch.setattr(warmup, "session_factory", lambda: _Borrowed(db))
    monkeypatch.setattr(warmup, "_JOBS", {})
    monkeypatch.setattr(warmup, "_QUEUE", [])
    monkeypatch.setattr(warmup, "_RUNNER", {"alive": False})
    return started


def _speaks(db, name, language):
    woman = _woman(db, name)
    woman.language = language
    db.commit()
    return woman


def test_warming_up_prepares_every_line_her_call_can_say(
        client, db, auth, space, inline_warmup):
    from app.language import pipeline, warmup

    rahma = _speaks(db, "Rahma Osman", "ewe")
    before = _stage(client, auth, rahma)["audio"]
    assert before["voice"] == "tekyerema" and before["warming"] is False
    assert 0 < before["ready"] < before["total"]

    r = client.post("/api/simulator/warm", headers=auth,
                    json={"patient_id": rahma.id})
    assert r.status_code == 200, r.text
    audio = r.json()
    assert audio == {"language": "ewe", "ready": before["total"],
                     "total": before["total"], "warming": False,
                     "voice": "tekyerema", "error": None}
    assert _stage(client, auth, rahma)["audio"] == audio

    lines = warmup.lines_for(db, rahma)
    assert lines[:3] == ["greet_consent", "escape_hint", "danger_bleeding"]
    assert "danger_reduced_fetal_movement" in lines       # 28 weeks
    assert "driver_request" in lines
    for key in lines:
        assert pipeline.clip_on_disk("ewe", key) is not None, key
    # Every clip it made is a machine clip awaiting review.
    sources = {p.audio_source for p in db.query(Phrase).filter(
        Phrase.language == "ewe", Phrase.audio_path.isnot(None)).all()}
    assert sources == {"tekyerema_tts"}

    # Asking again is free: nothing is missing, so nothing is started.
    made = len(space["speak"])
    assert client.post("/api/simulator/warm", headers=auth,
                       json={"patient_id": rahma.id}).json() == audio
    assert len(space["speak"]) == made and len(inline_warmup) == 1

    # Before twenty weeks the baby's movement is not asked about, so it is
    # not prepared for either.
    assert "danger_reduced_fetal_movement" not in warmup.lines_for(
        db, _woman(db, "Memuna Iddris"))


def test_one_language_is_only_ever_warmed_by_one_job(
        client, db, auth, space, inline_warmup, monkeypatch):
    from app.language import warmup

    hawa = _speaks(db, "Hawa Sulemana", "twi")
    monkeypatch.setattr(warmup, "_JOBS", {"twi": {"running": True, "error": None}})
    audio = client.post("/api/simulator/warm", headers=auth,
                        json={"patient_id": hawa.id}).json()
    assert audio["warming"] is True and audio["ready"] == 0
    assert inline_warmup == [], "a second warm-up was started for one language"
    assert space["speak"] == []


def test_a_warm_up_gives_up_on_a_service_that_is_down(
        client, db, auth, space, inline_warmup):
    """Forty lines against a dead service would be forty timeouts."""
    hawa = _speaks(db, "Hawa Sulemana", "twi")
    space["down"] = True
    audio = client.post("/api/simulator/warm", headers=auth,
                        json={"patient_id": hawa.id}).json()
    assert audio["ready"] == 0 and audio["warming"] is False
    assert "unavailable" in audio["error"].lower()
    assert len(space["translate"]) == 1 and space["speak"] == []

    # Nothing to speak a language with: the page is told there is no voice.
    hawa.language = "gonja"
    db.commit()
    quiet = client.post("/api/simulator/warm", headers=auth,
                        json={"patient_id": hawa.id}).json()
    assert quiet["voice"] == "none" and quiet["warming"] is False
    assert len(inline_warmup) == 1


# ------------------------------------------------------------------ reset


def test_only_a_demo_database_may_be_reset(client, db, auth, monkeypatch):
    from app.config import demo_mode

    # Seeding is off in the tests, as it is on a real programme's database.
    assert demo_mode() is False
    patients = db.query(Patient).count()
    r = client.post("/api/simulator/reset", headers=auth)
    assert r.status_code == 403
    assert db.query(Patient).count() == patients

    # DEMO_MODE follows SEED_ON_START unless it is set, and wins when it is.
    monkeypatch.setenv("SEED_ON_START", "1")
    assert demo_mode() is True
    monkeypatch.setenv("DEMO_MODE", "0")
    assert demo_mode() is False


def test_a_database_with_real_people_in_it_is_never_reset(
        client, db, auth, monkeypatch):
    """Saying "demo" is not enough. Seeding is on by default, so a programme
    that never touched a setting says it too; and the provider is a setting
    any worker can change. These two are facts about the data."""
    from app import stage
    from app.models import Facility

    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setattr(stage, "_LAST_RESET", {"at": None})
    patients = db.query(Patient).count()

    def refused(because):
        r = client.post("/api/simulator/reset", headers=auth)
        assert r.status_code == 403 and because in r.json()["detail"], r.text
        assert _stage(client, auth)["demo"] is False
        assert db.query(Patient).count() == patients, "a refused reset deleted"

    # A worker who is not one of the demo's four: this is somebody's staff.
    # (The outsider an earlier test signed up is still here.)
    assert db.query(User).count() == 5
    refused("workers here besides the demo's own")
    outsider = db.query(User).filter(User.phone == "+233200000778").one()
    db.delete(outsider)
    db.delete(db.query(Facility).filter(Facility.phone == "+233200000777").one())
    db.commit()
    assert _stage(client, auth)["demo"] is True

    # One text that ever left through a real provider: there are real people
    # in these records, whatever the provider is set to today.
    sent = Message(to_phone="+233240000001", body="A real text.",
                   kind="alert", provider="africastalking", status="sent")
    db.add(sent)
    db.commit()
    refused("went out through a real provider")
    db.delete(sent)
    db.commit()

    amina = _woman(db, "Amina Fuseini")
    rung = CallSession(id="stage-once-real", patient_id=amina.id,
                       direction="outbound", phone=amina.phone,
                       provider="africastalking", purpose="outreach",
                       state="done", answers={}, transcript=[])
    db.add(rung)
    db.commit()
    refused("went out through a real provider")
    db.delete(rung)
    db.commit()
    assert _stage(client, auth)["demo"] is True


def test_reset_starts_the_story_again_and_keeps_her_signed_in(
        client, db, auth, monkeypatch):
    from app import seed as seedmod
    from app import stage
    from app.language import pipeline
    from app.telephony import ivr

    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setattr(stage, "_LAST_RESET", {"at": None})
    assert _stage(client, auth)["demo"] is True

    # The PINs are hashed before anything is deleted: that half second of
    # arithmetic must not be spent holding the database's one write lock.
    order = []
    hashing = seedmod.worker_pin_hashes

    def hashes_first():
        order.append(("hashed", db.query(Patient).count()))
        return hashing()
    monkeypatch.setattr(seedmod, "worker_pin_hashes", hashes_first)

    worker = db.query(User).filter(User.phone == CHO).one()
    worker_id = worker.id
    ids_before = {p.phone: p.id for p in db.query(Patient).all()}
    # A line a person has reviewed, and one nobody has: both have machine
    # clips on disk from the tests above.
    reviewed = (db.query(Phrase)
                  .filter(Phrase.language == "ewe", Phrase.key == "danger_fever").one())
    reviewed.status, reviewed.reviewed_by = "reviewed", worker_id
    db.commit()
    assert db.query(CallSession).count() > 0 and db.query(Message).count() > 3
    epoch_before = client.get("/api/auth/me", headers=auth).json()["epoch"]

    r = client.post("/api/simulator/reset", headers=auth)
    assert r.status_code == 200 and r.json()["ok"] is True
    # The rebuilt database says it is a different one, which is how a browser
    # knows that the caseload it kept offline is from before.
    epoch_after = r.json()["epoch"]
    assert epoch_after and epoch_after != epoch_before
    assert client.get("/api/health").json()["epoch"] == epoch_after
    db.expire_all()
    assert order == [("hashed", 22)], "the PINs were hashed after the delete"

    # A second reset straight away is refused: in a loop this is a way to
    # keep the demo unusable for everyone else looking at it.
    again = client.post("/api/simulator/reset", headers=auth)
    assert again.status_code == 429
    assert "reset a moment ago" in again.json()["detail"]
    assert 1 <= int(again.headers["retry-after"]) <= stage.RESET_COOLDOWN_SECONDS

    # The seeded caseload, and only that. What this module did to it is
    # gone: the one open emergency is Amina's again, and the only drivers
    # ever asked are the ones in the four months the seed writes.
    assert db.query(CallSession).count() == 0
    past = {e.id for e in db.query(Emergency).filter(Emergency.status == "closed")}
    assert {d.emergency_id for d in db.query(Dispatch).all()} <= past
    assert db.query(User).count() == 4
    assert {p.phone: p.id for p in db.query(Patient).all()} == ids_before
    assert {p.language for p in db.query(Patient).all()} == {
        "dagbani", "hausa", "kusaal", "twi"}
    assert sorted(e.status for e in db.query(Emergency).all()) == (
        ["closed"] * 5 + ["pending_validation"])
    assert [m.kind for m in db.query(Message).all()] == ["red_alert"]

    # The same token, the same worker, and the new database's id.
    me = client.get("/api/auth/me", headers=auth)
    assert me.status_code == 200, "a reset signed the worker out"
    assert me.json()["phone"] == CHO and me.json()["id"] == worker_id
    assert me.json()["epoch"] == epoch_after

    stage = _stage(client, auth)
    assert stage["patient"]["name"] == "Hawa Sulemana"
    assert stage["emergency"] is None
    assert all(p["call"] is None and p["last_call"] is None
               for p in stage["phones"])

    # The script's wording and clips are not the demo's to wipe -- and a clip
    # whose row had been deleted would be re-adopted as one that may play on
    # real calls.
    reviewed = (db.query(Phrase)
                  .filter(Phrase.language == "ewe", Phrase.key == "danger_fever").one())
    assert reviewed.status == "reviewed" and reviewed.reviewed_by == worker_id
    waiting = (db.query(Phrase)
                 .filter(Phrase.language == "ewe", Phrase.key == "closing").one())
    assert waiting.audio_source == "tekyerema_tts"
    assert pipeline.audio_is_held_back(waiting)
    assert ivr.say_or_play(db, "", "ewe", "closing", "Thank you.").startswith("<Say>")
