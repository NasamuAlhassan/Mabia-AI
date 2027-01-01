"""Demo data: a CHPS zone you can actually walk a judge through.

Seeded once, only into an empty database. Two things are written.

The first is today. The caseload is built so that opening the worklist shows
the whole argument in one screen: a RED that came from a phone call, an AMBER
that came from a MUAC tape, and a GREEN whose diet was fine.

The second is the four months before today. A caseload enrolled this morning
has no contact behind it, no emergency anyone closed and no diet that
improved, so every figure a programme is judged by reads as nothing: no woman
reached care, no contact completed, no gap closed. So the women here joined
over the life of a programme, and what has happened to them since is written
the way the programme would have written it -- the same events, in the order
they happened, and the emergencies through the same functions a live one goes
through.
"""
import datetime as dt
import random
import uuid
from contextlib import contextmanager
from functools import partial

from sqlalchemy import event as flushes
from sqlalchemy.orm import Session

from . import events as ev
from . import services
from . import settings_store as store
from .engines.nutrition import MDD_W, Recall, recommend
from .ids import uuid7
from .models import (CallSession, CareCircleMember, Dispatch, Driver,
                     Event, Facility, Message, NurseShift, Patient,
                     PatientState, User)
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


# ------------------------------------------------------------- the caseload

# How long the programme in the demo has been running. Nobody joined before
# it started, which is why the women furthest along were enrolled at sixteen
# and nineteen weeks and not at ten: they were already that far when it began.
PROGRAMME_WEEKS = 17

# Variety that carries no meaning: the minute a call was answered, a few
# millimetres on a tape. Seeded, so that two rebuilds tell the same story.
_VARIETY = 2027

# A health worker sees each woman at home about this often, with a tape.
_VISIT_EVERY_DAYS = 35

# What was on the plate yesterday, as the food groups the recall asks about.
# Each is the one before it with something added, which is how a diet
# actually improves here: beans first, then fish, then fruit.
_PLATES = {
    "plain": ["grains", "other_veg", "nuts_seeds", "dark_leafy"],
    "beans": ["grains", "other_veg", "nuts_seeds", "dark_leafy", "pulses"],
    "fish": ["grains", "other_veg", "nuts_seeds", "dark_leafy", "pulses",
             "flesh"],
    "fruit": ["grains", "other_veg", "nuts_seeds", "dark_leafy", "pulses",
              "flesh", "vita_fruit_veg"],
    "full": ["grains", "other_veg", "nuts_seeds", "dark_leafy", "pulses",
             "flesh", "vita_fruit_veg", "dairy"],
}


def _woman(name, phone, community, weeks, days=0, *, joined,
           language="dagbani", affordability="low", taboos=(), **story):
    """One woman: who she is, how far along, and what is particular to her.

    `weeks` and `days` are her pregnancy today. `joined` is how many days ago
    she was enrolled. Everything else is her story, and every key is optional:

      tape       arm measurements at her home visits, the first at enrolment
      tablets    whether she was taking iron and folic acid at each of them
      plates     what she had eaten at each contact that asked, in order
      second_look  (days ago, plate): the nutrition officer's own recall
      slow       {week: n}: she answered that contact after n unanswered calls
      missed     weeks of contacts given up on after three calls
      silent     her contact that fell due this week is still being rung
      reported   {week: [signs]}: what she said yes to on that call
      circle     her care circle: (role, name, phone, detail, confirmed)
      second_phone  another number she can be reached on

    A past emergency is not here: those are in _EMERGENCIES, by her number.
    """
    return dict(name=name, phone=phone, community=community,
                gestation=weeks * 7 + days, joined=joined,
                language=language, affordability=affordability,
                taboos=list(taboos), **story)


