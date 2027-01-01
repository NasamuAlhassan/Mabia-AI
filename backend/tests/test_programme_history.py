"""The programme the demo opens on, and the two rules that make it honest.

A demo database used to be five women enrolled this morning. Every figure a
programme is judged by then read as failure: fourteen contacts overdue out of
sixteen, one of them "week 12, overdue by six months" for a woman who joined
at thirty-six weeks; no emergency anyone had closed; no diet that improved.

Three things changed, and each has its tests here.

  * A contact that fell due before a woman joined was never owed. It is kept
    on her schedule as `before_enrolment` and is on no list and in no count.
  * The seed writes four months of a programme behind the five women the demo
    is told through, the emergencies among them through the real functions.
  * A database says which one it is, so a browser can tell that the caseload
    it kept offline belongs to a database that has since been rebuilt.
"""
import collections
import datetime as dt
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "history.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy import event as sa_event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import events as ev  # noqa: E402
from app import services  # noqa: E402
from app import settings_store as store  # noqa: E402
from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (CallSession, Contact, Dispatch, Driver, Emergency,  # noqa: E402
                        Event, Message, Patient, PatientState, User)
from app.seed import DEMO_GEOGRAPHY, seed, seeded_id  # noqa: E402
from app.telephony import ivr  # noqa: E402

CHO = "+233200000001"
TODAY = dt.date.today()


@pytest.fixture(scope="module")
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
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


def _woman(db, name):
    return db.query(Patient).filter(Patient.name == name).one()


def _state(db, patient):
    return db.get(PatientState, patient.id)


def _story(db):
    """What the seed wrote, with everything that is random or a clock left
    out: who, how they stand, what happened to them and on which day."""
    days_ago = lambda when: (TODAY - when.date()).days  # noqa: E731
    women = {p.id: p.phone for p in db.query(Patient).all()}
    drivers = {d.id: d.name for d in db.query(Driver).all()}
    return {
        "women": sorted(
            (p.phone, p.name, p.community, p.language, str(p.edd),
             _state(db, p).risk_level, tuple(_state(db, p).reason_codes or []))
            for p in db.query(Patient).all()),
        "events": sorted(
            (women[e.patient_id], e.event_type, days_ago(e.occurred_at))
            for e in db.query(Event).all()),
        "contacts": sorted(
            (women[c.patient_id], c.week, c.status, c.attempts or 0)
            for c in db.query(Contact).all()),
        "emergencies": sorted(
            (women[e.patient_id], e.status, e.outcome or "", e.source or "",
             days_ago(e.created_at))
            for e in db.query(Emergency).all()),
        "dispatches": sorted(
            (women[db.get(Emergency, d.emergency_id).patient_id], d.position,
             drivers[d.driver_id], d.status)
            for d in db.query(Dispatch).all()),
        "drivers": sorted((d.name, d.community, d.vehicle_type,
                           d.offered_count or 0, d.accepted_count or 0)
                          for d in db.query(Driver).all()),
    }


# ------------------------------------------------------- the seeded caseload


def test_the_demo_opens_on_a_programme_not_on_an_empty_room(db):
    women = db.query(Patient).all()
    assert len(women) == 22
    assert {p.community for p in women} == {
        "Kpale", "Sagnarigu", "Kumbungu", "Tolon"}
    # Mostly Dagbani, and a few of the other languages the line speaks.
    spoken = collections.Counter(p.language for p in women)
    assert spoken["dagbani"] == 19 and set(spoken) == {
        "dagbani", "hausa", "kusaal", "twi"}

    levels = collections.Counter(_state(db, p).risk_level for p in women)
    assert levels == {"red": 3, "amber": 6, "green": 13}

    # Keyed by number, never by name: every woman here has her distance, and
    # the table holds nobody else.
    assert {p.phone for p in women} == set(DEMO_GEOGRAPHY)
    for p in women:
        assert (p.minutes_to_facility, p.road_condition) == DEMO_GEOGRAPHY[p.phone]
        assert p.id == seeded_id("patient", p.phone)

    # They joined over the life of the programme, none of them this morning.
    joined = [services.enrolled_on(db, p) for p in women]
    assert TODAY - dt.timedelta(weeks=17) <= min(joined)
    assert max(joined) <= TODAY - dt.timedelta(days=14)
    assert len(set(joined)) >= 8


