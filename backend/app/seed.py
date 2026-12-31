"""Demo data: a CHPS zone you can actually walk a judge through.

Seeded once, only into an empty database. The caseload is built so that opening
the worklist shows the whole argument in one screen: a RED that came from a
phone call, an AMBER that came from a MUAC tape, and a GREEN whose diet was fine.
"""
import datetime as dt
import uuid

from sqlalchemy.orm import Session

from . import events as ev
from . import services
from .models import Driver, Facility, NurseShift, Patient, User
from .security import hash_pin

DEFAULT_PIN = "1234"

# The four workers the demo is seeded with. Their numbers and their PIN are
# printed in the README, which is the point of a demo and the reason two
# things elsewhere ask this list: a sign-in lockout on the public demo must
# not be something a stranger can trip for everybody, and a database holding
# any worker who is not one of these is somebody's programme, not a demo.
SEEDED_WORKER_PHONES = ("+233200000001", "+233200000002", "+233200000003",
                        "+233200000004")


def worker_pin_hashes() -> list:
    """One hash of the demo PIN for each seeded worker.

    Split out so that a reset can do this slow, deliberate arithmetic before
    it deletes anything, instead of in the middle of a write that has every
    other request waiting on SQLite's one lock.
    """
    return [hash_pin(DEFAULT_PIN) for _ in SEEDED_WORKER_PHONES]


# The demo database is rebuilt from nothing far more often than "once": the
# free host starts every wake-up on an empty disk, and so does every deploy.
# Ids used to be random, so each rebuild gave the same four workers and the
# same five women new ones. A token issued before the rebuild then named a
# user that did not exist -- 401, shown as "Session expired" -- and everything
# a browser had kept offline was filed under patients who were gone.
#
# Seeded rows therefore get an id derived from the one thing about them that
# does not change, their phone number. Rows a person creates are untouched:
# they still get a UUIDv7 from the column default.
_SEED_NAMESPACE = uuid.UUID("4d616269-6120-4169-8053-656564656421")


def seeded_id(kind: str, phone: str) -> str:
    return str(uuid.uuid5(_SEED_NAMESPACE, "{}:{}".format(kind, phone)))


