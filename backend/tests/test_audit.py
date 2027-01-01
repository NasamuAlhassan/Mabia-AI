"""Regression tests for the findings of the December 2026 audit.

Each test states the failure it guards against. See audit/FINDINGS.md for the
finding IDs quoted in the docstrings.
"""
import datetime as dt
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "audit.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Dispatch, Driver, Emergency, Event, Facility,  # noqa: E402
                        Message, Patient, User)
from app.security import hash_pin  # noqa: E402

OUTSIDER_PHONE = "+233209999701"


@pytest.fixture(scope="module")
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    from app.seed import seed
    seed(session)
    far = Facility(name="Far Away CHPS", community="Far", region="Volta")
    session.add(far)
    session.flush()
    session.add(User(name="Outside Worker", phone=OUTSIDER_PHONE, role="nurse",
                     pin_hash=hash_pin("1234"), facility_id=far.id))
    session.commit()
    app.dependency_overrides[get_db] = lambda: session
    yield session
    app.dependency_overrides.clear()
    session.close()


@pytest.fixture(scope="module")
def client(db):
    return TestClient(app)


def _login(client, phone):
    r = client.post("/api/auth/login", json={"phone": phone, "pin": "1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(scope="module")
def auth(client):
    return _login(client, "+233200000001")


@pytest.fixture(scope="module")
def outsider(client):
    return _login(client, OUTSIDER_PHONE)


def _patient(db, name):
    return db.query(Patient).filter(Patient.name == name).one()


# ------------------------------------------------------------- DATA-2


@pytest.mark.parametrize("event_type, payload", [
    ("referral_outcome", {"outcome": "care_received"}),
    ("emergency_raised", {"reasons": ["sign.bleeding"]}),
    ("red_closed", {"outcome": "care_received"}),
])
def test_a_device_cannot_push_what_only_the_server_records(
        client, db, auth, event_type, payload):
    """A pushed care_received cleared her danger signs while the emergency it
    claimed to close was still waiting for a person to confirm it."""
    from app.models import PatientState
    amina = _patient(db, "Amina Fuseini")
    event_id = "audit-server-only-" + event_type
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": event_id, "patient_id": amina.id, "event_type": event_type,
        "payload": payload, "occurred_at": dt.datetime.utcnow().isoformat()}]})
    assert r.status_code == 200
    assert r.json()["accepted"] == 0 and len(r.json()["rejected"]) == 1
    db.expire_all()
    assert db.get(Event, event_id) is None
    assert db.get(PatientState, amina.id).risk_level == "red"


# ------------------------------------------------------------- AUTH-6


@pytest.mark.parametrize("value", [None, "", "dev-secret-change-me"])
def test_the_published_jwt_secret_is_never_used(monkeypatch, value):
    """A deployment without JWT_SECRET accepted tokens signed with a literal
    anyone could read in the source."""
    from app import config
    if value is None:
        monkeypatch.delenv("JWT_SECRET", raising=False)
    else:
        monkeypatch.setenv("JWT_SECRET", value)
    first, second = config._jwt_secret(), config._jwt_secret()
    assert first not in ("", "dev-secret-change-me")
    assert first != second            # random, not a fixed fallback


def test_a_configured_jwt_secret_is_used_as_given(monkeypatch):
    from app import config
    monkeypatch.setenv("JWT_SECRET", "a-real-secret")
    assert config._jwt_secret() == "a-real-secret"


# ------------------------------------------------- TEL-1, TEL-2, AUTH-7


def test_with_a_webhook_token_set_the_webhooks_refuse_requests_without_it(
        client, db, monkeypatch):
    """Nothing identified the sender of a webhook request."""
    from app.telephony import service as tel
    monkeypatch.setenv("WEBHOOK_TOKEN", "s3cret-for-tests")
    form = {"sessionId": "audit-x", "isActive": "1", "direction": "outbound",
            "destinationNumber": "+233240000009"}
    assert client.post("/api/telephony/voice", data=form).status_code == 403
    assert client.post("/api/telephony/voice?token=wrong", data=form).status_code == 403
    assert client.post("/api/telephony/voice?token=s3cret-for-tests",
                       data=form).status_code == 200
    ussd = {"sessionId": "audit-u", "phoneNumber": "+233200000001", "text": "1"}
    assert client.post("/api/telephony/ussd", data=ussd).status_code == 403
    assert client.post("/api/telephony/ussd?token=s3cret-for-tests",
                       data=ussd).status_code == 200
    # The URL handed to the provider for the next keypress carries it.
    assert tel.callback_url(db).endswith("?token=s3cret-for-tests")


def test_an_invented_session_id_cannot_take_over_a_bound_call(client, db):
    """The phone-number fallback rebound calls the provider had already named."""
    from app.models import CallSession
    hawa = _patient(db, "Hawa Sulemana")
    session = CallSession(id="audit-bound-call", patient_id=hawa.id,
                          direction="outbound", phone=hawa.phone,
                          provider="africastalking", purpose="outreach",
                          provider_session_id="AT-genuine-1", state="greet",
                          answers={}, transcript=[])
    db.add(session)
    db.commit()

    r = client.post("/api/telephony/voice", data={
        "sessionId": "made-up-by-anyone", "isActive": "1",
        "direction": "outbound", "destinationNumber": hawa.phone,
        "dtmfDigits": "1"})
    assert "could not be matched" in r.text
    db.expire_all()
    assert db.get(CallSession, "audit-bound-call").provider_session_id == "AT-genuine-1"
    assert db.get(CallSession, "audit-bound-call").state == "greet"