def test_the_five_the_story_is_told_through_are_who_they_were(db):
    expected = {
        "+233240000001": ("Amina Fuseini", "Kpale", 32, 95, "poor", "red",
                          ["sign.bleeding"]),
        "+233240000002": ("Zeinab Mahama", "Kpale", 24, 40, "fair", "amber",
                          ["diet.persistently_low", "ifa.not_adherent"]),
        "+233240000003": ("Hawa Sulemana", "Kpale", 36, 55, "poor", "red",
                          ["muac.mother_low", "access.remote"]),
        "+233240000004": ("Memuna Iddris", "Sagnarigu", 12, 20, "good", "green",
                          []),
        "+233240000005": ("Rahma Osman", "Kpale", 28, 70, "fair", "amber",
                          ["contact.unreachable"]),
    }
    for phone, (name, village, weeks, minutes, road, level, why) in expected.items():
        patient = db.query(Patient).filter(Patient.phone == phone).one()
        state = _state(db, patient)
        assert (patient.name, patient.community) == (name, village)
        assert patient.id == seeded_id("patient", phone)
        assert patient.language == "dagbani"
        assert patient.secondary_phone == "+233240000099"
        assert ivr.week_of(patient) == weeks
        assert (patient.minutes_to_facility, patient.road_condition) == (minutes, road)
        assert (state.risk_level, list(state.reason_codes or [])) == (level, why), name

    # And each has a past now. Hawa joined at nineteen weeks, so her week-12
    # contact was never owed, the four since were made, and week 36 is today.
    hawa = _woman(db, "Hawa Sulemana")
    schedule = {c.week: c.status for c in
                db.query(Contact).filter(Contact.patient_id == hawa.id)}
    assert schedule == {12: "before_enrolment", 20: "done", 26: "done",
                        30: "done", 34: "done", 36: "pending", 38: "pending",
                        40: "pending"}
    # The tape that makes her red today is a fall from readings that were not.
    tapes = [e.payload["value_cm"] for e in
             db.query(Event).filter(Event.patient_id == hawa.id,
                                    Event.event_type == ev.MUAC)
               .order_by(Event.occurred_at)]
    assert tapes[-1] == 21.4 and min(tapes[:-1]) >= 23

    rahma = _woman(db, "Rahma Osman")
    assert _state(db, rahma).consecutive_unreachable == 3


def test_exactly_one_emergency_is_open_and_it_is_aminas(db):
    still_open = [e for e in db.query(Emergency).all() if services.is_open(e)]
    assert len(still_open) == 1
    case = still_open[0]
    assert db.get(Patient, case.patient_id).name == "Amina Fuseini"
    # Waiting for her health worker, which is where the demo picks it up.
    assert case.status == "pending_validation" and case.validated_at is None
    assert db.query(Dispatch).filter(Dispatch.emergency_id == case.id).count() == 0

    # Nobody else is red with a case open, and the one woman who is red with
    # her case closed is the one whose family would not let her travel.
    red_open = [db.get(Patient, s.patient_id).name
                for s in db.query(PatientState).filter(PatientState.red_open.is_(True))]
    assert red_open == ["Amina Fuseini"]
    sadia = _woman(db, "Sadia Haruna")
    assert _state(db, sadia).risk_level == "red"
    assert _state(db, sadia).red_open is False


