"""Impact measurement.

'Nutrition gaps closed' is the uncommon one and the one worth watching: it
measures whether guidance was actionable, not merely whether it was delivered.
"""
import datetime as dt

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..data.foods import CHILD_MINIMUM, MDDW_MINIMUM
from ..models import (Contact, Dispatch, Emergency, Event, Patient,
                      PatientState, User)
from ..security import current_user
from ..events import UNMEASURED_AFTER

router = APIRouter(prefix="/api/metrics", tags=["metrics"])


@router.get("")
def metrics(db: Session = Depends(get_db), user: User = Depends(current_user)):
    patients = db.query(Patient).filter(Patient.status == "active").count()

    # Contacts that have come round, out of the ones we were allowed to make.
    # A woman enrolled without consent, or already delivered, has scheduled
    # contacts that may never be dialled -- counting them as calls we failed
    # to complete understates the figure and blames the phone network for a
    # consent gap. A contact from before she joined was never ours to make.
    #
    # And one that is not due yet is not a failure either. The denominator
    # used to be every contact on every schedule, so a woman at twelve weeks
    # put seven contacts nobody could have made into it, and a programme that
    # had made every call it owed read as having completed a quarter of them.
    # So: the ones made, the ones given up on after three calls, and the ones
    # whose day has passed. One due today is still being rung.
    today = dt.date.today()
    done = db.query(Contact).filter(Contact.status == "done").count()
    missed = db.query(Contact).filter(Contact.status == "missed").count()
    overdue = db.query(Contact).filter(Contact.status == "pending",
                                       Contact.due_date < today).count()
    contacts = done + missed + overdue
    not_permitted = db.query(Contact).filter(
        Contact.status == "no_consent").count()
    # Of the women counted in `patients`. Without the join, a woman who had
    # delivered still counted as reached and no longer counted as enrolled,
    # and the rate could pass a hundred.
    reached = (db.query(PatientState)
                 .join(Patient, Patient.id == PatientState.patient_id)
                 .filter(Patient.status == "active",
                         PatientState.last_contact_at.isnot(None)).count())

    emergencies = db.query(Emergency).count()
    closed = db.query(Emergency).filter(Emergency.status == "closed").count()
    care_received = db.query(Emergency).filter(
        Emergency.outcome == "care_received").count()

    ifa_yes = db.query(PatientState).filter(PatientState.ifa_adherent.is_(True)).count()
    ifa_known = db.query(PatientState).filter(
        PatientState.ifa_adherent.isnot(None)).count()

    # Split by instrument, because the screen below this says they are never
    # combined and this code was combining them. MDD-W is ten groups for a
    # woman; the child indicator is eight and includes breast milk. The
    # threshold happens to be five in both, which is exactly what made pooling
    # them look harmless -- the denominators and the populations differ, so the
    # pooled number is a percentage of nothing in particular.
    # Only diets we actually measured. A recall where three or more questions
    # went unanswered is a bad phone line, not a deficient diet, and counting
    # it as a failure understated the reach figure and the diversity figure at
    # the same time.
    mdd_rows = [s for s in db.query(PatientState)
                .filter(PatientState.mdd_score.isnot(None)).all()
                if (s.mdd_unknown or 0) < UNMEASURED_AFTER]
    women = [s for s in mdd_rows if s.mdd_instrument == "mdd_w"]
    children = [s for s in mdd_rows if s.mdd_instrument == "mdd_child"]
    women_ok = sum(1 for s in women if (s.mdd_score or 0) >= MDDW_MINIMUM)
    children_ok = sum(1 for s in children if (s.mdd_score or 0) >= CHILD_MINIMUM)

    gaps_closed, gaps_measured = _gap_closure(db)

    # The Three Delays, as a funnel. This is the intellectual core of the whole
    # product and it was previously invisible behind seven percentage tiles.
    detected = db.query(Emergency).count()
    validated = db.query(Emergency).filter(
        Emergency.validated_at.isnot(None)).count()
    # Emergencies a driver agreed to come for, not acceptances. The bars are
    # emergencies, and one that is dispatched a second time after the first
    # driver broke down has still only got this far once.
    accepted = (db.query(Dispatch.emergency_id)
                  .filter(Dispatch.status == "accepted").distinct().count())
    arrived = db.query(Emergency).filter(Emergency.arrived_at.isnot(None)).count()
    # What happened to her, written down by a health worker. A false alarm
    # dismissed before anyone confirmed it is stored with the outcome
    # "cancelled", and counting that here put a case that never passed the
    # second step on the last one.
    recorded = db.query(Emergency).filter(
        Emergency.outcome.isnot(None),
        Emergency.status != "cancelled").count()

    funnel = [
        {"stage": "Danger sign detected", "count": detected, "delay": 1},
        {"stage": "Confirmed by a health worker", "count": validated, "delay": 1},
        {"stage": "Driver accepted", "count": accepted, "delay": 2},
        {"stage": "Arrived at the facility", "count": arrived, "delay": 3},
        {"stage": "Outcome recorded", "count": recorded, "delay": 3},
    ]
    for index, step in enumerate(funnel):
        previous = funnel[index - 1]["count"] if index else step["count"]
        step["lost"] = max(0, previous - step["count"])

    return {
        "funnel": funnel,
        "reached_care": care_received,
        "enrolled": patients,
        "reach_rate": _pct(reached, patients),
        "contact_completion": _pct(done, contacts),
        "ifa_adherence": _pct(ifa_yes, ifa_known),
        "contacts_not_permitted": not_permitted,
        "mdd_women": _pct(women_ok, len(women)),
        "mdd_women_n": len(women),
        "mdd_children": _pct(children_ok, len(children)),
        "mdd_children_n": len(children),
        "nutrition_gaps_closed": _pct(gaps_closed, gaps_measured),
        "referral_closure_rate": _pct(closed, emergencies),
        "care_received_rate": _pct(care_received, emergencies),
        "counts": {"emergencies": emergencies, "closed": closed,
                   "contacts": contacts, "contacts_done": done,
                   "contacts_missed": missed, "contacts_overdue": overdue,
                   "gaps_measured": gaps_measured, "gaps_closed": gaps_closed},
    }


def _gap_closure(db: Session):
    """Did a group missing at one contact come back at the next?

    Asked only of what both recalls can answer. A group that was missing and
    then never asked about -- the second call dropped at question three --
    has not stayed missing; nobody knows. And a woman's recall is never set
    beside her child's: the two instruments name their groups differently, so
    a gap in one can never be seen to close in the other.
    """
    rows = (db.query(Event)
              .filter(Event.event_type == "diet_recall")
              .order_by(Event.patient_id, Event.occurred_at).all())
    by_subject = {}
    for event in rows:
        instrument = (event.payload or {}).get("instrument")
        by_subject.setdefault((event.patient_id, instrument), []).append(event)

    measured = closed = 0
    for recalls in by_subject.values():
        for earlier, later in zip(recalls, recalls[1:]):
            missing = set((earlier.payload or {}).get("missing") or [])
            present_now = set((later.payload or {}).get("present") or [])
            still_missing = set((later.payload or {}).get("missing") or [])
            answered = missing & (present_now | still_missing)
            measured += len(answered)
            closed += len(answered & present_now)
    return closed, measured


def _pct(part, whole):
    if not whole:
        return None
    return round(100.0 * part / whole, 1)