def test_the_simulator_cannot_press_keys_in_a_real_providers_call(client, db, auth):
    """TEL-11: /simulator/press drove an Africa's Talking session."""
    from app.models import CallSession
    zeinab = _patient(db, "Zeinab Mahama")
    db.add(CallSession(id="audit-real-call", patient_id=zeinab.id,
                       direction="outbound", phone=zeinab.phone,
                       provider="africastalking", purpose="outreach",
                       state="greet", answers={}, transcript=[]))
    db.commit()
    r = client.post("/api/simulator/press", headers=auth,
                    json={"session_id": "audit-real-call", "digit": "1"})
    # A real 404 now. It was a 200 carrying {"error": ...}, which a page had
    # to remember to look inside.
    assert r.status_code == 404
    assert r.json() == {"detail": "No such call"}
    db.expire_all()
    assert db.get(CallSession, "audit-real-call").state == "greet"


def test_ussd_lists_only_the_workers_own_caseload(client, db):
    """Posting any worker's number returned every facility's RED list."""
    def screen(phone, text):
        return client.post("/api/telephony/ussd", data={
            "sessionId": "audit-ussd-" + phone + text, "phoneNumber": phone,
            "text": text}).text

    assert "Amina" in screen("+233200000001", "1")
    assert "Amina" not in screen(OUTSIDER_PHONE, "1")
    assert screen("+233200000001", "1*0") == "END Not a valid choice."
    assert screen("+233200000001", "1*-1") == "END Not a valid choice."


# ------------------------------------------------------------- EMG-5


def test_two_confirms_of_one_emergency_alert_the_family_once(db):
    """Two requests that both read 'unconfirmed' both texted the family and
    rang a driver. Simulated with two sessions holding stale copies."""
    from app import services
    from app.models import CareCircleMember
    hawa = _patient(db, "Hawa Sulemana")
    emergency = services.raise_emergency(db, hawa, ["sign.bleeding"], source="visit")
    if not db.query(CareCircleMember).filter(
            CareCircleMember.patient_id == hawa.id,
            CareCircleMember.role == "decision_maker").first():
        db.add(CareCircleMember(patient_id=hawa.id, role="decision_maker",
                                name="Husband", phone="+233240000777",
                                confirmed=True))
    db.commit()
    cho = db.query(User).filter(User.phone == "+233200000001").one()

    first, second = SessionLocal(), SessionLocal()
    try:
        mine = first.get(Emergency, emergency.id)
        theirs = second.get(Emergency, emergency.id)
        assert mine.validated_at is None and theirs.validated_at is None

        services.validate_emergency(first, mine, first.get(User, cho.id))
        first.commit()
        texted = first.query(Message).filter(Message.kind == "circle_alert",
                                             Message.patient_id == hawa.id).count()
        assert texted >= 1

        services.validate_emergency(second, theirs, second.get(User, cho.id))
        second.commit()
        assert second.query(Message).filter(
            Message.kind == "circle_alert",
            Message.patient_id == hawa.id).count() == texted
    finally:
        first.close()
        second.close()


# ------------------------------------------------------ TEL-6, EMG-9


def test_one_scheduler_run_rings_each_woman_at_most_once(client, db, auth):
    """Every overdue contact was its own call: six at once to one woman."""
    from app.models import CallSession
    before = {s.id for s in db.query(CallSession).all()}
    placed = client.post("/api/contacts/run-due", headers=auth).json()["placed"]
    assert placed
    db.expire_all()
    new = [s for s in db.query(CallSession).all()
           if s.id not in before and s.purpose == "outreach"]
    per_woman = {}
    for s in new:
        per_woman[s.patient_id] = per_woman.get(s.patient_id, 0) + 1
    assert max(per_woman.values()) == 1, per_woman


# ------------------------------------------------------------- TEL-7


def test_one_call_counts_as_one_attempt(client, db, auth):
    """Placement, the end of the call and a collected answer each added one,
    so a single 'call me later' left attempts at 3 and retired the contact."""
    from app.models import CallSession, Contact
    zeinab = _patient(db, "Zeinab Mahama")
    contact = (db.query(Contact)
                 .filter(Contact.patient_id == zeinab.id,
                         Contact.status == "pending")
                 .order_by(Contact.due_date).first())
    contact.attempts = 0
    contact.due_date = dt.date.today() - dt.timedelta(days=400)   # first in line
    db.commit()

    client.post("/api/contacts/run-due", headers=auth)
    db.expire_all()
    session = (db.query(CallSession)
                 .filter(CallSession.contact_id == contact.id)
                 .order_by(CallSession.started_at.desc()).first())
    assert db.get(Contact, contact.id).attempts == 1

    _press(client, session.id, zeinab.phone)
    _press(client, session.id, zeinab.phone, "1")     # consents
    _press(client, session.id, zeinab.phone, "1")     # yes to the first sign
    _press(client, session.id, zeinab.phone, active="0")   # then the call drops
    db.expire_all()
    contact = db.get(Contact, contact.id)
    assert contact.attempts == 1
    assert contact.status == "pending"


# ------------------------------------------------------- TEL-8, EMG-10


def test_the_call_session_is_visible_before_the_phone_rings(db, monkeypatch):
    """The callback is another request on another connection; a row that is
    only flushed cannot be found by it, so she heard 'could not be matched'."""
    from app.models import CallSession
    from app.telephony import service as tel
    from app.telephony.simulator import SimulatorProvider

    seen = {}
    original = SimulatorProvider.place_call

    def place_call(self, to, session_hint=None):
        other = SessionLocal()
        try:
            seen["row"] = other.get(CallSession, session_hint) is not None
        finally:
            other.close()
        return original(self, to, session_hint)

    monkeypatch.setattr(SimulatorProvider, "place_call", place_call)
    memuna = _patient(db, "Memuna Iddris")
    tel.start_call(db, phone=memuna.phone, patient_id=memuna.id)
    db.commit()
    assert seen["row"] is True


