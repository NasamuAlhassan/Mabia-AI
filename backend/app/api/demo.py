"""Who a visitor can sign in as, on the public demo and nowhere else.

The hosted demo is meant to be walked into: the four seeded workers and their
PIN are printed in the README. But a judge who opens the link is shown a
sign-in form and no README, and a demo nobody can enter has demonstrated
nothing. So the sign-in page asks here, and where this is the public demo it
is given the same four names and the same PIN the README prints, and offers
them as one tap each.

Everywhere else this answers 404. A real programme has no seeded workers and
no shared PIN, and its sign-in page must not hint that it might.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..config import public_demo
from ..db import get_db
from ..models import User
from ..seed import DEFAULT_PIN, SEEDED_WORKER_PHONES

router = APIRouter(prefix="/api/demo", tags=["demo"])


@router.get("/roster")
def roster(db: Session = Depends(get_db)):
    if not public_demo():
        raise HTTPException(404, "Not found")
    workers = (db.query(User)
               .filter(User.phone.in_(SEEDED_WORKER_PHONES))
               .all())
    # In the order the seed lists them, so the health worker the story is
    # told through comes first.
    order = {phone: i for i, phone in enumerate(SEEDED_WORKER_PHONES)}
    workers.sort(key=lambda u: order.get(u.phone, 99))
    return {
        "pin": DEFAULT_PIN,
        "workers": [{"name": u.name, "role": u.role, "phone": u.phone,
                     "community": u.community} for u in workers],
    }
