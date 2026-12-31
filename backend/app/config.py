"""Configuration.

Deployment settings come from the environment. Operational settings the team
fills in from the browser -- Africa's Talking credentials, the voice number, the
phone to test against -- live in the database instead, so that the site can be
handed to someone with no shell access and still be made to place a real call.
See app.settings_store.
"""
import os
from pathlib import Path
from typing import List


def _load_dotenv() -> None:
    """Read backend/.env into the environment.

    Hand-rolled rather than pulling in python-dotenv: it is a dozen lines, and
    one fewer dependency is one fewer thing that fails to install the morning of
    a demo. Real environment variables always win, so a hosted deployment is
    unaffected by a stray local file.
    """
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()

# The value .env.example used to ship. Anyone can read it, so a token signed
# with it proves nothing.
_PUBLISHED_SECRETS = {"", "dev-secret-change-me"}


def _jwt_secret() -> str:
    """The token signing key, never a value printed in this repository.

    It fell back to a literal in the source, so a deployment that forgot to
    set it accepted a token anyone could mint for any user id -- no PIN
    needed. Unset now means a random key for this process: sign-ins stop
    surviving a restart, which is the honest cost of not configuring one.
    """
    import secrets
    value = os.getenv("JWT_SECRET", "").strip()
    if value in _PUBLISHED_SECRETS:
        print("config: JWT_SECRET is not set; using a random key for this "
              "process. Sign-ins will not survive a restart.")
        return secrets.token_urlsafe(32)
    return value


def demo_mode() -> bool:
    """Whether this deployment is a demonstration, and may be reset as one.

    DEMO_MODE says so outright. Left unset it follows SEED_ON_START, because a
    deployment that fills an empty database with the demo caseload is a demo --
    and one that has turned seeding off is somebody's real programme, whose
    records no route should be able to wipe. Read per request, like the webhook
    token, so it can be switched without a code change.
    """
    raw = os.getenv("DEMO_MODE", "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on")
    return os.getenv("SEED_ON_START", "1") == "1"


# What a visitor to the public demo is told when a route is switched off there.
PUBLIC_DEMO_LOCKED = ("Switched off on the public demo, so that one visitor "
                      "cannot change it for the next.")


def public_demo() -> bool:
    """Whether this is the demo anyone on the internet can sign in to.

    Its sign-in is printed in the README on purpose, so on that deployment
    "signed in" means nothing: every route behind a sign-in is reachable by
    anybody. Most of them are meant to be -- the whole point is that a visitor
    can place a call and confirm an emergency. A few would let one visitor
    change the demo for everyone after her, or point it at a real handset, and
    those are what this switches off.

    PUBLIC_DEMO says so outright, "1" or "0". Left unset it is on only where
    all three of these hold: the process is running on Render, the database is
    seeded on start, and the database is the built-in SQLite file. That is the
    hosted demo and nothing else. A laptop is not on Render, and a real
    programme has turned seeding off or brought its own database, so neither
    is affected unless somebody sets the variable.
    """
    raw = os.getenv("PUBLIC_DEMO", "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on")
    return (bool(os.getenv("RENDER", "").strip())
            and os.getenv("SEED_ON_START", "1") == "1"
            and settings.is_sqlite)


class Settings:
    def __init__(self) -> None:
        self.app_name = "Mabia AI"
        self.database_url = os.getenv("DATABASE_URL", "sqlite:///./mabia.db")
        # Render and other hosts still hand out the legacy postgres:// scheme,
        # which SQLAlchemy 2 no longer recognises.
        if self.database_url.startswith("postgres://"):
            self.database_url = self.database_url.replace(
                "postgres://", "postgresql://", 1)
        # Fail loudly and usefully rather than with a bare ModuleNotFoundError
        # three frames deep in SQLAlchemy.
        if self.database_url.startswith("postgresql"):
            try:
                import psycopg2  # noqa: F401
            except ImportError:  # pragma: no cover
                raise RuntimeError(
                    "DATABASE_URL points at Postgres but psycopg2 is not "
                    "installed. Add psycopg2-binary to backend/requirements.txt, "
                    "or unset DATABASE_URL to fall back to SQLite.")
        self.jwt_secret = _jwt_secret()
        self.jwt_algorithm = "HS256"
        self.jwt_ttl_hours = int(os.getenv("JWT_TTL_HOURS", "12"))
        self.public_base_url = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
        self.cors_origins: List[str] = [
            o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()
        ]
        self.seed_on_start = os.getenv("SEED_ON_START", "1") == "1"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


settings = Settings()