# ------------------------------------------------------------- EMG-8


def test_the_ten_minute_job_reminds_about_stuck_cases(client, db, auth):
    """The reminder ran only from the daily job, so 'two hours' meant a day."""
    hawa = _patient(db, "Hawa Sulemana")
    case = Emergency(patient_id=hawa.id, reason_codes=["sign.bleeding"],
                     status="dispatching",
                     created_at=dt.datetime.utcnow() - dt.timedelta(hours=5))
    db.add(case)
    db.commit()
    start = db.query(Message).count()
    out = client.post("/api/telephony/run-callbacks", headers=auth).json()
    assert out["stale_emergencies"]["nudged"] >= 1
    assert [t for t in _texts(db, start) if "STILL OPEN" in t and "Hawa" in t]
    db.expire_all()
    case = db.get(Emergency, case.id)
    case.status = "closed"
    db.commit()


# ------------------------------------------- EMG-1, -2, -3, TEL-4, TEL-5


def _hotline_call(client, auth, number):
    """She flashes the hotline and is rung back. Returns the session id."""
    r = client.post("/api/telephony/voice", data={
        "sessionId": "audit-flash-" + number, "isActive": "1",
        "direction": "inbound", "callerNumber": number})
    assert "<Reject/>" in r.text
    placed = client.post("/api/telephony/run-callbacks", headers=auth).json()["placed"]
    return [p for p in placed if p["phone"] == number][0]["session_id"]


def _press(client, session_id, number, digit=None, active="1"):
    data = {"sessionId": session_id, "isActive": active, "direction": "outbound",
            "destinationNumber": number}
    if digit is not None:
        data["dtmfDigits"] = digit
    return client.post("/api/telephony/voice", data=data).text


def _texts(db, since):
    db.expire_all()
    return [m.body for m in db.query(Message).order_by(Message.created_at).all()][since:]


def test_an_unknown_hotline_caller_reporting_bleeding_reaches_a_person(client, db, auth):
    """She heard 'your health worker is being told now' and nothing was sent."""
    number = "+233249990001"
    sid = _hotline_call(client, auth, number)
    start = db.query(Message).count()
    _press(client, sid, number)
    _press(client, sid, number, "1")
    _press(client, sid, number, "1")          # yes, bleeding
    _press(client, sid, number, active="0")    # and the call drops
    sent = _texts(db, start)
    assert [t for t in sent if number in t and "bleeding" in t.lower()], sent


def test_a_hotline_call_put_through_to_a_nurse_does_not_end_silently(client, db, auth):
    """After the <Dial> to nurse one no keypress comes, so nurse two, the
    facility and the fallback were never reached and nobody was told."""
    rahma = _patient(db, "Rahma Osman")
    sid = _hotline_call(client, auth, rahma.phone)
    start = db.query(Message).count()
    _press(client, sid, rahma.phone)
    assert "<Dial" in _press(client, sid, rahma.phone, "9")
    _press(client, sid, rahma.phone, active="0")
    sent = _texts(db, start)
    assert [t for t in sent if "Rahma Osman" in t and "nurse" in t], sent


def test_a_repeat_report_on_an_open_case_is_still_passed_on(client, db, auth):
    """Amina's case is open; ringing again about bleeding alerted nobody."""
    amina = _patient(db, "Amina Fuseini")
    assert db.query(Emergency).filter(Emergency.patient_id == amina.id,
                                      Emergency.status == "pending_validation").count()
    sid = _hotline_call(client, auth, amina.phone)
    start = db.query(Message).count()
    _press(client, sid, amina.phone)
    _press(client, sid, amina.phone, "1")
    _press(client, sid, amina.phone, "1")
    _press(client, sid, amina.phone, active="0")
    sent = _texts(db, start)
    assert [t for t in sent if "Amina Fuseini" in t and "hotline" in t], sent


# ------------------------------------------------------------- DATA-6


def test_online_enrolment_accepts_the_forms_blank_second_phone(client, db, auth):
    """The form sends secondary_phone: "" when the field is left empty, and
    every such online enrolment was refused with a 422."""
    edd = (dt.date.today() + dt.timedelta(weeks=20)).isoformat()
    body = {"name": "Blank Second Phone", "phone": "0241234570",
            "secondary_phone": "", "community": "Kpale", "region": "Northern",
            "edd": edd, "consent": True}
    r = client.post("/api/patients", headers=auth, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["secondary_phone"] is None

    # The main number is still required and still checked.
    r = client.post("/api/patients", headers=auth, json={**body, "phone": "", "name": "X"})
    assert r.status_code == 422
    r = client.post("/api/patients", headers=auth,
                    json={**body, "phone": "0241234571", "secondary_phone": "abc"})
    assert r.status_code == 422


# ------------------------------------------------------------- DATA-1


def test_a_danger_sign_synced_from_offline_opens_an_emergency(client, db, auth):
    """The same visit raised an emergency online and none when queued
    offline: no SMS, nothing to confirm, no driver."""
    memuna = _patient(db, "Memuna Iddris")
    messages = db.query(Message).filter(Message.kind == "red_alert").count()
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": "audit-offline-bleeding", "patient_id": memuna.id,
        "event_type": "visit_recorded", "payload": {"signs": ["bleeding"]},
        "occurred_at": dt.datetime.utcnow().isoformat()}]})
    assert r.json()["accepted"] == 1
    db.expire_all()
    open_cases = (db.query(Emergency)
                    .filter(Emergency.patient_id == memuna.id,
                            Emergency.status == "pending_validation").count())
    assert open_cases == 1
    assert db.query(Message).filter(Message.kind == "red_alert").count() == messages + 1


# ------------------------------------------------------------- DATA-5