def test_past_emergencies_went_the_whole_way_and_say_how_they_ended(db):
    now = dt.datetime.utcnow()
    closed = db.query(Emergency).filter(Emergency.status == "closed").all()
    assert collections.Counter(e.outcome for e in closed) == {
        "care_received": 3, "not_reached": 1, "refused": 1}

    cho = db.query(User).filter(User.phone == CHO).one()
    for case in closed:
        woman = db.get(Patient, case.patient_id).name
        # Confirmed by a person, within minutes, and closed by one.
        assert case.validated_by == cho.id and case.closed_by == cho.id, woman
        assert case.created_at < case.validated_at <= case.closed_at < now, woman
        assert case.validated_at - case.created_at <= dt.timedelta(minutes=15)
        assert case.outcome_note, woman
        assert case.created_at >= dt.datetime.combine(
            services.enrolled_on(db, db.get(Patient, case.patient_id)), dt.time())

        rung = (db.query(Dispatch).filter(Dispatch.emergency_id == case.id)
                  .order_by(Dispatch.position).all())
        assert rung, woman
        for dispatch in rung:
            # Nobody was rung before a health worker had confirmed it.
            assert dispatch.status in ("accepted", "declined", "no_answer")
            assert case.validated_at <= dispatch.offered_at <= dispatch.responded_at
        came = [d for d in rung if d.status == "accepted"]
        assert len(came) <= 1 and (not came or came[0] is rung[-1]), woman

        if case.outcome == "care_received":
            assert came and case.facility_notified_at
            assert came[0].responded_at < case.arrived_at < case.closed_at, woman
            # A ride, not a teleport, and not a day either.
            ride = case.arrived_at - came[0].responded_at
            assert dt.timedelta(minutes=10) <= ride <= dt.timedelta(hours=2)
        else:
            assert case.arrived_at is None, woman

        # Her log tells the same story at the same times.
        log = [e for e in db.query(Event)
               .filter(Event.patient_id == case.patient_id)
               .order_by(Event.occurred_at, Event.server_received_at)
               if (e.payload or {}).get("emergency_id") == case.id]
        assert [e.event_type for e in log] == [
            ev.EMERGENCY_RAISED, ev.EMERGENCY_VALIDATED, ev.REFERRAL_OUTCOME]
        assert [e.occurred_at for e in log] == [
            case.created_at, case.validated_at, case.closed_at]
        assert log[2].payload["outcome"] == case.outcome

    # The one nobody could reach is the one with no driver who would come,
    # and the two drivers nearer her joined the week after.
    lost = next(e for e in closed if e.outcome == "not_reached")
    assert {d.status for d in db.query(Dispatch)
            .filter(Dispatch.emergency_id == lost.id)} == {"declined", "no_answer"}
    later = db.query(Driver).filter(Driver.created_at > lost.closed_at).all()
    assert {d.community for d in later} == {"Kumbungu", "Tolon"}


def test_a_drivers_record_is_what_the_dispatches_say(db):
    drivers = db.query(Driver).all()
    assert len(drivers) == 5
    for driver in drivers:
        asked = db.query(Dispatch).filter(Dispatch.driver_id == driver.id).all()
        assert (driver.offered_count or 0) == len(asked), driver.name
        assert (driver.accepted_count or 0) == sum(
            1 for d in asked if d.status == "accepted"), driver.name
        assert all(d.offered_at >= driver.created_at for d in asked), \
            "{} was rung before he joined".format(driver.name)
    statuses = collections.Counter(d.status for d in db.query(Dispatch).all())
    assert statuses == {"accepted": 4, "declined": 3, "no_answer": 2}


def test_the_past_leaves_nothing_on_the_demo_handsets(db):
    """The stage tells its story by what is on four phones, so the texts and
    calls of four months ago are not on them."""
    assert [(m.kind, m.to_phone, m.provider) for m in db.query(Message).all()] == [
        ("red_alert", CHO, "simulator")]
    assert db.query(CallSession).count() == 0


def test_her_log_starts_when_she_joined_and_stops_at_now(db):
    now = dt.datetime.utcnow()
    for patient in db.query(Patient).all():
        log = (db.query(Event).filter(Event.patient_id == patient.id)
                 .order_by(Event.occurred_at, Event.server_received_at).all())
        assert log[0].event_type == ev.ENROLMENT, patient.name
        assert log[0].occurred_at == patient.created_at == patient.consent_at
        assert all(e.occurred_at <= now for e in log), patient.name
        # Written down when it happened: the record does not read as four
        # months typed in this morning.
        assert all(abs(e.clock_offset_seconds) < 1 for e in log
                   if e.occurred_at < now - dt.timedelta(days=6)), patient.name
    # A device pages through the log by the server's stamp, so no two of the
    # events the seed dated itself share one: a tie at the edge of a page
    # would be skipped. (The handful written for today go through
    # events.append like any other, and take the clock as it reads.)
    stamps = [e.server_received_at for e in db.query(Event).all()
              if e.recorded_at == e.occurred_at]
    assert len(stamps) > 300 and len(stamps) == len(set(stamps))


