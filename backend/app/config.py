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