def test_a_future_dated_denial_cannot_mask_a_report_made_today(client, db, auth):
    """A handset set months ahead recorded 'no bleeding' in the future, and
    every real report before that date -- her own calls included -- lost to
    it under 'latest mention wins'."""
    from app.models import PatientState
    zeinab = _patient(db, "Zeinab Mahama")
    ahead = (dt.datetime.utcnow() + dt.timedelta(days=90)).isoformat()
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": "audit-future-denial", "patient_id": zeinab.id,
        "event_type": "danger_signs_reported",
        "payload": {"signs": [], "denied": ["bleeding"]}, "occurred_at": ahead}]})
    assert r.json()["accepted"] == 1

    r = client.post("/api/patients/{}/observations".format(zeinab.id),
                    headers=auth, json={"signs": ["bleeding"]})
    assert r.status_code == 200
    db.expire_all()
    assert db.get(PatientState, zeinab.id).risk_level == "red"
    assert db.get(Event, "audit-future-denial").occurred_at <= (
        dt.datetime.utcnow() + dt.timedelta(minutes=1))


# ------------------------------------------------------------- DATA-3


@pytest.mark.parametrize("suffix, payload", [
    ("nulllist", {"signs": ["fever"], "denied": None, "muac_mother": 22.0}),
    ("number", {"signs": [0]}),
    ("muac", {"muac_mother": "abc"}),
])
def test_a_rejected_visit_writes_nothing_and_cannot_freeze_her_record(
        client, db, auth, suffix, payload):
    """The list check ran after the visit was expanded, so a 'rejected'
    visit had already stored child events that made every later fold of her
    record raise -- including the one for her next danger sign."""
    rahma = _patient(db, "Rahma Osman")
    before = db.query(Event).filter(Event.patient_id == rahma.id).count()
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": "audit-bad-visit-" + suffix, "patient_id": rahma.id,
        "event_type": "visit_recorded", "payload": payload,
        "occurred_at": dt.datetime.utcnow().isoformat()}]})
    assert r.status_code == 200
    assert r.json()["accepted"] == 0 and len(r.json()["rejected"]) == 1
    db.expire_all()
    assert db.query(Event).filter(Event.patient_id == rahma.id).count() == before

    r = client.post("/api/patients/{}/observations".format(rahma.id),
                    headers=auth, json={"note": "checked on her"})
    assert r.status_code == 200


# ------------------------------------------------- AUTH-2, -3, -4, -9, -10


def test_an_outsider_cannot_write_a_danger_sign_on_another_facilitys_patient(
        client, db, outsider):
    """AUTH-3: the 404 came after the commit, so the sign, the emergency and
    the SMS to her health worker had all happened already."""
    memuna = _patient(db, "Memuna Iddris")
    events = db.query(Event).filter(Event.patient_id == memuna.id).count()
    cases = db.query(Emergency).filter(Emergency.patient_id == memuna.id).count()
    messages = db.query(Message).count()

    r = client.post("/api/patients/{}/observations".format(memuna.id),
                    headers=outsider, json={"signs": ["bleeding"]})

    assert r.status_code == 404
    db.expire_all()
    assert db.query(Event).filter(Event.patient_id == memuna.id).count() == events
    assert db.query(Emergency).filter(Emergency.patient_id == memuna.id).count() == cases
    assert db.query(Message).count() == messages


@pytest.mark.parametrize("path, key", [
    ("/api/patients", None),
    ("/api/worklist", "patients"),
    ("/api/worklist/nutrition", "patients"),
    ("/api/contacts/due", "due"),
])
def test_lists_show_only_patients_in_reach(client, auth, outsider, path, key):
    """AUTH-4: the record was scoped and the lists beside it were not."""
    def names(headers):
        body = client.get(path, headers=headers).json()
        rows = body if key is None else body[key]
        return {row["name"] for row in rows}

    # Hawa is on all four: she is on the caseload, and her week-36 contact
    # falls due on the day the demo is seeded.
    assert "Hawa Sulemana" in names(auth)
    assert names(outsider) == set()


def test_sync_pull_returns_only_events_in_reach(client, auth, outsider):
    """AUTH-2: the pull was a dump of the whole event log."""
    assert client.get("/api/sync/pull", headers=auth).json()["count"] > 0
    assert client.get("/api/sync/pull", headers=outsider).json()["count"] == 0


def test_sync_push_refuses_an_event_for_a_patient_out_of_reach(client, db, outsider):
    """AUTH-10: push checked that the patient existed, not whose she was."""
    zeinab = _patient(db, "Zeinab Mahama")
    r = client.post("/api/sync/push", headers=outsider, json={"events": [{
        "event_id": "audit-outsider-push-1", "patient_id": zeinab.id,
        "event_type": "muac_measured",
        "payload": {"subject": "mother", "value_cm": 19.0},
        "occurred_at": dt.datetime.utcnow().isoformat()}]})
    assert r.status_code == 200
    assert r.json()["accepted"] == 0
    assert [x["reason"] for x in r.json()["rejected"]] == ["unknown patient"]
    assert db.get(Event, "audit-outsider-push-1") is None


def test_nutrition_assess_refuses_a_patient_out_of_reach(client, db, outsider):
    """AUTH-10: with save it wrote a diet recall into any woman's log."""
    zeinab = _patient(db, "Zeinab Mahama")
    before = db.query(Event).filter(Event.patient_id == zeinab.id).count()
    r = client.post("/api/nutrition/assess", headers=outsider, json={
        "instrument": "mdd_w", "present": ["grains"], "complete": True,
        "patient_id": zeinab.id, "save": True})
    assert r.status_code == 404
    db.expire_all()
    assert db.query(Event).filter(Event.patient_id == zeinab.id).count() == before