def test_nothing_is_overdue_by_more_than_a_few_days(client, auth, db):
    body = client.get("/api/contacts/due", headers=auth).json()
    assert body["count"] == 7 and body["overdue"] == 3
    late = [row for row in body["due"] if row["overdue"]]
    assert sorted(row["days_overdue"] for row in late) == [1, 2, 3]
    assert {row["name"] for row in late} == {
        "Salamatu Yakubu", "Zenabu Mohammed", "Sanatu Iddrisu"}
    # Each has been rung once a morning since, which is what overdue means.
    assert all(row["attempts"] == row["days_overdue"] for row in late)
    today = [row for row in body["due"] if not row["overdue"]]
    assert {row["name"] for row in today} == {
        "Hawa Sulemana", "Memuna Iddris", "Mariama Alhassan", "Rukaya Baba"}
    assert all(row["due_date"] == TODAY.isoformat() and row["days_overdue"] == 0
               for row in today)

    waiting = (db.query(Contact)
                 .filter(Contact.status == "pending", Contact.due_date < TODAY).all())
    assert len(waiting) == 3
    assert max((TODAY - c.due_date).days for c in waiting) <= 21


def test_the_reports_page_has_something_to_report(client, auth):
    body = client.get("/api/metrics", headers=auth).json()
    assert body["enrolled"] == 22
    assert body["reached_care"] == 3
    assert [(step["stage"], step["count"]) for step in body["funnel"]] == [
        ("Danger sign detected", 6),
        ("Confirmed by a health worker", 5),
        ("Driver accepted", 4),
        ("Arrived at the facility", 3),
        ("Outcome recorded", 5),
    ]
    counts = body["counts"]
    assert (counts["emergencies"], counts["closed"]) == (6, 5)
    # Made, given up on, and late: the contacts that have come round.
    assert (counts["contacts_done"], counts["contacts_missed"],
            counts["contacts_overdue"]) == (50, 2, 3)
    assert counts["contacts"] == 55 and body["contact_completion"] == 90.9
    # Some diets improved, and not all of them.
    assert 0 < counts["gaps_closed"] < counts["gaps_measured"]
    assert body["ifa_adherence"] == 90.9
    assert 50 < body["mdd_women"] < 100 and body["mdd_women_n"] >= 15
    for key in ("reach_rate", "contact_completion", "ifa_adherence",
                "mdd_women", "nutrition_gaps_closed", "referral_closure_rate"):
        assert 0 <= body[key] <= 100, key


def test_the_worklist_reads_as_a_caseload(client, auth):
    body = client.get("/api/worklist", headers=auth).json()
    assert body["counts"] == {"red": 3, "amber": 6, "green": 13}
    assert [row["name"] for row in body["patients"][:3]] == [
        "Amina Fuseini", "Hawa Sulemana", "Sadia Haruna"]
    cases = client.get("/api/emergencies", headers=auth).json()
    cases = cases if isinstance(cases, list) else cases["emergencies"]
    assert len(cases) == 1 and cases[0]["status"] == "pending_validation"


# ------------------------------------------------ contacts before enrolment


def test_a_woman_who_joins_at_36_weeks_owes_nothing_from_before(client, auth, db):
    before = client.get("/api/metrics", headers=auth).json()

    r = client.post("/api/patients", headers=auth, json={
        "name": "Late Joiner", "phone": "+233240000931", "community": "Kpale",
        "region": "Northern", "consent": True,
        "edd": (TODAY + dt.timedelta(weeks=4)).isoformat()})
    assert r.status_code == 200, r.text
    patient_id = r.json()["id"]

    body = client.get("/api/contacts/schedule/" + patient_id, headers=auth).json()
    assert body["enrolled_on"] == TODAY.isoformat()
    by_week = {c["week"]: c for c in body["contacts"]}
    assert [by_week[w]["status"] for w in (12, 20, 26, 30, 34)] == [
        "before_enrolment"] * 5
    assert [by_week[w]["status"] for w in (36, 38, 40)] == ["pending"] * 3
    # Not due and not overdue: week 12 is not "six months late".
    assert not any(c["overdue"] for c in body["contacts"])
    assert body["summary"] == {"scheduled": 3, "done": 0, "missed": 0,
                               "overdue": 0, "before_enrolment": 5}

    # On the due list for the one contact that is hers, and only that.
    due = client.get("/api/contacts/due", headers=auth).json()
    hers = [row for row in due["due"] if row["name"] == "Late Joiner"]
    assert [(row["week"], row["overdue"]) for row in hers] == [(36, False)]
    assert due["overdue"] == 3, "she added to the overdue count"

    # The scheduler is never handed one, so it is never rung.
    assert all(c.status == "pending" for c in services.due_contacts(db))
    assert [c.week for c in services.due_contacts(db)
            if c.patient_id == patient_id] == [36]

    # And no figure moved: five contacts nobody could have made are not five
    # contacts the programme failed to make.
    after = client.get("/api/metrics", headers=auth).json()
    assert after["counts"]["contacts"] == before["counts"]["contacts"]
    assert after["contact_completion"] == before["contact_completion"]


