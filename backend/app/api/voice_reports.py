"""Listening to a message a woman left in her own words.

The recording is the message. What the recogniser wrote and what the rules
found are a machine's reading of it, shown so the worker knows what to listen
for; the decision is made by the person who listens.

Signed-in workers only, and only those who can reach her record: it is her
voice. The recordings are never under the public /audio address.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from .. import voice_reports
from ..db import get_db
from ..models import User
from ..security import current_user, patient_in_reach

router = APIRouter(prefix="/api/voice-reports", tags=["voice reports"])


@router.get("/{event_id}")
def one(event_id: str, db: Session = Depends(get_db),
        user: User = Depends(current_user)):
    """One spoken message: what was heard, what it means, which signs."""
    event = voice_reports.event_for(db, event_id)
    if event is None:
        raise HTTPException(404, "No such message")
    # 404 for a message about someone out of reach too, like her record.
    patient_in_reach(db, event.patient_id, user)
    return voice_reports.view(event)


@router.get("/{event_id}/audio")
def audio(event_id: str, db: Session = Depends(get_db),
          user: User = Depends(current_user)):
    """The recording itself."""
    event = voice_reports.event_for(db, event_id)
    if event is None:
        raise HTTPException(404, "No such message")
    patient_in_reach(db, event.patient_id, user)
    path = voice_reports.kept_audio(event.event_id)
    if path is None:
        raise HTTPException(
            404, "The recording of this message is no longer kept here.")
    # The database's part is over; give the connection back before the file
    # is read and sent.
    db.commit()
    return Response(content=path.read_bytes(), media_type="audio/wav",
                    headers={"Cache-Control": "private, no-store",
                             "X-Content-Type-Options": "nosniff"})
