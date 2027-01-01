"""The scheduler: the loop this whole product is named for.

Deliberately an endpoint driven by a cron rather than an in-process timer. A
free web dyno sleeps, and a background thread that stops when the dyno idles is
a scheduler that quietly does nothing — which is worse than not having one,
because it looks like it works.
"""
import datetime as dt
import hmac
import os
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..models import Contact, Patient, User
from ..security import current_user
from ..security import can_reach, patient_in_reach

router = APIRouter(prefix="/api/contacts", tags=["contacts"])


def _authorise(cron_token: Optional[str], authorization: str, db: Session) -> str:
    """Either a signed-in worker, or the cron's shared secret."""
    expected = os.getenv("CRON_TOKEN", "")
    if expected and hmac.compare_digest((cron_token or "").encode(), expected.encode()):
        return "cron"
    if authorization.lower().startswith("bearer "):
        from ..security import decode_token
        claims = decode_token(authorization.split(" ", 1)[1].strip())
        # A signature proves the server issued the token, not that the account
        # still exists: look it up, as current_user does for every other route.
        if claims and db.get(User, claims["sub"]):
            return claims["sub"]
    raise HTTPException(401, "Signed-in worker or cron token required.")


@router.post("/run-due")
def run_due(db: Session = Depends(get_db),
            x_cron_token: str = Header(default=""),
            authorization: str = Header(default="")):
    """Place every call that is due today. Safe to run repeatedly."""
    actor = _authorise(x_cron_token, authorization, db)
    result = services.run_due_contacts(db)
    # The same tick also looks for emergencies that have stopped moving. A
    # scheduler that places calls but never notices a case stuck for hours is
    # only doing half the job.
    stale = services.nudge_stale_emergencies(db)
    db.commit()
    return {"ran_by": actor, "at": dt.datetime.utcnow(),
            "stale_emergencies": stale, **result}


@router.get("/due")
def list_due(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Contacts to make today, and the ones from earlier days still not made.

    Only contacts that are owed. One that fell due before she was enrolled is
    not "pending", so it is neither here nor late: see
    services.BEFORE_ENROLMENT.
    """
    today = dt.date.today()
    rows = []
    for contact in services.due_contacts(db):
        patient = db.get(Patient, contact.patient_id)
        if not patient or not can_reach(patient, user):
            continue
        late = (today - contact.due_date).days
        rows.append({"contact_id": contact.id, "patient_id": patient.id,
                     "name": patient.name, "community": patient.community,
                     "week": contact.week, "due_date": contact.due_date,
                     "attempts": contact.attempts,
                     "include_diet": contact.include_diet,
                     "overdue": late > 0, "days_overdue": max(0, late)})
    return {"due": rows, "count": len(rows),
            "overdue": sum(1 for row in rows if row["overdue"])}


@router.get("/schedule/{patient_id}")
def schedule(patient_id: str, db: Session = Depends(get_db),
             user: User = Depends(current_user)):
    patient = patient_in_reach(db, patient_id, user)
    rows = (db.query(Contact)
              .filter(Contact.patient_id == patient_id)
              .order_by(Contact.due_date).all())
    today = dt.date.today()

    def overdue(contact) -> bool:
        return contact.status == "pending" and contact.due_date < today

    # What the line above her schedule is counted from. Contacts from before
    # she joined are listed, because the schedule is drawn from all eight, and
    # are left out of every count: a woman enrolled at 36 weeks has three
    # contacts to make, not eight with five already behind her.
    owed = [c for c in rows if c.status != services.BEFORE_ENROLMENT]
    return {
        "enrolled_on": services.enrolled_on(db, patient),
        "summary": {
            "scheduled": len(owed),
            "done": sum(1 for c in owed if c.status == "done"),
            "missed": sum(1 for c in owed if c.status == "missed"),
            "overdue": sum(1 for c in owed if overdue(c)),
            "before_enrolment": len(rows) - len(owed),
        },
        "contacts": [{
            "id": c.id, "week": c.week, "due_date": c.due_date,
            "status": c.status, "attempts": c.attempts,
            "include_diet": c.include_diet, "completed_at": c.completed_at,
            "overdue": overdue(c),
        } for c in rows]}