def test_the_drivers_location_route_is_scoped_like_its_twin(client, db, auth, outsider):
    """AUTH-9: /api/emergencies/dispatches/{id}/location was scoped and
    /api/drivers/dispatches/{id}/location was not."""
    # One that is still open. The seed also holds the emergencies of the last
    # four months, and a driver's whereabouts cannot be logged on a case that
    # is over.
    emergency = (db.query(Emergency)
                   .filter(Emergency.status != "closed")
                   .order_by(Emergency.created_at.desc()).first())
    dispatch = Dispatch(emergency_id=emergency.id, position=1, status="offered",
                        driver_id=db.query(Driver).first().id)
    db.add(dispatch)
    db.commit()

    r = client.post("/api/drivers/dispatches/{}/location".format(dispatch.id),
                    headers=outsider, json={"note": "He has turned back"})
    assert r.status_code == 404
    db.expire_all()
    assert db.get(Dispatch, dispatch.id).location_note is None

    r = client.post("/api/drivers/dispatches/{}/location".format(dispatch.id),
                    headers=auth, json={"note": "At the junction"})
    assert r.status_code == 200


def test_simulator_lists_are_scoped(client, db, auth, outsider):
    """AUTH-4, TEL-11: every alert text and call transcript, to any account."""
    assert client.post("/api/contacts/run-due", headers=auth).status_code == 200
    mine = client.get("/api/simulator/handsets", headers=auth).json()["handsets"]
    theirs = client.get("/api/simulator/handsets", headers=outsider).json()["handsets"]
    assert mine and not [h for h in theirs if h["about"]]

    texts = [m["body"] for m in
             client.get("/api/simulator/messages", headers=outsider).json()["messages"]]
    assert not [t for t in texts if "Amina" in t]
    texts = [m["body"] for m in
             client.get("/api/simulator/messages", headers=auth).json()["messages"]]
    assert [t for t in texts if "Amina" in t]


# --- The scheduler routes: a token for an account that no longer exists ------

@pytest.mark.parametrize("path", ["/api/contacts/run-due", "/api/telephony/run-callbacks"])
def test_the_scheduler_routes_refuse_a_token_for_an_account_that_does_not_exist(client, path):
    """Every other route looks the account up; these two accepted any token
    the server had signed, including one for a deleted worker."""
    from app.security import create_token
    ghost = create_token("no-such-user", "cho")
    r = client.post(path, headers={"Authorization": "Bearer " + ghost})
    assert r.status_code == 401, r.text


def test_the_scheduler_routes_still_accept_a_signed_in_worker(client, auth):
    r = client.post("/api/telephony/run-callbacks", headers=auth)
    assert r.status_code == 200, r.text


# --- Re-audit RA-1: the scheduler must keep moving ----------------------------

def _due_contacts_of(db, patient, n, days_ago):
    from app.models import Contact
    rows = (db.query(Contact)
              .filter(Contact.patient_id == patient.id, Contact.status == "pending")
              .order_by(Contact.week).limit(n).all())
    for i, c in enumerate(rows):
        c.due_date = dt.date.today() - dt.timedelta(days=days_ago - i)
        c.attempts = 0
    db.commit()
    return rows


def test_a_number_the_provider_refuses_is_retired_and_the_queue_moves_on(db, monkeypatch):
    """Refused placements were not counted, so a number the provider rejects
    stayed at the head of the queue for ever and nobody behind it was rung."""
    from app import services
    from app.models import Contact
    from app.telephony.base import SendResult
    from app.telephony.simulator import SimulatorProvider

    bad = _patient(db, "Rahma Osman")
    good = _patient(db, "Hawa Sulemana")
    bad_contact = _due_contacts_of(db, bad, 1, days_ago=900)[0]
    _due_contacts_of(db, good, 1, days_ago=899)

    real = SimulatorProvider.place_call
    def refuse_one(self, to, session_hint=None):
        if to == bad.phone:
            return SendResult(False, error="InvalidPhoneNumber")
        return real(self, to, session_hint)
    monkeypatch.setattr(SimulatorProvider, "place_call", refuse_one)

    for _ in range(4):
        services.run_due_contacts(db, limit=1)
        db.commit()
    db.expire_all()
    assert db.get(Contact, bad_contact.id).status == "missed"
    rung = [p["patient"] for p in services.run_due_contacts(db, limit=1)["placed"]]
    db.commit()
    assert rung == ["Hawa Sulemana"], rung


def test_the_batch_limit_counts_women_not_contacts(db):
    """A late enrollee's backlog used up the batch: one call to her, and
    every other woman in the batch window was passed over."""
    from app import services
    late = _patient(db, "Amina Fuseini")
    other = _patient(db, "Zeinab Mahama")
    _due_contacts_of(db, late, 4, days_ago=950)
    _due_contacts_of(db, other, 1, days_ago=940)
    rung = {p["patient"] for p in services.run_due_contacts(db, limit=2)["placed"]}
    db.commit()
    assert {"Amina Fuseini", "Zeinab Mahama"} <= rung, rung


# --- Re-audit RA-3: a check-in call put through to a nurse --------------------

def test_a_check_in_call_put_through_to_a_nurse_does_not_end_silently(client, db):
    """The greeting offers 9 for a nurse. The hang-up alert covered only the
    hotline, so a check-in call routed to a nurse who did not answer ended
    with nobody told."""
    from app.telephony import service as tel
    hawa = _patient(db, "Hawa Sulemana")
    session, _ = tel.start_call(db, phone=hawa.phone, patient_id=hawa.id,
                                purpose="outreach", language="english")
    db.commit()
    since = len(_texts(db, 0))
    _press(client, session.id, hawa.phone)
    assert "<Dial" in _press(client, session.id, hawa.phone, "9")
    _press(client, session.id, hawa.phone, active="0")
    new = _texts(db, since)
    assert any("check she was reached" in t for t in new), new