# Past emergencies, keyed by the woman's number. Five of them, and each loses
# or keeps her at a different step, because that is what the funnel on the
# reports page is for:
#
#   found      "ivr" on a scheduled call, "hotline" when she rang herself,
#              "visit" when the health worker was in the room
#   week       the scheduled contact it was found on, or
#   when       (days ago, hour, minute) for one that was not a contact
#   confirm    minutes until the health worker confirmed it
#   drivers    each driver's answer in the order the cascade rang them, and
#              the minutes he took: "accepted", "declined" or "no_answer"
#   on_the_road  what the driver said when he was rung on the way
#   arrived    whether she reached the facility
#   closed     minutes after the last of those that the outcome was recorded
#   after      (days later, note): the home visit that followed
_EMERGENCIES = {
    # The first one, in the programme's first month. She rang the hotline
    # herself at night; the car did not pick up and the motorking did.
    "+233240000012": dict(
        found="hotline", when=(105, 21, 40), signs=["bleeding"], confirm=7,
        drivers=[("no_answer", 2), ("accepted", 3)], arrived=True, closed=650,
        on_the_road="Has her in the motorking. Ten minutes from the compound.",
        outcome="care_received",
        note="Bleeding settled after treatment at the CHPS compound. Kept "
             "overnight and sent home to rest.",
        after=(3, "Seen at home after her night at the compound. No bleeding "
                  "since. Resting, and her husband has the hotline number.")),
    # The one that did not reach care. Found on her week-20 call, and every
    # driver on the roster then lived somewhere else: two could not come and
    # the third did not answer. The two drivers nearer her joined a week
    # later, which is what a coverage gap looks like once it has a name.
    "+233240000019": dict(
        found="ivr", week=20, clock=(8, 25), signs=["bleeding"], confirm=9,
        drivers=[("declined", 3), ("declined", 2), ("no_answer", 2)],
        arrived=False, closed=410, outcome="not_reached",
        note="No driver could come: Kumbungu had none of its own and the "
             "three in Kpale and Sagnarigu were away or did not answer. Seen "
             "at home in the afternoon, and the bleeding had stopped.",
        after=(1, "Home visit the morning after. No bleeding overnight. "
                  "Advised to rest and to ring the hotline at once if it "
                  "starts again.")),
    # The cascade working. Found on her week-30 call; the driver she had
    # named was out on another job, so the next one was rung and came.
    "+233240000024": dict(
        found="ivr", week=30, clock=(8, 40), signs=["severe_headache"],
        confirm=5, drivers=[("declined", 2), ("accepted", 4)], arrived=True,
        closed=2950, outcome="care_received",
        on_the_road="Picked her up in Tolon. On the Tamale road, about "
                    "half an hour out.",
        note="Blood pressure was very high. Referred on to Tamale West "
             "Hospital, treated, and sent home after two days on medicine.",
        after=(6, "Seen at home after the hospital. Taking her medicine, "
                  "no headache, blood pressure to be checked at every "
                  "contact from now on.")),
    # Distance making an ordinary symptom urgent. A fever is a visit this
    # week for a woman near care; a hundred minutes out on a poor road it is
    # not left overnight. The health worker was in the room and confirmed it
    # there.
    "+233240000026": dict(
        found="visit", when=(12, 11, 20), signs=["fever"], confirm=2,
        drivers=[("accepted", 6)], arrived=True, closed=185,
        outcome="care_received",
        on_the_road="On the way with her and her mother.",
        note="Malaria confirmed by a rapid test and treated. Sent home the "
             "same afternoon.",
        after=(4, "Fever gone. Finished her malaria medicine. Sleeping "
                  "under the net.")),
    # The family said no. A driver was at the door and she did not leave the
    # compound, so she is still red today with nothing open: the case is
    # closed and the danger sign is not.
    "+233240000025": dict(
        found="hotline", when=(2, 20, 50), signs=["severe_headache"],
        confirm=6, drivers=[("accepted", 5)], arrived=False, closed=635,
        outcome="refused",
        note="Her husband's family would not let her travel at night. She "
             "still has the headache. Go with a nurse and check her blood "
             "pressure."),
}

# The two drivers who joined after the morning nobody could be found to
# fetch a woman from Kumbungu.
_JOINED_LATER = 84          # days ago


