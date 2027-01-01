"""Mabia AI — application entry point."""
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from .config import public_demo, settings
from .db import Base, engine, get_db

app = FastAPI(title="Mabia AI", version="2.0.0",
              description="CHPS emergency response, voice outreach and "
                          "nutrition coordination for Ghana.")

# The largest request this service will read. The biggest thing anyone has a
# reason to send is a recorded prompt, which is capped at 5 MB; this is that
# and its envelope.
MAX_BODY_BYTES = 6 * 1024 * 1024


class BodyLimit:
    """Refuse a request body that is too large, before it is held in memory.

    A JSON or form body is read in full before the route runs -- before the
    sign-in check, even -- so without a ceiling anybody could post a gigabyte
    at any route and have this process read all of it. The limits inside the
    upload routes only ever saw what had already been swallowed.

    Two checks, because a size can be declared or not. A Content-Length over
    the limit is refused without reading a byte. A body sent in chunks has no
    length to declare, so its bytes are counted as they arrive and the reading
    stops at the limit.
    """

    def __init__(self, app, limit: int = MAX_BODY_BYTES):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_large = int(declared) > self.limit
            except ValueError:
                too_large = True          # not a length at all
            if too_large:
                await self._refuse(send)
                return

        received = 0

        async def counted():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body") or b"")
                if received > self.limit:
                    # An HTTP error, not a bare exception: the framework turns
                    # any other failure while reading a body into "400, there
                    # was an error parsing the body".
                    raise HTTPException(413, self.MESSAGE)
            return message

        await self.app(scope, counted, send)

    MESSAGE = "That is too large to send. The limit is 6 MB."

    async def _refuse(self, send):
        await _answer(send, 413, self.MESSAGE)