# --- Re-audit RA-4: one report, one alert ------------------------------------

def test_an_unassigned_womans_hotline_report_sends_one_alert(client, db, auth):
    """The fallback RED alert was stored without her id, so the end-of-call
    check did not see it and sent a second alert about the same report."""
    from app.models import Patient
    from app.telephony import service as tel
    edd = (dt.date.today() + dt.timedelta(weeks=20)).isoformat()
    r = client.post("/api/patients", headers=auth, json={
        "name": "Unassigned Caller", "phone": "0241234590", "community": "Kpale",
        "region": "Northern", "edd": edd, "consent": True})
    assert r.status_code == 200, r.text
    her = db.get(Patient, r.json()["id"])
    her.assigned_cho_id = None
    her.facility_id = None
    db.commit()
    session, _ = tel.start_call(db, phone=her.phone, patient_id=her.id,
                                purpose="hotline", language="english")
    db.commit()
    since = len(_texts(db, 0))
    _press(client, session.id, her.phone)
    _press(client, session.id, her.phone, "1")         # into the danger questions
    xml = _press(client, session.id, her.phone, "1")   # yes to the first sign
    for _ in range(12):
        if "GetDigits" not in xml:
            break
        xml = _press(client, session.id, her.phone, "2")
    new = [t for t in _texts(db, since) if "Unassigned Caller" in t]
    assert len(new) == 1, new


# --- Re-audit RA-2: only a new danger reopens a case from sync ---------------

def test_a_benign_sync_after_a_cancelled_alarm_does_not_reopen_it(client, db, auth):
    """Every push touching a red patient with no open case raised a fresh
    RED and texted her worker, even a note or a retried batch."""
    from app.models import Patient
    edd = (dt.date.today() + dt.timedelta(weeks=20)).isoformat()
    r = client.post("/api/patients", headers=auth, json={
        "name": "Cancelled Alarm", "phone": "0241234591", "community": "Kpale",
        "region": "Northern", "edd": edd, "consent": True})
    her = r.json()["id"]
    now = dt.datetime.utcnow().isoformat()
    bleeding = {"event_id": "ra2-bleeding", "patient_id": her,
                "event_type": "visit_recorded", "payload": {"signs": ["bleeding"]},
                "occurred_at": now}
    client.post("/api/sync/push", headers=auth, json={"events": [bleeding]})
    db.expire_all()
    case = db.query(Emergency).filter(Emergency.patient_id == her).one()
    r = client.post(f"/api/emergencies/{case.id}/cancel", headers=auth,
                    json={"reason": "mis-pressed"})
    assert r.status_code == 200, r.text

    def emergencies():
        db.expire_all()
        return db.query(Emergency).filter(Emergency.patient_id == her).count()

    note = {"event_id": "ra2-note", "patient_id": her, "event_type": "visit_recorded",
            "payload": {"note": "brought her a bednet"}, "occurred_at": now}
    client.post("/api/sync/push", headers=auth, json={"events": [note]})
    assert emergencies() == 1
    client.post("/api/sync/push", headers=auth, json={"events": [bleeding]})   # a retry
    assert emergencies() == 1

    # A sign she did not have before is still a new emergency.
    fits = {"event_id": "ra2-fits", "patient_id": her, "event_type": "visit_recorded",
            "payload": {"signs": ["convulsions"]}, "occurred_at": now}
    client.post("/api/sync/push", headers=auth, json={"events": [fits]})
    assert emergencies() == 2


# --- Re-audit RA-5: the provider's id must not overwrite the call's record ----

def test_recording_the_providers_id_keeps_what_an_early_callback_wrote(db, monkeypatch):
    """With Africa's Talking the first callback can land before the HTTP
    reply. Its transcript entries were then replaced by the provider's id,
    and the write that did it stayed uncommitted while the run went on."""
    from app.models import CallSession
    from app.telephony import service as tel
    from app.telephony.base import SendResult

    class FastProvider:
        name = "africastalking"

        def place_call(self, to, session_hint=None):
            other = SessionLocal()           # the callback, on its own connection
            row = other.get(CallSession, session_hint)
            row.transcript = [{"said": "greeting"}]
            other.commit()
            other.close()
            return SendResult(True, provider_id="ATVId_1")

    monkeypatch.setattr(tel, "provider_for", lambda _db: FastProvider())
    hawa = _patient(db, "Hawa Sulemana")
    session, result = tel.start_call(db, phone=hawa.phone, patient_id=hawa.id,
                                     purpose="outreach", language="english")
    assert result.ok

    other = SessionLocal()
    try:
        transcript = other.get(CallSession, session.id).transcript
    finally:
        other.close()
    assert {"said": "greeting"} in transcript, transcript
    assert {"provider_session": "ATVId_1"} in transcript, transcript


# --- Re-audit RA-6: the driver roster and the inbound board -------------------

def _live_run(db, name):
    patient = _patient(db, name)
    emergency = Emergency(patient_id=patient.id, reason_codes=["bleeding"],
                          source="visit", facility_id=patient.facility_id,
                          status="dispatching")
    db.add(emergency)
    db.flush()
    driver = db.query(Driver).filter(Driver.available.is_(True)).first()
    db.add(Dispatch(emergency_id=emergency.id, driver_id=driver.id, status="offered"))
    db.commit()
    return patient, emergency, driver


