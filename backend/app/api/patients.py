"""Enrolment and the patient record."""
import datetime as dt
from typing import Annotated, Literal, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationInfo, field_validator
from sqlalchemy.orm import Session

from .. import events as ev
from .. import services
from ..data.foods import REGION_ZONES
from ..db import get_db
from ..models import Child, Emergency, Event, Patient, PatientState, User
from ..security import current_user
from .. import phones
from ..security import patient_in_reach, reach_clause
from .emergencies import (dispatch_rows, remaining_queue, spoken_messages,
                          voice_of)
from .worklist import weeks_pregnant

router = APIRouter(prefix="/api/patients", tags=["patients"])


class EnrolIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=7, max_length=20)
    secondary_phone: Optional[str] = Field(default=None, max_length=20)
    # Not checked against the list of languages, on purpose: enrolments also
    # arrive from a queue filled offline, and refusing one over this field
    # would lose a woman. An unknown value is simply a language with no clips,
    # and her calls are spoken in English.
    language: str = Field(default="dagbani", max_length=40)
    community: str = Field(max_length=80)
    # Required, with no default. Her region decides which calendar and which
    # foods her advice comes from, and a silent default meant a household in
    # the south was advised from the north without anything saying so.
    region: str
    lmp: Optional[dt.date] = None
    edd: Optional[dt.date] = None
    # Constrained, not free text. "Medium" and "moderate" both stored happily
    # and the (correctly) fail-closed filter then treated the household as the
    # poorest one -- so a typo quietly narrowed her food advice to whatever is
    # free, with nothing anywhere reporting a problem.
    affordability: Literal["low", "medium", "high"] = "low"
    taboos: List[Annotated[str, Field(max_length=60)]] = Field(
        default=[], max_length=40)
    # Geography, collected rather than inferred. The risk engine shortens the
    # follow-up window for a symptom that could worsen when she is far from
    # care; without these fields that rule is dead code, which is exactly what
    # it was before.
    minutes_to_facility: Optional[int] = Field(default=None, ge=0, le=1440)
    # Optional, and unknown when absent. Defaulting it made every unassessed
    # road passable, which understates risk on exactly the households this
    # exists to find.
    road_condition: Optional[Literal["good", "fair", "poor"]] = None
    secondary_name: Optional[str] = Field(default=None, max_length=120)
    consent: bool = False
    facility_id: Optional[str] = Field(default=None, max_length=64)
    danger_signs: List[Annotated[str, Field(max_length=60)]] = Field(
        default=[], max_length=20)
    # client-generated: makes retries safe
    event_id: Optional[str] = Field(default=None, max_length=64)
    device_id: str = Field(default="web", max_length=64)

    @field_validator("region")
    @classmethod
    def _known_region(cls, value):
        if value not in REGION_ZONES:
            raise ValueError(
                "region must be one of Ghana's sixteen regions: "
                + ", ".join(REGION_ZONES) + ".")
        return value

    @field_validator("phone", "secondary_phone")
    @classmethod
    def _plausible_number(cls, value, info: ValidationInfo):
        if value is None:
            return value
        cleaned = value.replace(" ", "").replace("-", "")
        # The form sends the optional second number as "" when it is left
        # blank, and "".isdigit() is False -- so every online enrolment
        # without a second phone was refused with a 422. Blank means none.
        if cleaned == "" and info.field_name == "secondary_phone":
            return None
        if not cleaned.lstrip("+").isdigit():
            raise ValueError("A phone number should be digits, like +233240000000.")
        return cleaned


