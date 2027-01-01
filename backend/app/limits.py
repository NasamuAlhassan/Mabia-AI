"""A few tries in a few minutes, then a wait.

Some things a signed-in worker can ask for cost more than a database read:
each is one or more calls to a language service that everyone on a deployment
shares. This is the one limiter for all of them, counted in memory.

Normally the count is per worker. On the public demo the visitors share a
handful of published accounts, so a count per worker alone lets one visitor
use up everybody's tries. There the count is also kept per caller's address,
and the account as a whole is allowed a few callers' worth.
"""
import threading
import time
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException, Request

from .config import public_demo

WINDOW_SECONDS = 5 * 60
# How many callers' worth of tries one shared account gets on the public demo.
ACCOUNT_SHARE = 3

TOO_MANY = ("That is a lot of tries in a few minutes. Try again in {} "
            "seconds.")


def caller(request: Optional[Request]) -> str:
    """The caller's address, as the nearest proxy reported it.

    The last entry of X-Forwarded-For is the one our own host's proxy added.
    Anything before it was sent by the caller and can say whatever they like.
    """
    if request is None:
        return ""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded.strip():
        return forwarded.split(",")[-1].strip()[:64]
    return (request.client.host if request.client else "")[:64]


def not_too_often(uses: Dict[tuple, list], guard: threading.Lock, user,
                  what: str, most: int, request: Optional[Request] = None,
                  message: str = TOO_MANY) -> None:
    """Count one try, or refuse it with a 429 that says how long to wait.

    `uses` and `guard` belong to the caller, so that two features do not
    spend each other's tries. A try that is refused is not counted.
    """
    now = time.monotonic()
    counts: List[Tuple[tuple, int]] = [((what, user.id), most)]
    where = caller(request)
    if public_demo() and where:
        counts = [((what, user.id, where), most),
                  ((what, user.id), most * ACCOUNT_SHARE)]

    with guard:
        recent = {}
        for key, limit in counts:
            kept = [at for at in uses.get(key, [])
                    if now - at < WINDOW_SECONDS]
            uses[key] = kept
            if len(kept) >= limit:
                wait = int(WINDOW_SECONDS - (now - kept[0])) + 1
                raise HTTPException(429, message.format(wait),
                                    headers={"Retry-After": str(wait)})
            recent[key] = kept
        for kept in recent.values():
            kept.append(now)
        if len(uses) > 2000:
            for stale in [k for k, v in uses.items()
                          if not v or now - v[-1] >= WINDOW_SECONDS]:
                uses.pop(stale, None)