def test_the_driver_roster_does_not_name_a_woman_out_of_reach(client, db, auth, outsider):
    """/api/patients hid her from an outsider, but the roster showed her name
    and village beside the driver on her run."""
    patient, emergency, driver = _live_run(db, "Rahma Osman")
    try:
        mine = [d for d in client.get("/api/drivers", headers=auth).json()["drivers"]
                if d["id"] == driver.id][0]
        assert mine["on_run"]["patient_name"] == patient.name

        theirs = [d for d in client.get("/api/drivers", headers=outsider).json()["drivers"]
                  if d["id"] == driver.id][0]
        assert theirs["on_run"], "he is still shown as busy"
        assert patient.name not in str(theirs["on_run"]), theirs["on_run"]
        assert patient.community not in str(theirs["on_run"]), theirs["on_run"]
    finally:
        emergency.status = "cancelled"
        db.commit()


def test_the_inbound_board_is_scoped_for_an_account_with_no_facility(client, db):
    """With no facility the filter was skipped, so every open emergency in
    the country, with her phone number, was listed."""
    patient, emergency, _ = _live_run(db, "Zeinab Mahama")
    emergency.status = "validated"
    db.add(User(name="No Facility", phone="+233209999702", role="nurse",
                pin_hash=hash_pin("1234")))
    db.commit()
    try:
        nobody = _login(client, "+233209999702")
        rows = client.get("/api/facility/inbound", headers=nobody).json()["inbound"]
        assert all(r["id"] != emergency.id for r in rows), rows
    finally:
        emergency.status = "cancelled"
        db.commit()


# --- Re-audit RA-7: payload shapes, and deliveries ---------------------------

@pytest.mark.parametrize("payload", [
    {"score": 4, "unknown": 5},
    {"score": 4, "missing": "meat"},
    {"score": "four"},
])
def test_a_malformed_diet_recall_is_refused_without_losing_the_batch(client, db, auth, payload):
    """len(5) raised in the fold: the whole batch failed with a 500 and the
    good visit sent with it was lost."""
    hawa = _patient(db, "Hawa Sulemana")
    now = dt.datetime.utcnow().isoformat()
    tag = str(abs(hash(str(payload))))
    good = {"event_id": "ra7-good-" + tag, "patient_id": hawa.id,
            "event_type": "visit_recorded", "payload": {"note": "fine"}, "occurred_at": now}
    bad = {"event_id": "ra7-bad-" + tag, "patient_id": hawa.id,
           "event_type": "diet_recall", "payload": payload, "occurred_at": now}
    r = client.post("/api/sync/push", headers=auth, json={"events": [good, bad]})
    assert r.status_code == 200, r.text
    assert r.json()["accepted"] == 1 and len(r.json()["rejected"]) == 1
    db.expire_all()
    assert db.get(Event, "ra7-good-" + tag) is not None
    assert client.get(f"/api/patients/{hawa.id}", headers=auth).status_code == 200


def test_a_worker_can_still_record_a_delivery(client, db, auth):
    """No screen records one, and sync was the only way in; refusing it as a
    server-only fact left no way to record a birth at all."""
    from app.models import PatientState
    edd = (dt.date.today() + dt.timedelta(weeks=1)).isoformat()
    her = client.post("/api/patients", headers=auth, json={
        "name": "Delivered Today", "phone": "0241234592", "community": "Kpale",
        "region": "Northern", "edd": edd, "consent": True}).json()["id"]
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": "ra7-delivered", "patient_id": her, "event_type": "delivered",
        "payload": {}, "occurred_at": dt.datetime.utcnow().isoformat()}]})
    assert r.json()["accepted"] == 1, r.json()


# --- LANG-2: no database connection held while a third party answers -------

def test_a_preview_does_not_hold_the_database_while_it_waits(client, db, auth, monkeypatch):
    """A Space waking up takes minutes. Each preview kept its connection
    through the wait, and fifteen of them emptied the pool: the voice webhook
    then failed with a 500."""
    from app.language import khaya, tekyerema
    from app.language.khaya import LanguageResult
    held = []

    waits = []

    def translate(text, language, timeout=None):
        held.append(db.in_transaction())
        waits.append(timeout)
        return LanguageResult(True, text="translated", provider="tekyerema")

    monkeypatch.setattr(tekyerema, "configured", lambda: True)
    monkeypatch.setattr(tekyerema, "translate", translate)
    monkeypatch.setattr(khaya, "configured", lambda: False)
    r = client.post("/api/language/preview", headers=auth,
                    params={"text": "hello", "language": "twi"})
    assert r.status_code == 200, r.text
    assert held == [False], held
    # Somebody is watching this screen: it gets the short wait, not the one
    # meant for batch jobs.
    assert waits == [tekyerema.INTERACTIVE_TIMEOUT]


# --- Round 2 R2-1 / R2-2: what reopens a case from sync ---------------------

def test_a_sign_reported_again_offline_after_a_cancel_opens_a_case_but_an_amber_finding_does_not(
        client, db, auth):
    """Comparing her reason list hid a bleed re-reported offline after a
    cancelled case (the sign was already on the list), and let an AMBER
    finding such as a thin arm reopen it with the old RED reasons."""
    edd = (dt.date.today() + dt.timedelta(weeks=20)).isoformat()
    her = client.post("/api/patients", headers=auth, json={
        "name": "Reported Twice", "phone": "0241234593", "community": "Kpale",
        "region": "Northern", "edd": edd, "consent": True}).json()["id"]
    start = dt.datetime.utcnow() - dt.timedelta(hours=3)

    def push(event_id, payload, hours):
        r = client.post("/api/sync/push", headers=auth, json={"events": [{
            "event_id": event_id, "patient_id": her, "event_type": "visit_recorded",
            "payload": payload,
            "occurred_at": (start + dt.timedelta(hours=hours)).isoformat()}]})
        assert r.status_code == 200, r.text

    def cases():
        db.expire_all()
        return db.query(Emergency).filter(Emergency.patient_id == her).all()

    push("r2-first", {"signs": ["bleeding"]}, 0)
    assert client.post(f"/api/emergencies/{cases()[0].id}/cancel", headers=auth,
                       json={"reason": "mis-pressed"}).status_code == 200

    # Both later events are dated after the cancel, as they would be in life:
    # a report dated before it is one a person has already dealt with.
    after_cancel = (dt.datetime.utcnow() - start).total_seconds() / 3600
    push("r2-thin-arm", {"muac_mother": 21.0}, after_cancel)          # AMBER only
    assert len(cases()) == 1, [c.status for c in cases()]

    push("r2-again", {"signs": ["bleeding"]}, after_cancel)           # a new report of the sign
    assert len(cases()) == 2, [c.status for c in cases()]