@router.post("")
def enrol(body: EnrolIn, db: Session = Depends(get_db),
          user: User = Depends(current_user)):
    if not body.consent:
        raise HTTPException(400, "Consent must be recorded before enrolment.")

    # The retry case, which is the normal case on a bad link: the same
    # enrolment arriving twice must produce one woman, not two. Only the event
    # was de-duplicated before, so the Patient row was inserted every time.
    if body.event_id:
        prior = db.get(Event, body.event_id)
        if prior is not None and prior.patient_id:
            return detail(prior.patient_id, db, user)
    same_phone = (db.query(Patient)
                    .filter(Patient.phone == phones.normalise(body.phone),
                            Patient.status == "active").first())
    if same_phone is not None:
        return detail(same_phone.id, db, user)

    edd = body.edd
    if edd is None and body.lmp is not None:
        edd = body.lmp + dt.timedelta(days=280)

    patient = Patient(
        name=body.name.strip(), phone=body.phone.strip(),
        secondary_phone=body.secondary_phone, language=body.language,
        community=body.community, region=body.region, lmp=body.lmp, edd=edd,
        affordability=body.affordability, taboos=body.taboos,
        minutes_to_facility=body.minutes_to_facility,
        road_condition=body.road_condition,
        consent=True, consent_at=dt.datetime.utcnow(),
        assigned_cho_id=user.id, facility_id=body.facility_id or user.facility_id)
    db.add(patient)
    db.flush()

    ev.append(db, patient_id=patient.id, actor_id=user.id,
              event_type=ev.ENROLMENT, event_id=body.event_id,
              device_id=body.device_id,
              payload={"community": body.community, "language": body.language})
    ev.append(db, patient_id=patient.id, actor_id=user.id,
              event_type=ev.CONSENT_GIVEN, device_id=body.device_id,
              payload={"scope": ["scheduled_calls", "health_record",
                                 "secondary_contact"],
                       "secondary_name": body.secondary_name})
    if body.danger_signs:
        ev.append(db, patient_id=patient.id, actor_id=user.id,
                  event_type=ev.DANGER_SIGNS, device_id=body.device_id,
                  payload={"signs": body.danger_signs, "source": "enrolment"})

    services.build_contact_schedule(db, patient)
    ev.refresh_state(db, patient.id)
    db.commit()
    return detail(patient.id, db, user)


@router.get("")
def list_patients(db: Session = Depends(get_db), user: User = Depends(current_user),
                  community: Optional[str] = None):
    query = db.query(Patient).filter(Patient.status != "closed",
                                     reach_clause(user))
    if community:
        query = query.filter(Patient.community == community)
    return [_summary(db, p) for p in query.order_by(Patient.name).all()]


@router.get("/{patient_id}")
def detail(patient_id: str, db: Session = Depends(get_db),
           user: User = Depends(current_user)):
    # The record itself, not just the care circle hanging off it. Locking the
    # circle and leaving this open meant her name, her phone number and her
    # whole visit history were one URL away from any account.
    patient = patient_in_reach(db, patient_id, user)
    state = db.get(PatientState, patient_id)
    history = ev.load(db, patient_id)
    emergencies = (db.query(Emergency)
                     .filter(Emergency.patient_id == patient_id)
                     .order_by(Emergency.created_at.desc()).all())
    return {
        **_summary(db, patient),
        "secondary_phone": patient.secondary_phone,
        "taboos": patient.taboos or [],
        "consent_at": patient.consent_at,
        "children": [{"id": c.id, "name": c.name, "dob": c.dob,
                      "age_months": c.age_months()} for c in patient.children],
        "state": _state(state),
        "events": [{"event_id": e.event_id, "type": e.event_type,
                    "payload": e.payload, "occurred_at": e.occurred_at,
                    "recorded_at": e.recorded_at, "actor": e.actor_id,
                    "device": e.device_id,
                    "clock_offset_seconds": e.clock_offset_seconds}
                   for e in history],
        # alert_failed too. The banner that reads it lives on this page --
        # the natural place a worker looks -- and the field was only on the
        # list endpoint, so "the text message did not send, reach her another
        # way" could never render where it matters most.
        # Dispatches and the rest of the queue, because this is the page a
        # worker is on while a cascade is running. She saw "Status:
        # dispatching" and nothing else -- not who had been rung, not who had
        # declined, and above all not whether anyone was left to try. That last
        # one decides whether she waits or starts arranging a vehicle herself,
        # and it was in the database the whole time.
        "emergencies": [{"id": em.id, "status": em.status,
                         "reasons": em.reason_codes, "created_at": em.created_at,
                         "outcome": em.outcome,
                         "alert_failed": bool(em.alert_failed),
                         "alert_error": em.alert_error,
                         "validated_at": em.validated_at,
                         "dispatches": dispatch_rows(em),
                         "queue_remaining": remaining_queue(db, em, patient),
                         # What she said aloud, if this case came from a
                         # spoken message: see emergencies.voice_of.
                         **voice_of(db, em)}
                        for em in emergencies],
        # Every message she left in her own words on the demo stage, with or
        # without a danger sign in it. Each is also in `events` above.
        "voice_reports": spoken_messages(db, patient_id),
    }