def test_she_joined_when_she_was_enrolled_not_when_the_phone_found_signal(
        client, auth, db):
    """Enrolled ten days ago with no signal, synced today. The contact that
    fell due five days ago was hers to have, and is late."""
    enrolled = dt.datetime.utcnow() - dt.timedelta(days=10)
    edd = TODAY + dt.timedelta(days=280 - (30 * 7 + 5))      # 30 weeks, 5 days
    r = client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": "history-offline-enrol-1", "event_type": "enrolment",
        "payload": {"name": "Offline Joiner", "phone": "+233240000932",
                    "community": "Kpale", "language": "dagbani",
                    "region": "Northern", "consent": True,
                    "edd": edd.isoformat()},
        "occurred_at": enrolled.isoformat(), "device_id": "phone-h"}]})
    assert r.status_code == 200, r.text
    db.expire_all()
    patient = _woman(db, "Offline Joiner")

    body = client.get("/api/contacts/schedule/" + patient.id, headers=auth).json()
    assert body["enrolled_on"] == enrolled.date().isoformat()
    by_week = {c["week"]: c for c in body["contacts"]}
    assert [by_week[w]["status"] for w in (12, 20, 26)] == ["before_enrolment"] * 3
    assert by_week[30]["status"] == "pending" and by_week[30]["overdue"] is True
    assert body["summary"]["overdue"] == 1

    due = client.get("/api/contacts/due", headers=auth).json()
    hers = [row for row in due["due"] if row["name"] == "Offline Joiner"]
    assert [(row["week"], row["days_overdue"]) for row in hers] == [(30, 5)]


def test_schedules_built_before_the_rule_are_put_right_at_startup(db):
    """An existing database holds early contacts as pending, or as missed once
    the scheduler had rung three times for a visit that was never owed."""
    cho = db.query(User).filter(User.phone == CHO).one()
    edd = TODAY + dt.timedelta(weeks=4)                       # 36 weeks today
    patient = Patient(name="Old Schedule", phone="+233240000933",
                      community="Kpale", region="Northern", language="dagbani",
                      edd=edd, consent=True, consent_at=dt.datetime.utcnow(),
                      assigned_cho_id=cho.id, facility_id=cho.facility_id)
    db.add(patient)
    db.flush()
    ev.append(db, patient_id=patient.id, actor_id=cho.id,
              event_type=ev.ENROLMENT, payload={"community": "Kpale"})
    conception = edd - dt.timedelta(weeks=40)
    as_it_was = {12: "missed", 20: "done", 26: "pending", 30: "pending",
                 34: "pending", 36: "pending", 38: "pending", 40: "pending"}
    for week, status in as_it_was.items():
        db.add(Contact(patient_id=patient.id, week=week, kind="anc",
                       due_date=conception + dt.timedelta(weeks=week),
                       status=status))
    ev.refresh_state(db, patient.id)
    db.commit()

    assert services.settle_contacts_before_enrolment(db) == 4
    db.commit()
    now = {c.week: c.status for c in
           db.query(Contact).filter(Contact.patient_id == patient.id)}
    assert now == {12: "before_enrolment",
                   # She was spoken to, whatever the week was called.
                   20: "done",
                   26: "before_enrolment", 30: "before_enrolment",
                   34: "before_enrolment",
                   # Due today and ahead: hers.
                   36: "pending", 38: "pending", 40: "pending"}
    assert services.settle_contacts_before_enrolment(db) == 0, "not a one-off"

    # The seeded women were untouched by it: nothing of theirs was wrong.
    hawa = _woman(db, "Hawa Sulemana")
    assert db.query(Contact).filter(Contact.patient_id == hawa.id,
                                    Contact.status == "done").count() == 4


# ------------------------------------------------------ which database it is


def test_the_database_says_which_one_it_is(client, auth, db):
    r = client.post("/api/auth/login", json={"phone": CHO, "pin": "1234"})
    body = r.json()
    assert set(body) == {"token", "user", "epoch"}
    epoch = body["epoch"]
    assert isinstance(epoch, str) and len(epoch) == 16
    assert "epoch" not in body["user"]

    me = client.get("/api/auth/me", headers=auth).json()
    assert me["epoch"] == epoch and me["phone"] == CHO
    # No sign-in needed: it is an id, not a secret, and a page that has not
    # signed in yet is exactly the one that needs to ask.
    health = client.get("/api/health")
    assert health.status_code == 200 and health.json()["epoch"] == epoch