def seed(db: Session, pin_hashes: list = None) -> None:
    if db.query(User).count() > 0:
        backfill(db)
        return

    today = dt.date.today()
    hashes = list(pin_hashes or worker_pin_hashes())

    kpale = Facility(id=seeded_id("facility", "+233200000010"),
                     name="Kpale CHPS Compound", community="Kpale",
                     region="Northern", phone="+233200000010")
    tamale = Facility(id=seeded_id("facility", "+233200000011"),
                      name="Tamale West Hospital", community="Tamale",
                      region="Northern", phone="+233200000011")
    db.add_all([kpale, tamale])
    from .language import pipeline as language_pipeline
    for lang in language_pipeline.ALL_LANGUAGES:
        language_pipeline.sync_catalogue(db, lang)

    db.flush()

    cho = User(id=seeded_id("user", "+233200000001"),
               name="Fatima Abdulai", phone="+233200000001",
               pin_hash=hashes[0], role="cho", community="Kpale",
               facility_id=kpale.id, language="dagbani")
    nutritionist = User(id=seeded_id("user", "+233200000002"),
                        name="Dawuda Mardia", phone="+233200000002",
                        pin_hash=hashes[1], role="nutrition_officer",
                        community="Kpale", facility_id=kpale.id)
    nurse_one = User(id=seeded_id("user", "+233200000003"),
                     name="Sister Ayisha", phone="+233200000003",
                     pin_hash=hashes[2], role="nurse",
                     community="Kpale", facility_id=kpale.id)
    nurse_two = User(id=seeded_id("user", "+233200000004"),
                     name="Sister Mariama", phone="+233200000004",
                     pin_hash=hashes[3], role="nurse",
                     community="Tamale", facility_id=tamale.id)
    db.add_all([cho, nutritionist, nurse_one, nurse_two])
    db.flush()

    db.add_all([
        NurseShift(user_id=nurse_one.id, facility_id=kpale.id, on_call=True,
                   position=1),
        NurseShift(user_id=nurse_two.id, facility_id=tamale.id, on_call=True,
                   position=2),
    ])

    db.add_all([
        Driver(name="Iddrisu Mohammed", phone="+233200000021", community="Kpale",
               vehicle_type="motorking", accepted_count=7, offered_count=8),
        Driver(name="Alhassan Yakubu", phone="+233200000022", community="Kpale",
               vehicle_type="car", accepted_count=3, offered_count=7),
        Driver(name="Salifu Braimah", phone="+233200000023", community="Sagnarigu",
               vehicle_type="motorbike", accepted_count=2, offered_count=3),
    ])
    db.flush()

    # Distance and road are part of every one of these, because they are part
    # of the clinical decision: the same danger sign is seen tonight or this
    # week depending on how long it takes her to get there. A demo caseload
    # with the field blank teaches the wrong lesson about what the engine
    # actually weighs.
    people = [
        # (name, phone, community, weeks, affordability, taboos, minutes, road)
        ("Amina Fuseini", "+233240000001", "Kpale", 32, "low", ["eggs"]),
        ("Zeinab Mahama", "+233240000002", "Kpale", 24, "low", []),
        ("Hawa Sulemana", "+233240000003", "Kpale", 36, "medium", []),
        ("Memuna Iddris", "+233240000004", "Sagnarigu", 12, "low", []),
        ("Rahma Osman", "+233240000005", "Kpale", 28, "low", ["goat"]),
    ]

    created = []
    for name, phone, community, weeks, affordability, taboos in people:
        minutes, road = DEMO_GEOGRAPHY[phone]
        edd = today + dt.timedelta(weeks=(40 - weeks))
        patient = Patient(
            id=seeded_id("patient", phone),
            name=name, phone=phone, secondary_phone="+233240000099",
            language="dagbani", community=community, region="Northern",
            lmp=edd - dt.timedelta(days=280), edd=edd,
            affordability=affordability, taboos=taboos, consent=True,
            minutes_to_facility=minutes, road_condition=road,
            consent_at=dt.datetime.utcnow(), assigned_cho_id=cho.id,
            facility_id=kpale.id)
        db.add(patient)
        db.flush()
        ev.append(db, patient_id=patient.id, actor_id=cho.id,
                  event_type=ev.ENROLMENT,
                  payload={"community": community, "weeks": weeks})
        ev.append(db, patient_id=patient.id, actor_id=cho.id,
                  event_type=ev.CONSENT_GIVEN, payload={"scope": ["scheduled_calls"]})
        services.build_contact_schedule(db, patient)
        created.append(patient)

    amina, zeinab, hawa, memuna, rahma = created
    day = dt.datetime.utcnow()

    # Amina: a RED that arrived by phone, not by visit. This is the whole point
    # of proactive outreach -- nobody would have known.
    ev.append(db, patient_id=amina.id, actor_id="system",
              event_type=ev.DANGER_SIGNS,
              occurred_at=day - dt.timedelta(hours=3),
              payload={"signs": ["bleeding"], "denied": ["fever", "convulsions"],
                       "source": "ivr"})
    ev.append(db, patient_id=amina.id, actor_id="system",
              event_type=ev.CALL_COMPLETED,
              occurred_at=day - dt.timedelta(hours=3),
              payload={"outcome": "completed"})

    # Zeinab: two low dietary scores in a row -- a pattern, not a bad week.
    for offset, score in ((14, 3), (2, 3)):
        ev.append(db, patient_id=zeinab.id, actor_id="system",
                  event_type=ev.DIET_RECALL,
                  occurred_at=day - dt.timedelta(days=offset),
                  payload={"instrument": "mdd_w", "score": score, "total": 10,
                           "present": ["grains", "other_veg", "nuts_seeds"],
                           "missing": ["pulses", "dairy", "flesh", "eggs",
                                       "dark_leafy", "vita_fruit_veg",
                                       "other_fruit"]})
    ev.append(db, patient_id=zeinab.id, actor_id=cho.id, event_type=ev.IFA,
              occurred_at=day - dt.timedelta(days=2), payload={"adherent": False})

    # Hawa: undernourished on the tape, which the phone would never have caught.
    ev.append(db, patient_id=hawa.id, actor_id=cho.id, event_type=ev.MUAC,
              occurred_at=day - dt.timedelta(days=1),
              payload={"subject": "mother", "value_cm": 21.4})

    # Memuna: a good contact. Green exists so the worklist is not all alarm.
    ev.append(db, patient_id=memuna.id, actor_id="system",
              event_type=ev.DIET_RECALL, occurred_at=day - dt.timedelta(days=3),
              payload={"instrument": "mdd_w", "score": 7, "total": 10,
                       "present": ["grains", "pulses", "nuts_seeds", "flesh",
                                   "dark_leafy", "other_veg", "other_fruit"],
                       "missing": ["dairy", "eggs", "vita_fruit_veg"]})
    ev.append(db, patient_id=memuna.id, actor_id="system",
              event_type=ev.CALL_COMPLETED,
              occurred_at=day - dt.timedelta(days=3),
              payload={"outcome": "completed"})

    # Rahma: silence. Three misses is not safety -- it is a reason to walk there.
    for offset in (5, 3, 1):
        ev.append(db, patient_id=rahma.id, actor_id="system",
                  event_type=ev.CALL_ATTEMPTED,
                  occurred_at=day - dt.timedelta(days=offset),
                  payload={"outcome": "unreachable"})

    # Amina's circle is complete; the others are deliberately partial, because
    # a demo where every record is perfect teaches a judge nothing about what
    # the product does when it is not.
    from .models import CareCircleMember
    db.add_all([
        CareCircleMember(patient_id=amina.id, role="decision_maker",
                         name="Mahamadu Fuseini", phone="+233240000101",
                         detail="Husband", confirmed=True),
        CareCircleMember(patient_id=amina.id, role="driver",
                         name="Iddrisu Mohammed", phone="+233200000021",
                         detail="Motorking", confirmed=True),
        # A payer is a person, not a scheme. The card matters, but so does
        # who is carrying it -- "NHIS" as a name told the facility nothing
        # about who to expect or ring.
        CareCircleMember(patient_id=amina.id, role="payer",
                         name="Mahamadu Fuseini", phone="+233240000101",
                         detail="NHIS 1234567890", confirmed=True),
        CareCircleMember(patient_id=amina.id, role="emergency",
                         name="Salamatu Fuseini", phone="+233240000102",
                         detail="Sister", confirmed=True),
        CareCircleMember(patient_id=zeinab.id, role="decision_maker",
                         name="Abu Mahama", phone="+233240000103",
                         detail="Husband", confirmed=False),
        CareCircleMember(patient_id=hawa.id, role="emergency",
                         name="Fati Sulemana", phone="+233240000104",
                         detail="Mother", confirmed=True),
    ])
    db.flush()

    for patient in created:
        ev.refresh_state(db, patient.id)

    from .models import PatientState
    amina_state = db.get(PatientState, amina.id)
    if amina_state and amina_state.risk_level == "red":
        services.raise_emergency(db, amina, amina_state.reason_codes or [],
                                 source="ivr")

    db.flush()