class ObservationIn(BaseModel):
    signs: List[Annotated[str, Field(max_length=60)]] = Field(
        default=[], max_length=20)
    denied: List[Annotated[str, Field(max_length=60)]] = Field(
        default=[], max_length=20)
    muac_mother: Optional[float] = None
    muac_child: Optional[float] = None
    ifa_adherent: Optional[bool] = None
    note: Optional[str] = Field(default=None, max_length=1000)
    occurred_at: Optional[dt.datetime] = None
    event_id: Optional[str] = Field(default=None, max_length=64)
    device_id: str = Field(default="web", max_length=64)


@router.post("/{patient_id}/observations")
def record_observation(patient_id: str, body: ObservationIn,
                       db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    """A household visit. Appends; never overwrites what the call recorded."""
    # Before anything is written. The read at the end applied this check, but
    # only after the commit, so a worker at another facility got a 404 for a
    # danger sign that had already been stored, raised as an emergency and
    # texted to the patient's own health worker.
    patient = patient_in_reach(db, patient_id, user)
    when = body.occurred_at or dt.datetime.utcnow()

    if body.signs or body.denied:
        ev.append(db, patient_id=patient_id, actor_id=user.id,
                  event_type=ev.DANGER_SIGNS, event_id=body.event_id,
                  occurred_at=when, device_id=body.device_id,
                  payload={"signs": body.signs, "denied": body.denied,
                           "source": "visit"})
    if body.muac_mother is not None:
        ev.append(db, patient_id=patient_id, actor_id=user.id,
                  event_type=ev.MUAC, occurred_at=when, device_id=body.device_id,
                  payload={"subject": "mother", "value_cm": body.muac_mother})
    if body.muac_child is not None:
        ev.append(db, patient_id=patient_id, actor_id=user.id,
                  event_type=ev.MUAC, occurred_at=when, device_id=body.device_id,
                  payload={"subject": "child", "value_cm": body.muac_child})
    if body.ifa_adherent is not None:
        ev.append(db, patient_id=patient_id, actor_id=user.id,
                  event_type=ev.IFA, occurred_at=when, device_id=body.device_id,
                  payload={"adherent": body.ifa_adherent})
    if body.note:
        ev.append(db, patient_id=patient_id, actor_id=user.id,
                  event_type=ev.VISIT, occurred_at=when, device_id=body.device_id,
                  payload={"note": body.note})

    state = ev.refresh_state(db, patient_id)
    if state.risk_level == "red" and not state.red_open:
        services.raise_emergency(db, patient, state.reason_codes or [], source="visit")
    db.commit()
    return detail(patient_id, db, user)


def _summary(db: Session, patient: Patient):
    state = db.get(PatientState, patient.id)
    return {"id": patient.id, "name": patient.name, "phone": patient.phone,
            "community": patient.community, "region": patient.region,
            "minutes_to_facility": patient.minutes_to_facility,
            "road_condition": patient.road_condition,
            "language": patient.language, "edd": patient.edd,
            "affordability": patient.affordability, "status": patient.status,
            "risk_level": state.risk_level if state else "green",
            "reason_codes": (state.reason_codes if state else []) or [],
            "red_open": bool(state.red_open) if state else False,
            "last_contact_at": state.last_contact_at if state else None,
            # The first thing anyone reads about a pregnant woman, and it was
            # only on the list endpoint -- so her own record said "not
            # recorded" for a fact the list beside it had shown.
            "weeks_pregnant": weeks_pregnant(patient),
            "taboos": patient.taboos or [],
            "mdd_score": state.mdd_score if state else None,
            "mdd_instrument": state.mdd_instrument if state else None,
            "mdd_unknown": state.mdd_unknown if state else None,
            "muac_mother": state.muac_mother if state else None,
            "muac_child": state.muac_child if state else None,
            "ifa_adherent": state.ifa_adherent if state else None}


def _state(state: Optional[PatientState]):
    if not state:
        return {}
    return {"risk_level": state.risk_level, "reason_codes": state.reason_codes,
            "red_open": state.red_open, "mdd_score": state.mdd_score,
            "mdd_instrument": state.mdd_instrument,
            "mdd_missing": state.mdd_missing_groups,
            "muac_mother": state.muac_mother, "muac_child": state.muac_child,
            "ifa_adherent": state.ifa_adherent,
            "consecutive_unreachable": state.consecutive_unreachable,
            "events_folded": state.events_folded,
            "last_contact_at": state.last_contact_at}