async def _answer(send, status: int, detail: str) -> None:
    """A JSON refusal sent from a middleware, in the shape the routes use."""
    import json
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class UploadsSignedIn:
    """Refuse an upload from nobody, before a byte of it is read.

    A file sent to a route is read into a temporary file before the route
    runs, and so before the route's own sign-in check. Every route that takes
    a file is for a signed-in worker. So a request that carries a file and no
    valid token is answered 401 here, and its body is never read. The route
    still checks the token and the worker itself: this only moves the refusal
    ahead of the reading.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("method") in ("POST", "PUT", "PATCH"):
            headers = dict(scope.get("headers") or [])
            kind = headers.get(b"content-type", b"").decode("latin-1").lower()
            if kind.startswith("multipart/"):
                from .security import decode_token
                given = headers.get(b"authorization", b"").decode("latin-1")
                token = (given.split(" ", 1)[1].strip()
                         if given.lower().startswith("bearer ") else "")
                try:
                    known = bool(token) and bool(decode_token(token))
                except Exception:
                    known = False
                if not known:
                    # The same words the routes use, so the app signs a worker
                    # out on an expired session here as it does anywhere else.
                    await _answer(send, 401,
                                  "Session expired" if token else "Sign in first")
                    return
        await self.app(scope, receive, send)


app.add_middleware(UploadsSignedIn)
app.add_middleware(BodyLimit)

# allow_credentials must stay False while allow_origins can be "*": browsers
# reject that combination outright, and the web app would fail every request
# with an opaque CORS error. Nothing here uses cookies -- auth is a Bearer
# token -- so credentials are not needed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins or ["*"],
    # Vercel gives every preview deployment its own hostname, so the named
    # production origin alone would break every preview build.
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    # Which voice a clip is, on the simulator's audio route. A page on another
    # origin cannot read a response header it has not been shown.
    expose_headers=["X-Mabia-Voice"],
)

# Recorded local-language prompts are served publicly: Africa's Talking fetches
# them over HTTPS during a call, so they cannot sit behind authentication.
AUDIO_DIR = Path(__file__).resolve().parents[1] / "audio"
AUDIO_DIR.mkdir(parents=True, exist_ok=True)


class Recordings(StaticFiles):
    """The public audio mount: recordings, and nothing a model made.

    Machine clips sit in a folder inside this directory by default, and being
    public is how a clip reaches a real call. Anything that resolves into that
    folder is reported as not there -- by where the file really is, after the
    path has been resolved, so "kusaal/../_machine/..." and a differently
    cased folder name on a filesystem that ignores case find nothing either.
    A machine clip has one public address, the route below, and that one asks
    the database first.
    """

    def lookup_path(self, path):
        from .language import pipeline
        full_path, found = super().lookup_path(path)
        if found is not None and pipeline.in_machine_folder(full_path):
            return "", None
        return full_path, found


@app.get("/audio/_machine/{language}/{name}", include_in_schema=False)
def reviewed_machine_clip(language: str, name: str,
                          db: Session = Depends(get_db)):
    """A model's clip, to a telephone network, once its wording is reviewed.

    Public, because the network fetching it cannot sign in -- so the check is
    the review itself. An unreviewed clip is a 404 here and is heard only
    through the simulator's own route, behind sign-in. Registered before the
    mount, which would otherwise answer for this address first.
    """
    from .language import pipeline
    from .language.catalogue import by_key
    from .models import Phrase

    key, dot, suffix = name.rpartition(".")
    if (language not in pipeline.ALL_LANGUAGES or not dot
            or "." + suffix.lower() not in pipeline.CLIP_SUFFIXES
            or key not in by_key()):
        raise HTTPException(404, "Not found")
    clip = pipeline.machine_clip_on_disk(language, key)
    phrase = (db.query(Phrase)
                .filter(Phrase.language == language, Phrase.key == key).first())
    if (clip is None or clip.name != name
            or not pipeline.machine_clip_may_play(phrase)):
        raise HTTPException(404, "Not found")
    return FileResponse(str(clip))


app.mount("/audio", Recordings(directory=str(AUDIO_DIR)), name="audio")

from .api import (auth, circle, contacts, drivers, emergencies,  # noqa: E402
                  facility, language, metrics, nutrition, patients, setup,
                  simulator, sync, telephony, worklist)

app.include_router(auth.router)
app.include_router(setup.router)
app.include_router(patients.router)
app.include_router(contacts.router)
app.include_router(circle.router)
app.include_router(drivers.router)
app.include_router(worklist.router)
app.include_router(emergencies.router)
app.include_router(telephony.router)
app.include_router(simulator.router)
app.include_router(nutrition.router)
app.include_router(language.router)
app.include_router(sync.router)
app.include_router(facility.router)
app.include_router(metrics.router)

from .api import demo as demo_roster  # noqa: E402

app.include_router(demo_roster.router)

from .api import voice_reports as voice_report_routes  # noqa: E402

app.include_router(voice_report_routes.router)


@app.on_event("startup")
def on_startup() -> None:
    Base.metadata.create_all(bind=engine)
    # create_all never alters an existing table, so every column added since a
    # database was first created is missing from it until this runs.
    from .migrate import add_missing_columns
    changed = add_missing_columns(engine)
    if changed:
        print("schema: added {}".format(", ".join(changed)))
    from . import services
    from . import settings_store as store
    from .db import SessionLocal
    db = SessionLocal()
    try:
        # Whether or not this deployment seeds: a programme's own database
        # holds schedules built before the rule existed.
        set_aside = services.settle_contacts_before_enrolment(db)
        if set_aside:
            print("schedule: set aside {} contacts from before enrolment"
                  .format(set_aside))
        if settings.seed_on_start:
            from .seed import seed
            seed(db)
        db.commit()
        # Read once here, so the health check below has it without asking.
        store.epoch(db)
    finally:
        db.close()


@app.get("/api/health", tags=["health"])
async def health():
    """Is the service up, and in which mode.

    Async, and it touches nothing that can block: no database, no disk, no
    other service. An ordinary route runs on one of a fixed number of worker
    threads, so when those are all busy -- forty requests each waiting on the
    language service was enough -- the health check queued behind them and the
    host concluded the service was dead. This one is answered by the event
    loop itself.

    `mode` says whether the public-demo restrictions are in force, so a deploy
    can be checked without signing in.

    `epoch` names the database behind this service: a random id that changes
    when the database is recreated or the demo is reset, so a browser can tell
    that what it kept offline belongs to one that is gone. Read from memory,
    where startup and every sign-in leave it, for the reason above. Null only
    if nothing has read it yet, which means "not known", not "changed".
    """
    from . import settings_store as store
    return {"ok": True, "app": settings.app_name, "version": app.version,
            "mode": "public_demo" if public_demo() else "standard",
            "epoch": store.known_epoch()}


@app.get("/", include_in_schema=False)
def root():
    return {"service": "Mabia AI", "docs": "/docs", "health": "/api/health"}
