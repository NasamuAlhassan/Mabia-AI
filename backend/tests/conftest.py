"""Shared fixtures, and one guarantee: tests never touch the real recordings.

Three tests wrote into backend/audio/, which is tracked by git and holds the
only Dagbani recordings anyone has made. One of them renamed a committed clip
and renamed it back *only if the test passed*, so any failure after that point
left a real recording missing from the working tree -- and then cascaded, since
every other Dagbani test depends on that file existing. It showed up as
unrelated tests failing under unrelated changes, and as a suite whose result
depended on the order it ran in and on what the last run left behind.

So the whole audio tree is copied into a temporary directory once per session
and everything is pointed at the copy. Tests can write, retire and delete
freely; the repository's recordings are never opened for writing.
"""
import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

REAL_AUDIO = Path(__file__).resolve().parents[1] / "audio"


@pytest.fixture(scope="session", autouse=True)
def sandboxed_audio(tmp_path_factory):
    sandbox = tmp_path_factory.mktemp("audio")
    if REAL_AUDIO.exists():
        shipped = _shipped_recordings()
        if shipped is None:
            # No git to ask. Everything but the machine folder, then.
            shutil.copytree(REAL_AUDIO, sandbox, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("_machine"))
        else:
            for name in shipped:
                target = sandbox / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REAL_AUDIO / name, target)

    from app.language import pipeline
    original = pipeline.AUDIO_ROOT
    pipeline.AUDIO_ROOT = sandbox
    try:
        yield sandbox
    finally:
        pipeline.AUDIO_ROOT = original


def _shipped_recordings():
    """The recordings the repository tracks, or None if git cannot say.

    The sandbox is a copy of what ships, not of whatever is in the folder. A
    clip a model synthesised on this machine an hour ago is not part of the
    repository, and a suite that copied it in would pass or fail on whichever
    lines somebody happened to try on the demo stage: a fresh database adopts
    any clip it finds beside the recordings as one of them. That happened --
    a stray machine clip of the escape hint turned "press 9" into a <Play> and
    failed a test about something else entirely.
    """
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", "."], cwd=str(REAL_AUDIO),
            capture_output=True, timeout=30, check=True).stdout
    except Exception:
        return None
    names = [name for name in listed.decode("utf-8", "replace").split("\0")
             if name and (REAL_AUDIO / name).is_file()]
    return names or None


@pytest.fixture(autouse=True)
def _recordings_are_untouched():
    """Fail loudly if anything ever writes to the tracked audio directory."""
    before = _snapshot()
    yield
    after = _snapshot()
    assert after == before, (
        "a test modified the repository's own recordings: {}".format(
            sorted(set(before) ^ set(after)) or "contents changed"))


def _snapshot():
    """Content hashes, not sizes.

    Comparing sizes caught a rename or a deletion and nothing else: a take
    overwritten by another of the same length, or wiped to silence in place,
    passed cleanly. These are the only recordings anyone has made.
    """
    if not REAL_AUDIO.exists():
        return {}
    return {str(p.relative_to(REAL_AUDIO)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(REAL_AUDIO.rglob("*")) if p.is_file()}


class FakeStream:
    """What httpx.stream hands back, answering from a canned body.

    The language service's results arrive as an event stream, and the client
    reads it line by line against a deadline. A stand-in for the Space has to
    stand in for that too, or the client's own reading code is what goes
    untested.
    """

    def __init__(self, status: int = 200, text: str = ""):
        self.status_code = status
        self._text = text
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False

    def iter_lines(self):
        for line in self._text.splitlines():
            yield line

    def close(self):
        self.closed = True


def wav(seconds_of_silence: int = 2000) -> bytes:
    """A real WAV, big enough to get past the size check.

    Several tests built a 44-byte header, which looks_like_audio rejects as
    "too small to be a recording" -- so assertions meant to prove a *later*
    check were satisfied by the size check and never reached the thing they
    were guarding. A fixture has to be valid in every way except the one under
    test.
    """
    body = b"\x00" * seconds_of_silence
    return (b"RIFF" + (36 + len(body)).to_bytes(4, "little") + b"WAVEfmt "
            + (16).to_bytes(4, "little") + (1).to_bytes(2, "little")
            + (1).to_bytes(2, "little") + (8000).to_bytes(4, "little")
            + (16000).to_bytes(4, "little") + (2).to_bytes(2, "little")
            + (16).to_bytes(2, "little")
            + b"data" + len(body).to_bytes(4, "little") + body)


# Settings fall back to environment variables, so a developer's .env now
# changes what the tests see -- config.py loads that file into os.environ at
# import. A suite whose result depends on which credentials happen to be on the
# machine is not a suite. Every settings key is cleared before each test, and a
# test that wants one sets it explicitly.
SETTING_ENV = (
    "TELEPHONY_PROVIDER", "AT_ENVIRONMENT", "AT_USERNAME", "AT_API_KEY",
    "AT_VOICE_NUMBER", "AT_SENDER_ID", "AT_USSD_CODE", "PUBLIC_BASE_URL",
    "TEST_PHONE", "DEFAULT_LANGUAGE", "HOTLINE_NUMBER",
)


@pytest.fixture(autouse=True)
def _settings_env_is_clean(monkeypatch):
    for name in SETTING_ENV:
        monkeypatch.delenv(name, raising=False)
    # Machine clips go wherever this points. Left set on a developer's
    # machine, the tests would write theirs into a real folder outside the
    # sandbox above.
    monkeypatch.delenv("AUDIO_MACHINE_DIR", raising=False)