def _women() -> list:
    # One household phone between the five, as it has always been seeded.
    _SHARED = "+233240000099"
    return [
        # The five the demo's story is told through. Who they are and how
        # they stand today has not changed; what they have now is a past.
        _woman("Amina Fuseini", "+233240000001", "Kpale", 32, joined=112,
               second_phone=_SHARED, taboos=["eggs"],
               tape=(25.2, 25.0, 24.9), plates=("fish",)),
        _woman("Zeinab Mahama", "+233240000002", "Kpale", 24, joined=98,
               second_phone=_SHARED, tape=(24.0, 23.8), plates=("beans",)),
        _woman("Hawa Sulemana", "+233240000003", "Kpale", 36, joined=119,
               second_phone=_SHARED, affordability="medium",
               tape=(24.0, 23.6, 23.4), plates=("beans", "fruit"),
               slow={30: 1}),
        _woman("Memuna Iddris", "+233240000004", "Sagnarigu", 12, joined=14,
               second_phone=_SHARED, tape=(26.1,)),
        _woman("Rahma Osman", "+233240000005", "Kpale", 28, joined=119,
               second_phone=_SHARED, taboos=["goat"],
               tape=(24.4, 24.5, 24.7), plates=("plain", "fish")),

        # --- Kpale
        _woman("Mariama Alhassan", "+233240000011", "Kpale", 26, joined=105,
               plates=("plain",), slow={20: 2},
               circle=[("decision_maker", "Alhassan Sayibu", "+233240000112",
                        "Husband", True)]),
        _woman("Rukaya Baba", "+233240000012", "Kpale", 34, joined=119,
               plates=("fish",),
               circle=[("decision_maker", "Abdul-Karim Sayibu",
                        "+233240000105", "Husband", True)]),
        _woman("Salamatu Yakubu", "+233240000013", "Kpale", 38, 3, joined=112,
               plates=("beans", "full"), silent=True,
               circle=[("emergency", "Fulera Yakubu", "+233240000113",
                        "Sister", True)]),

        # --- Sagnarigu
        _woman("Sanatu Iddrisu", "+233240000014", "Sagnarigu", 30, 1,
               joined=98, plates=("fish",), silent=True),
        _woman("Zenabu Mohammed", "+233240000015", "Sagnarigu", 20, 2,
               joined=63, tablets=(False, True), plates=("plain",),
               second_look=(37, "fish"), silent=True),
        _woman("Lamisi Abugri", "+233240000017", "Sagnarigu", 23, 2,
               joined=84, language="kusaal", plates=("beans",)),
        _woman("Nafisa Garba", "+233240000018", "Sagnarigu", 28, 5, joined=74,
               language="hausa", tape=(25.1, 25.0, 24.8),
               tablets=(True, True, False), plates=("plain",)),
        _woman("Yaa Mensah", "+233240000027", "Sagnarigu", 35, 2, joined=84,
               language="twi", affordability="medium",
               plates=("fruit", "full"), slow={30: 1},
               circle=[("payer", "Kwame Mensah", "+233240000114",
                        "NHIS 3456789012", True)]),

        # --- Kumbungu
        _woman("Samata Dawuni", "+233240000019", "Kumbungu", 33, 1,
               joined=112, plates=("plain",), second_look=(29, "fish"),
               circle=[("decision_maker", "Sumani Zakaria", "+233240000106",
                        "Husband", True)]),
        _woman("Rabiatu Ziblim", "+233240000020", "Kumbungu", 36, 2,
               joined=119, plates=("plain", "fruit"), missed=(30,),
               reported={36: ["fever"]}),
        _woman("Suweiba Nantogma", "+233240000021", "Kumbungu", 14, 3,
               joined=21, plates=("fruit",)),
        _woman("Kande Seidu", "+233240000022", "Kumbungu", 25, 4, joined=77,
               tape=(23.6, 23.1, 22.6)),
        _woman("Shetu Abukari", "+233240000023", "Kumbungu", 31, 6,
               joined=105, taboos=["eggs"], missed=(26,)),

        # --- Tolon
        _woman("Wasila Issah", "+233240000016", "Tolon", 16, 4, joined=42,
               tablets=(False, True), plates=("plain",)),
        _woman("Rahinatu Andani", "+233240000024", "Tolon", 39, 1, joined=119,
               affordability="medium", plates=("beans", "fish", "fruit"),
               circle=[("decision_maker", "Inusah Shaibu", "+233240000107",
                        "Husband", True),
                       ("driver", "Yussif Neindow", "+233200000025",
                        "Motorking", True),
                       ("payer", "Inusah Shaibu", "+233240000107",
                        "NHIS 2345678901", True),
                       ("emergency", "Azara Shaibu", "+233240000108",
                        "Mother-in-law", True)]),
        _woman("Sadia Haruna", "+233240000025", "Tolon", 27, 3, joined=77,
               plates=("plain",),
               circle=[("decision_maker", "Mutawakil Alidu", "+233240000109",
                        "Husband", True),
                       ("emergency", "Adisa Alidu", "+233240000110",
                        "Mother-in-law", False)]),
        _woman("Zuwera Adam", "+233240000026", "Tolon", 18, 6, joined=42,
               tape=(24.8,),
               circle=[("decision_maker", "Abdul-Razak Musah",
                        "+233240000111", "Husband", True)]),
    ]


