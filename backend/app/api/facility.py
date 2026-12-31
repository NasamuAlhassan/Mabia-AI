"""The facility view: what is coming in, and confirming that it arrived."""
import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Emergency, Facility, Patient, User
from ..security import current_user, patient_in_reach, reach_clause

router = APIRouter(prefix="/api/facility", tags=["facility"])


# How long an arrival stays on the board. She is at the facility and the case
# is open until a health worker records what care she received; after a day it
# is that worker's list it belongs on, not the receiving desk's.
ARRIVED_SHOWN_FOR_HOURS = 24


@router.get("/inbound")
def inbound(db: Session = Depends(get_db), user: User = Depends(current_user)):
    # Arrivals too. The board has an "Arrived" section and this never sent it
    # a row: the moment a clerk pressed "She has arrived" the case vanished
    # from the screen, which reads as though recording it had lost her.
    since = dt.datetime.utcnow() - dt.timedelta(hours=ARRIVED_SHOWN_FOR_HOURS)
    query = (db.query(Emergency)
               .filter(or_(
                   Emergency.status.in_(["validated", "dispatching",
                                         "transporting", "no_transport"]),
                   and_(Emergency.status == "arrived",
                        Emergency.arrived_at >= since))))
    if user.facility_id:
        query = query.filter(Emergency.facility_id == user.facility_id)
    else:
        # With no facility the filter was skipped and every open case in the
        # country was listed, with her phone number. Her own caseload instead.
        query = (query.join(Patient, Emergency.patient_id == Patient.id)
                      .filter(reach_clause(user)))
    rows = []
    for emergency in query.order_by(Emergency.created_at.desc()).all():
        patient = db.get(Patient, emergency.patient_id)
        accepted = [d for d in emergency.dispatches if d.status == "accepted"]
        rows.append({
            "id": emergency.id, "status": emergency.status,
            "reasons": emergency.reason_codes or [],
            "created_at": emergency.created_at,
            "notified_at": emergency.facility_notified_at,
            # When she got here, so the board can show how long the journey
            # took and stop the clock it was counting.
            "arrived_at": emergency.arrived_at,
            "patient": {"name": patient.name, "community": patient.community,
                        "phone": patient.phone} if patient else None,
            "driver": ({"name": accepted[0].driver.name,
                        "phone": accepted[0].driver.phone,
                        "vehicle": accepted[0].driver.vehicle_type,
                        "location": accepted[0].location_note}
                       if accepted and accepted[0].driver else None)})
    return {"inbound": rows}


@router.post("/{emergency_id}/arrived")
def arrived(emergency_id: str, db: Session = Depends(get_db),
            user: User = Depends(current_user)):
    emergency = db.get(Emergency, emergency_id)
    if not emergency:
        raise HTTPException(404, "No such emergency")
    # The facility receiving her, or the worker responsible for her. Anyone
    # else marking a woman as arrived puts a false end on the one timestamp
    # the Three Delays funnel is measured from.
    if emergency.facility_id and user.facility_id != emergency.facility_id:
        patient_in_reach(db, emergency.patient_id, user)
    # Arrival before anyone was dispatched falsifies the one timestamp the
    # whole Three Delays funnel is measured from, and marking a CLOSED case as
    # arrived resurrected it -- which then swallowed her next emergency,
    # because raise_emergency saw an open case and returned.
    if emergency.status in ("closed", "cancelled"):
        raise HTTPException(409, "This case is already closed.")
    if emergency.status == "pending_validation":
        raise HTTPException(
            409, "Nobody has confirmed this emergency yet, so nobody was sent.")

    emergency.arrived_at = dt.datetime.utcnow()
    emergency.status = "arrived"
    db.commit()
    return {"ok": True, "arrived_at": emergency.arrived_at,
            "note": "The case stays open until a health worker records the "
                    "outcome."}


@router.get("/list")
def facilities(db: Session = Depends(get_db)):
    return [{"id": f.id, "name": f.name, "community": f.community,
             "region": f.region, "phone": f.phone}
            for f in db.query(Facility).order_by(Facility.name).all()]
