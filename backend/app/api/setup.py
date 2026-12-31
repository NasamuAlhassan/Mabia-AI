"""The Setup screen's API.

This is what makes the site usable by someone who will never open a terminal:
credentials, the voice number, and the phone to test against all go in here,
and the two test buttons prove the whole chain end to end.
"""
from typing import Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from .. import settings_store as store
from ..config import public_demo
from ..db import get_db
from ..models import User
from ..security import current_user, not_on_public_demo
from ..telephony import service as tel

router = APIRouter(prefix="/api/setup", tags=["setup"])


class SettingsIn(BaseModel):
    values: Dict[str, str]

    @field_validator("values")
    @classmethod
    def _of_a_sane_size(cls, values):
        # Every value here is a number, a name or a URL. Nothing is stored
        # under a key the schema does not know, but what is stored was
        # unbounded.
        if len(values) > 40:
            raise ValueError("Too many settings in one request.")
        for key, value in values.items():
            if len(key) > 60 or len(value or "") > 400:
                raise ValueError("A setting is at most 400 characters.")
        return values


def _view(db: Session) -> dict:
    return {"fields": store.public_view(db), "readiness": store.readiness(db),
            # So the screen can say why its Save and Test buttons do nothing
            # here, instead of leaving a visitor to find out from a refusal.
            "public_demo": public_demo()}


@router.get("")
def read_settings(db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    return _view(db)


# The three routes below change how the platform reaches people, or reach
# them. On the public demo, whose sign-in anyone can read, they are off: the
# provider there is the simulator and stays the simulator.


@router.put("", dependencies=[Depends(not_on_public_demo)])
def write_settings(body: SettingsIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    store.set_many(db, body.values)
    db.commit()
    return _view(db)


@router.post("/test-call", dependencies=[Depends(not_on_public_demo)])
def do_test_call(db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    """The fifteen-minute check: does a real handset actually ring?"""
    session, result = tel.test_call(db)
    db.commit()
    return {"ok": result.ok, "error": result.error,
            "session_id": session.id if session else None,
            "provider": store.get(db, "telephony_provider"),
            "hint": _hint(db, result)}


@router.post("/test-sms", dependencies=[Depends(not_on_public_demo)])
def do_test_sms(db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    message, result = tel.test_sms(db)
    db.commit()
    return {"ok": result.ok, "error": result.error,
            "message_id": message.id if message else None,
            "provider": store.get(db, "telephony_provider")}


def _hint(db: Session, result) -> str:
    if result.ok and store.get(db, "telephony_provider") == store.SIMULATOR:
        return ("Simulator: open the Demo phones and the handset will be "
                "ringing there.")
    if result.ok and not store.get(db, "public_base_url"):
        return ("The call was placed, but no public callback URL is set, so it "
                "will connect and then fall silent. Set one in Setup.")
    if result.ok:
        return "Placed. Your handset should ring within a few seconds."
    return ""