def test_the_epoch_is_the_same_after_a_restart(client, db, monkeypatch):
    from app import main

    before = store.epoch(db)
    db.commit()
    # A new process knows nothing until startup has asked the database.
    monkeypatch.setitem(store._EPOCH, "value", None)
    assert client.get("/api/health").json()["epoch"] is None
    main.on_startup()
    assert client.get("/api/health").json()["epoch"] == before

    # Nor does seeding again change it, which is what startup does on a
    # database that is already there.
    seed(db)
    db.commit()
    assert store.epoch(db) == before


def test_starting_again_adds_nothing_to_a_database_that_exists(db):
    """backfill() fills blanks in the demo caseload. It is not a second seed:
    whatever is in a database by now is somebody's work."""
    hawa = _woman(db, "Hawa Sulemana")
    hawa.minutes_to_facility, hawa.road_condition = None, None
    db.commit()
    tables = (Patient, Event, Emergency, Dispatch, Contact, Driver, Message)
    before = [db.query(model).count() for model in tables]

    seed(db)
    db.commit()
    db.expire_all()
    assert [db.query(model).count() for model in tables] == before
    assert (hawa.minutes_to_facility, hawa.road_condition) == (55, "poor")
    assert _state(db, hawa).reason_codes == ["muac.mother_low", "access.remote"]


def test_a_programmes_own_database_is_given_no_demo_history(tmp_path):
    own = create_engine("sqlite:///" + str(tmp_path / "programme.db"))
    Base.metadata.create_all(bind=own)
    session = sessionmaker(bind=own, autoflush=False)()
    try:
        session.add(User(name="A real worker", phone="+233209990001",
                         pin_hash="x", role="cho"))
        session.commit()
        seed(session)
        session.commit()
        for model in (Patient, Event, Emergency, Dispatch, Contact, Driver):
            assert session.query(model).count() == 0, model.__name__
        assert session.query(User).count() == 1
    finally:
        session.close()
        own.dispose()


# -------------------------------------------------- rebuilding the database


def test_a_rebuild_tells_the_same_story_under_a_new_id(db):
    from app import stage

    story, epoch = _story(db), store.epoch(db)
    # What this module added is not part of it.
    added = {"+233240000931", "+233240000932", "+233240000933"}
    for key in ("women", "events", "contacts"):
        story[key] = [row for row in story[key] if row[0] not in added]

    statements = {"n": 0}

    def count(*args):
        statements["n"] += 1
    sa_event.listen(engine, "before_cursor_execute", count)
    try:
        stage.reset(db)
    finally:
        sa_event.remove(engine, "before_cursor_execute", count)
    db.commit()
    db.expire_all()

    assert _story(db) == story
    assert store.epoch(db) != epoch, "a rebuilt database kept the old id"
    # A presenter is waiting on this. Written row by row it was several
    # thousand statements; the ceiling is here so that it does not go back.
    assert statements["n"] < 1000


def test_the_seed_rings_nobody_whatever_provider_is_set(db, monkeypatch):
    """Its emergencies go through the functions that text a family and ring a
    driver, and every number in it is made up."""
    from app import stage
    from app.telephony.africastalking import AfricasTalkingProvider

    def refuse(*args, **kwargs):
        raise AssertionError("the seed reached for a real provider")
    monkeypatch.setattr(AfricasTalkingProvider, "send_sms", refuse)
    monkeypatch.setattr(AfricasTalkingProvider, "place_call", refuse)

    store.set_value(db, "telephony_provider", store.AFRICASTALKING)
    db.commit()
    try:
        stage.reset(db)
        db.commit()
        assert store.get(db, "telephony_provider") == store.AFRICASTALKING, \
            "the override outlived the seed"
        assert {m.provider for m in db.query(Message).all()} == {"simulator"}
        assert db.query(Emergency).filter(Emergency.status == "closed").count() == 5
        # One piece of work: a driver's call commits, and the seed's must not.
        assert db.commit.__func__ is type(db).commit
    finally:
        store.set_value(db, "telephony_provider", store.SIMULATOR)
        db.commit()