@contextmanager
def _rehearsal(db: Session):
    """Write the caseload without ringing anyone, and as one piece of work.

    Two things the functions a live emergency goes through do that a seed must
    not. They send: so for as long as this is open the provider is the
    simulator, whatever is configured, because every number here is made up.
    And ringing a driver commits, so that a real network's first callback --
    another request, on another connection -- can find the call. Nothing is
    rung here and nothing calls back, and a reset that rebuilds the demo must
    either finish or leave no trace, so that commit waits for the caller's.
    """
    db.info[store.SEEDING] = True
    db.commit = db.flush
    try:
        yield
    finally:
        del db.commit
        db.info.pop(store.SEEDING, None)


def seed(db: Session, pin_hashes: list = None) -> None:
    if db.query(User).count() > 0:
        backfill(db)
        return

    hashes = list(pin_hashes or worker_pin_hashes())
    with _rehearsal(db):
        _write(db, hashes)
    # A new caseload is a new database as far as a browser is concerned,
    # whether this is a first start or a reset: what it kept is from before.
    store.new_epoch(db)
    db.flush()


def _write(db: Session, hashes: list) -> None:
    today = dt.date.today()
    day = dt.datetime.utcnow()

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

    # Nobody starts with a record. How often each of them has been asked and
    # has come is counted by the cascade as the past emergencies below are
    # played, so the roster and the dispatches behind it cannot disagree.
    started = day - dt.timedelta(weeks=PROGRAMME_WEEKS)
    db.add_all([
        Driver(name="Iddrisu Mohammed", phone="+233200000021", community="Kpale",
               vehicle_type="motorking", created_at=started),
        Driver(name="Alhassan Yakubu", phone="+233200000022", community="Kpale",
               vehicle_type="car", created_at=started),
        Driver(name="Salifu Braimah", phone="+233200000023", community="Sagnarigu",
               vehicle_type="motorbike", created_at=started),
    ])
    db.flush()

    # Distance and road are part of every one of these, because they are part
    # of the clinical decision: the same danger sign is seen tonight or this
    # week depending on how long it takes her to get there. A demo caseload
    # with the field blank teaches the wrong lesson about what the engine
    # actually weighs.
    past = _Past(db, cho, nutritionist, today, day)
    created = {}
    for person in _women():
        patient = past.enrol(person, kpale)
        created[person["phone"]] = patient

    amina, zeinab, hawa, memuna, rahma = (
        created["+23324000000{}".format(n)] for n in range(1, 6))

    # Amina's circle is complete; the others are deliberately partial, because
    # a demo where every record is perfect teaches a judge nothing about what
    # the product does when it is not.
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

    # The four months before today, in the order they happened.
    past.then(past.at(_JOINED_LATER, 10, 30), past.drivers_join)
    past.play()

    # ---- today ------------------------------------------------------------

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

    for patient in created.values():
        ev.refresh_state(db, patient.id)

    amina_state = db.get(PatientState, amina.id)
    if amina_state and amina_state.risk_level == "red":
        services.raise_emergency(db, amina, amina_state.reason_codes or [],
                                 source="ivr")

    db.flush()


# ------------------------------------------------------------------ the past