# --- Round 2 R2-5: the Setup test call alerts nobody ------------------------

def test_pressing_9_on_the_setup_test_call_alerts_nobody(client, db):
    """The test call has no patient. Pressing 9 on it sent 'a hotline caller
    was put through to a nurse' with the tester's number to a worker."""
    from app.telephony import service as tel
    session, _ = tel.start_call(db, phone="+233241234594", purpose="outreach",
                                language="english")
    db.commit()
    since = len(_texts(db, 0))
    _press(client, session.id, "+233241234594")
    assert "<Dial" in _press(client, session.id, "+233241234594", "9")
    _press(client, session.id, "+233241234594", active="0")
    assert not any("put through to a nurse" in t for t in _texts(db, since))


# --- Round 3 R3-1 / R3-2 / R3-3: re-reports from sync -------------------------

def _enrol(client, auth, name, phone):
    edd = (dt.date.today() + dt.timedelta(weeks=20)).isoformat()
    r = client.post("/api/patients", headers=auth, json={
        "name": name, "phone": phone, "community": "Kpale", "region": "Northern",
        "edd": edd, "consent": True})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _sync_visit(client, auth, patient_id, event_id, payload, when):
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": event_id, "patient_id": patient_id, "event_type": "visit_recorded",
        "payload": payload, "occurred_at": when.isoformat()}]})
    assert r.status_code == 200, r.text


def _cases(db, patient_id):
    db.expire_all()
    return db.query(Emergency).filter(Emergency.patient_id == patient_id).all()


def _cancel_only_case(client, db, auth, patient_id):
    case = _cases(db, patient_id)[0]
    assert client.post(f"/api/emergencies/{case.id}/cancel", headers=auth,
                       json={"reason": "mis-pressed"}).status_code == 200


def test_a_remote_womans_swelling_reported_again_offline_opens_a_case(client, db, auth):
    """Far from care, swelling is RED. Re-reported offline after a cancelled
    case it opened nothing, although online and by phone it does."""
    her = _enrol(client, auth, "Remote Swelling", "0241234595")
    patient = db.get(Patient, her)
    patient.minutes_to_facility, patient.road_condition = 120, "poor"
    db.commit()
    _sync_visit(client, auth, her, "r3-swell-1", {"signs": ["swelling"]},
                dt.datetime.utcnow() - dt.timedelta(hours=2))
    assert len(_cases(db, her)) == 1
    _cancel_only_case(client, db, auth, her)
    _sync_visit(client, auth, her, "r3-swell-2", {"signs": ["swelling"]}, dt.datetime.utcnow())
    assert len(_cases(db, her)) == 2


def test_a_normal_child_arm_or_an_old_report_does_not_reopen_a_cancelled_case(client, db, auth):
    her = _enrol(client, auth, "Old Report", "0241234596")
    long_ago = dt.datetime.utcnow() - dt.timedelta(hours=30)
    _sync_visit(client, auth, her, "r3-arm-1", {"muac_child": 10.5}, long_ago)
    assert len(_cases(db, her)) == 1
    _cancel_only_case(client, db, auth, her)

    # A healthy arm measured before the severe one: the severe reading stands,
    # but nothing new was reported.
    _sync_visit(client, auth, her, "r3-arm-2", {"muac_child": 13.5},
                long_ago - dt.timedelta(hours=1))
    assert len(_cases(db, her)) == 1


def test_a_late_copy_of_a_report_already_dealt_with_does_not_reopen_its_case(client, db, auth):
    """A bleed dated before her bleeding case was cancelled, arriving late
    (a second device, or an online visit whose reply was lost). A late report
    of something the case did not cover is still new, and still raises."""
    her = _enrol(client, auth, "Late Copy", "0241234597")
    long_ago = dt.datetime.utcnow() - dt.timedelta(hours=30)
    _sync_visit(client, auth, her, "r3-bleed-1", {"signs": ["bleeding"]}, long_ago)
    _cancel_only_case(client, db, auth, her)
    _sync_visit(client, auth, her, "r3-bleed-copy", {"signs": ["bleeding"]},
                long_ago + dt.timedelta(minutes=5))
    assert len(_cases(db, her)) == 1
    _sync_visit(client, auth, her, "r3-fits-late", {"signs": ["convulsions"]},
                long_ago + dt.timedelta(minutes=10))
    assert len(_cases(db, her)) == 2


# --- Round 3 R3-6: the Setup test call with nobody on call ------------------

def test_the_setup_test_call_with_no_nurse_on_call_alerts_nobody(client, db, monkeypatch):
    """With an empty roster, pressing 9 on the test call went straight to the
    last fallback and texted a worker about 'a caller on the hotline'."""
    from app import services
    from app.telephony import service as tel
    monkeypatch.setattr(services, "on_call_nurses", lambda _db, _patient: [])
    session, _ = tel.start_call(db, phone="+233241234598", purpose="outreach",
                                language="english")
    db.commit()
    since = len(_texts(db, 0))
    _press(client, session.id, "+233241234598")
    _press(client, session.id, "+233241234598", "9")
    _press(client, session.id, "+233241234598", active="0")
    assert not any("hotline" in t for t in _texts(db, since)), _texts(db, since)