# ------------------------------------------------------- an existing database

# Distance and road for the seeded caseload, keyed by name. Kept here rather
# than inline so the backfill below and the first-run seed cannot drift.
# Keyed on the seeded PHONE NUMBER, not the name. A name is not an identifier:
# "Amina Fuseini" is an ordinary name in Dagbon, and matching on it would have
# written demo geography into a real woman's record on any deployment that
# happened to enrol someone called that. These five numbers exist only in the
# demo caseload.
DEMO_GEOGRAPHY = {
    "+233240000001": (95, "poor"),
    "+233240000002": (40, "fair"),
    "+233240000003": (55, "poor"),
    "+233240000004": (20, "good"),
    "+233240000005": (70, "fair"),
}


def backfill(db: Session) -> None:
    """Fill in demo facts added after a database was first seeded.

    seed() returns early when users already exist, which is right -- it must
    never overwrite real work. But a deployment whose disk survives a release
    then keeps the caseload it was first seeded with for ever, so a field added
    later is simply absent on the live demo. Distance is the one that matters:
    without it the risk engine's access rule cannot fire, and that rule is a
    third of the argument this platform makes.

    Only ever fills a blank. Anything already recorded is left alone, so this
    cannot quietly rewrite something a worker entered.
    """
    touched = []
    for phone, (minutes, road) in DEMO_GEOGRAPHY.items():
        patient = db.query(Patient).filter(Patient.phone == phone).first()
        if patient is None:
            continue
        changed = False
        if patient.minutes_to_facility is None:
            patient.minutes_to_facility = minutes
            changed = True
        if not patient.road_condition:
            patient.road_condition = road
            changed = True
        if changed:
            touched.append(patient.id)

    if not touched:
        return

    # Only the ones that changed. Re-folding every patient on the way up is
    # fine for a demo caseload of five and is a slow, pointless startup on a
    # database with thousands -- and startup is the one place a slow loop
    # stops the service existing rather than merely being slow.
    db.flush()
    for patient_id in touched:
        ev.refresh_state(db, patient_id)
    print("seed: filled in geography for {} demo patients".format(len(touched)))