class _Past:
    """Four months of a programme, played forward in the order it happened.

    Order matters for one reason: the emergencies go through the real
    functions, and those read the world as it stands. Who is rung first
    depends on who was on the roster that week and how each driver had
    answered before; what the health worker is texted depends on what the
    woman's record said at that moment. So nothing is written as it is
    thought of. Each thing that happened is noted with its time, and then the
    whole list is played from the oldest.
    """

    def __init__(self, db, worker, nutritionist, today, now):
        self.db = db
        self.worker = worker
        self.nutritionist = nutritionist
        self.today = today
        self.now = now
        self.rng = random.Random(_VARIETY)
        self.moments = []
        self.written = 0

    def log(self, patient, event_type, when, payload, actor="system",
            device="server") -> None:
        """One event of the past: the row events.append writes, dated then.

        Not through events.append, which looks each id up and writes each row
        on its own. That is right for one event arriving from a phone and is
        most of a second for four months of them, on a reset a presenter is
        waiting for. These ids are new, so there is nothing to look up, and
        the rows go down together at the next flush.

        Each is numbered in the order it was written. A call writes three
        events in the same minute, and replay orders the ones that share a
        time by that number, so which came first is said and not left to the
        order a database happens to return rows in. The server's own stamp is
        nudged on by a microsecond per event for a like reason: a device
        pulling the log pages through it by that stamp, and a tie at the edge
        of a page would be skipped.
        """
        self.written += 1
        self.db.add(Event(
            event_id=uuid7(), patient_id=patient.id, actor_id=actor,
            event_type=event_type, payload=payload, occurred_at=when,
            recorded_at=when, device_id=device, seq=self.written,
            server_received_at=when + dt.timedelta(microseconds=self.written)))

    # -- time

    def at(self, days_ago: int, hour: int, minute: int = 0) -> dt.datetime:
        """A clock time that many days back, and never ahead of now."""
        when = dt.datetime.combine(self.today - dt.timedelta(days=days_ago),
                                   dt.time(hour, minute))
        return min(when, self.now - dt.timedelta(minutes=1))

    def then(self, when: dt.datetime, what) -> None:
        self.moments.append((when, len(self.moments), what))

    def play(self) -> None:
        for when, _, what in sorted(self.moments, key=lambda m: (m[0], m[1])):
            what(when)
        self.db.flush()

    def _morning(self):
        """When the scheduler's call got through: it starts at eight."""
        return 8, self.rng.randrange(4, 56)

    def _daytime(self):
        """When a health worker was at the compound."""
        return self.rng.randrange(10, 16), self.rng.randrange(0, 60, 5)

    # -- enrolment

    def enrol(self, person: dict, facility) -> Patient:
        db = self.db
        minutes, road = DEMO_GEOGRAPHY[person["phone"]]
        joined = self.at(person["joined"], 9, self.rng.randrange(0, 30, 5))
        edd = self.today + dt.timedelta(days=280 - person["gestation"])
        patient = Patient(
            id=seeded_id("patient", person["phone"]),
            name=person["name"], phone=person["phone"],
            secondary_phone=person.get("second_phone"),
            language=person["language"], community=person["community"],
            region="Northern", lmp=edd - dt.timedelta(days=280), edd=edd,
            affordability=person["affordability"], taboos=person["taboos"],
            consent=True, minutes_to_facility=minutes, road_condition=road,
            consent_at=joined, created_at=joined,
            assigned_cho_id=self.worker.id, facility_id=facility.id)
        db.add(patient)
        db.flush()
        self.log(patient, ev.ENROLMENT, joined,
                 {"community": person["community"],
                  "weeks": (person["gestation"] - person["joined"]) // 7},
                 actor=self.worker.id, device="web")
        self.log(patient, ev.CONSENT_GIVEN, joined,
                 {"scope": ["scheduled_calls"]},
                 actor=self.worker.id, device="web")
        # Told when she joined, so a contact that fell due before that is set
        # aside here and is never rung or counted.
        contacts = services.build_contact_schedule(db, patient,
                                                   enrolled=joined)

        for role, name, phone, detail, confirmed in person.get("circle", ()):
            db.add(CareCircleMember(
                patient_id=patient.id, role=role, name=name, phone=phone,
                detail=detail, confirmed=confirmed, created_at=joined,
                confirmed_at=joined if confirmed else None))

        person["patient"] = patient
        # What the advice on her next call takes into account: whether she
        # was taking her tablets when last asked, and what she was last told
        # to eat, so that she is not told the same thing twice.
        person["memory"] = {"tablets": None, "food": None}
        self._visits(person)
        self._contacts(person, contacts)
        story = _EMERGENCIES.get(person["phone"])
        if story and "when" in story:
            days_ago, hour, minute = story["when"]
            self.then(self.at(days_ago, hour, minute),
                      partial(self.emergency, person, story, None))
        if story and story.get("after"):
            self._after(person, story)
        return patient

    # -- home visits

    def _visits(self, person: dict) -> None:
        """A tape and a question about tablets, at enrolment and after."""
        tape = person.get("tape")
        tablets = person.get("tablets", ())
        reading = round(self.rng.uniform(23.9, 27.2), 1)
        index, days_ago = 0, person["joined"]
        # Not in the last few days: what was found this week is written by
        # hand above, and is the part of her record the demo is told from.
        while days_ago >= 3 or index == 0:
            if tape is not None and index >= len(tape):
                break
            value = tape[index] if tape is not None else reading
            taking = tablets[index] if index < len(tablets) else True
            hour, minute = (9, 40) if index == 0 else self._daytime()
            self.then(self.at(days_ago, hour, minute),
                      partial(self.visit, person, value, taking, None, ()))
            reading = max(23.3, round(
                reading + self.rng.choice((-0.2, -0.1, 0.0, 0.1, 0.2, 0.3)), 1))
            index += 1
            days_ago -= _VISIT_EVERY_DAYS

        if person.get("second_look"):
            days_ago, plate = person["second_look"]
            hour, minute = self._daytime()
            self.then(self.at(days_ago, hour, minute),
                      partial(self.recall, person, _PLATES[plate],
                              self.nutritionist.id))

    def visit(self, person, tape, taking, note, denied, when) -> None:
        """What a health worker records at the house: the same events the
        visit form writes."""
        patient = person["patient"]
        by_hand = dict(actor=self.worker.id, device="web")
        if denied:
            self.log(patient, ev.DANGER_SIGNS, when,
                     {"signs": [], "denied": list(denied), "source": "visit"},
                     **by_hand)
        if tape is not None:
            self.log(patient, ev.MUAC, when,
                     {"subject": "mother", "value_cm": tape}, **by_hand)
        if taking is not None:
            self.log(patient, ev.IFA, when, {"adherent": taking}, **by_hand)
            person["memory"]["tablets"] = taking
        if note:
            self.log(patient, ev.VISIT, when, {"note": note}, **by_hand)

    def _after(self, person: dict, story: dict) -> None:
        """The visit that follows an emergency, whichever way it ended."""
        days_after, note = story["after"]
        if "when" in story:
            began = story["when"][0]
        else:
            began = person["gestation"] - story["week"] * 7
        hour, minute = self._daytime()
        self.then(self.at(began - days_after, hour, minute),
                  partial(self.visit, person, None, None, note,
                          story["signs"]))

    # -- diet

    def recall(self, person, plate, actor, when, on_call=False) -> None:
        """One diet recall, scored and advised on by the real engine."""
        patient, memory = person["patient"], person["memory"]
        recall = Recall.from_complete(MDD_W, plate)
        # A call does not repeat the food it named last time; a recall taken
        # in person has no memory of that, and is not given one here.
        advice = recommend(
            recall, region=patient.region, month=when.month,
            affordability=patient.affordability, taboos=patient.taboos or [],
            anaemia_focus=memory["tablets"] is False,
            exclude=[memory["food"]] if on_call and memory["food"] else [])
        payload = {"instrument": recall.instrument, "score": recall.score,
                   "total": recall.total, "missing": recall.missing,
                   "unknown": recall.unknown, "present": recall.present,
                   "message": advice.message if advice else None}
        memory["food"] = None
        if on_call:
            # Said aloud, so the tip about iron is part of what she heard.
            if advice and advice.anaemia_tip:
                payload["message"] += " " + advice.anaemia_tip
            memory["food"] = advice.food["key"] if advice and advice.food else None
            payload["food_key"] = memory["food"]
        self.log(patient, ev.DIET_RECALL, when, payload, actor=actor,
                 device="server" if on_call else "web")

    # -- scheduled contacts

    def _contacts(self, person: dict, contacts: list) -> None:
        """Every contact that has come round since she joined."""
        gestation = person["gestation"]
        story = _EMERGENCIES.get(person["phone"]) or {}
        plates = list(person.get("plates", ()))
        for contact in sorted(contacts, key=lambda c: c.week):
            ago = gestation - contact.week * 7
            if contact.status != "pending" or ago <= 0:
                continue                 # before she joined, today, or ahead
            week = contact.week
            hour, minute = self._morning()

            if person.get("silent") and ago <= 3:
                # Rung once each morning since it fell due, and not answered.
                for n in range(ago):
                    self.then(self.at(ago - n, hour, minute),
                              partial(self.no_answer, person, contact))
                continue

            if week in person.get("missed", ()):
                for n in range(3):
                    self.then(self.at(ago - n, hour, minute),
                              partial(self.no_answer, person, contact))
                self.then(self.at(ago - 3, 8, 0),
                          partial(self.given_up, person, contact))
                visit_hour, visit_minute = self._daytime()
                self.then(self.at(ago - 5, visit_hour, visit_minute),
                          partial(self.visit, person, None, None,
                                  "She did not answer three calls, so she was "
                                  "visited. Her phone had been away at the "
                                  "farm with her husband. She is well.", ()))
                continue

            plate = None
            if contact.include_diet and plates:
                plate = _PLATES[plates.pop(0) if len(plates) > 1 else plates[0]]

            if story.get("week") == week:
                clock_hour, clock_minute = story["clock"]
                self.then(self.at(ago, clock_hour, clock_minute),
                          partial(self.emergency, person, story, contact))
                continue

            tries = person.get("slow", {}).get(week, 0)
            for n in range(tries):
                self.then(self.at(ago - n, hour, minute),
                          partial(self.no_answer, person, contact))
            signs = person.get("reported", {}).get(week, ())
            self.then(self.at(ago - tries, hour, minute),
                      partial(self.answered, person, contact, signs, plate))

    def no_answer(self, person, contact, when) -> None:
        contact.attempts = (contact.attempts or 0) + 1
        self.log(person["patient"], ev.CALL_ATTEMPTED, when,
                 {"outcome": "unreachable"})

    def given_up(self, person, contact, when) -> None:
        """The morning after the third try: it becomes a visit."""
        contact.status = "missed"
        self.log(person["patient"], ev.CALL_ATTEMPTED, when,
                 {"outcome": "unreachable", "contact": contact.id,
                  "note": "three attempts — needs a physical visit"})

    def answered(self, person, contact, signs, plate, when) -> None:
        """A check-in call she took to the end: what finalising one writes."""
        from .telephony import ivr

        patient = person["patient"]
        week = contact.week if contact is not None else (
            person["gestation"] - (self.today - when.date()).days) // 7
        asked = [key for key, _ in ivr.danger_questions_at(week)]
        self.log(patient, ev.DANGER_SIGNS, when,
                 {"signs": list(signs),
                  "denied": [key for key in asked if key not in signs],
                  "unanswered": [], "source": "ivr"})
        if plate is not None:
            self.recall(person, plate, "system", when, on_call=True)
        self.log(patient, ev.CALL_COMPLETED, when,
                 {"outcome": "completed", "birth_plan_ready": week >= 30})
        if contact is not None:
            contact.attempts = (contact.attempts or 0) + 1
            contact.status = "done"
            contact.completed_at = when

    # -- emergencies

    def emergency(self, person, story, contact, when) -> None:
        """One past emergency, through the functions a live one goes through.

        Raised, confirmed, each driver rung in the order the cascade ranks
        them, the facility warned, the outcome recorded. Those functions
        stamp everything with the time it is now, so after each step what was
        just written is moved to the time it happened.
        """
        # Imported here: the api package imports this module.
        from .api.telephony import _driver_no_answer

        with _Stamp(self.db, self) as stamp:
            self._chain(person, story, contact, when, stamp,
                        _driver_no_answer)

    def _chain(self, person, story, contact, when, stamp, rang_out) -> None:
        db, patient = self.db, person["patient"]

        # How it was found.
        if story["found"] == "visit":
            self.log(patient, ev.DANGER_SIGNS, when,
                     {"signs": list(story["signs"]), "denied": [],
                      "source": "visit"}, actor=self.worker.id, device="web")
        else:
            self.answered(person, contact, story["signs"], None, when)
        db.flush()
        state = ev.refresh_state(db, patient.id)
        emergency = services.raise_emergency(
            db, patient, list(state.reason_codes or []), source=story["found"])
        emergency.created_at = when
        stamp.settle(when)

        # A health worker confirms; only then is anyone else told or rung.
        when += dt.timedelta(minutes=story["confirm"])
        services.validate_emergency(db, emergency, self.worker)
        emergency.validated_at = when
        db.flush()
        services.offer_next_driver(db, emergency)
        stamp.settle(when)

        accepted = None
        for answer, minutes in story["drivers"]:
            dispatch = (db.query(Dispatch)
                          .filter(Dispatch.emergency_id == emergency.id,
                                  Dispatch.status == "offered").one())
            call = (db.query(CallSession)
                      .filter(CallSession.emergency_id == emergency.id,
                              CallSession.driver_id == dispatch.driver_id,
                              CallSession.ended_at.is_(None)).one())
            dispatch.offered_at = when
            when += dt.timedelta(minutes=minutes)
            call.ringing = False
            call.ended_at = when
            if answer == "no_answer":
                # As the hang-up of a call nobody picked up is recorded.
                call.outcome = "dropped"
                db.flush()
                rang_out(db, call)
            else:
                # As his keypress is: one to come, two if he cannot.
                services.driver_responded(db, dispatch, answer == "accepted")
                call.state = "done"
                call.outcome = answer
            dispatch.responded_at = when
            if answer == "accepted":
                accepted = dispatch
                emergency.facility_notified_at = when
            stamp.settle(when)

        if story["arrived"] and accepted is not None:
            # The ride, which depends on how far out she lives and on whether
            # the driver had to come from another village first.
            driver = db.get(Driver, accepted.driver_id)
            ride = 8 + round((patient.minutes_to_facility or 30) / 2)
            if driver is not None and driver.community != patient.community:
                ride += 15
            if story.get("on_the_road"):
                # A nurse rang him once she was in the vehicle, and wrote
                # down what he said.
                services.log_driver_location(db, accepted,
                                             story["on_the_road"])
                accepted.location_at = when + dt.timedelta(
                    minutes=round(ride * 0.6))
            when += dt.timedelta(minutes=ride)
            # As the facility's "she has arrived" records it.
            emergency.arrived_at = when
            emergency.status = "arrived"
            db.flush()

        when += dt.timedelta(minutes=story["closed"])
        services.close_emergency(db, emergency, self.worker, story["outcome"],
                                 story["note"])
        emergency.closed_at = when
        stamp.settle(when)

    def drivers_join(self, when) -> None:
        self.db.add_all([
            Driver(name="Abdul-Rahman Tahiru", phone="+233200000024",
                   community="Kumbungu", vehicle_type="motorking",
                   created_at=when),
            Driver(name="Yussif Neindow", phone="+233200000025",
                   community="Tolon", vehicle_type="motorking",
                   created_at=when),
        ])
        self.db.flush()


class _Stamp:
    """Moves what the real functions have just written to when it happened.

    They record the time as now, which is right for them and wrong for a
    history. So for as long as this is open it notices every event, text and
    call on its way into the database, and after each step the events that
    step wrote are dated to it.

    The texts and the calls are not kept. They were sent so that the chain
    ran as it runs, and what it decided is in the emergency, its dispatches
    and her log. But every one of them is also a text on a handset on the
    demo stage, and the stage tells its story by what is on those handsets:
    a driver's phone that is empty until a health worker confirms. Four months
    of old alerts on it would hide the one that matters.
    """

    def __init__(self, db, past):
        self.db = db
        self.past = past
        self.events = []
        self.sent = []

    def __enter__(self):
        self.db.flush()         # what is already waiting is not a step's
        flushes.listen(self.db, "before_flush", self._notice)
        return self

    def __exit__(self, failure, *rest):
        flushes.remove(self.db, "before_flush", self._notice)
        if failure is None:
            self.db.flush()
            for row in self.sent:
                self.db.delete(row)
            self.db.flush()

    def _notice(self, session, context, instances) -> None:
        for row in session.new:
            if isinstance(row, Event):
                self.events.append(row)
            elif isinstance(row, (Message, CallSession)):
                self.sent.append(row)

    def settle(self, when: dt.datetime) -> None:
        self.db.flush()
        for row in self.events:
            self.past.written += 1
            row.occurred_at = row.recorded_at = when
            row.seq = self.past.written
            row.server_received_at = when + dt.timedelta(
                microseconds=self.past.written)
        self.events = []
        self.db.flush()


# ------------------------------------------------------- an existing database

# Distance and road for the seeded caseload, keyed by name. Kept here rather
# than inline so the backfill below and the first-run seed cannot drift.
# Keyed on the seeded PHONE NUMBER, not the name. A name is not an identifier:
# "Amina Fuseini" is an ordinary name in Dagbon, and matching on it would have
# written demo geography into a real woman's record on any deployment that
# happened to enrol someone called that. These numbers exist only in the demo
# caseload.
#
# Minutes are walking minutes to the CHPS compound. Kpale is where it stands
# and Sagnarigu is close; Kumbungu and Tolon are the far edge of the zone,
# which is where the rule about distance does its work.
DEMO_GEOGRAPHY = {
    "+233240000001": (95, "poor"),
    "+233240000002": (40, "fair"),
    "+233240000003": (55, "poor"),
    "+233240000004": (20, "good"),
    "+233240000005": (70, "fair"),
    # Kpale
    "+233240000011": (25, "good"),
    "+233240000012": (30, "fair"),
    "+233240000013": (35, "fair"),
    # Sagnarigu
    "+233240000014": (15, "good"),
    "+233240000015": (25, "good"),
    "+233240000017": (30, "fair"),
    "+233240000018": (20, "good"),
    "+233240000027": (10, "good"),
    # Kumbungu
    "+233240000019": (65, "fair"),
    "+233240000020": (60, "fair"),
    "+233240000021": (80, "poor"),
    "+233240000022": (50, "fair"),
    "+233240000023": (70, "poor"),
    # Tolon
    "+233240000016": (75, "fair"),
    "+233240000024": (110, "poor"),
    "+233240000025": (85, "poor"),
    "+233240000026": (100, "poor"),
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
    cannot quietly rewrite something a worker entered. And it adds nobody: the
    women and the four months of history a new demo database is given are not
    written into one that already exists, because whatever is in it by now is
    somebody's work.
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
