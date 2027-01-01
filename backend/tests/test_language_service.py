"""The language service, as the platform talks to it.

Our own Space translates and speaks; these pin the ways that conversation can
go wrong without anybody noticing -- a request shaped for an endpoint that does
not exist, a dropped connection read as an outage, a failure reported as
"None", a batch that loses an hour's work to its last line -- and the small
bench on the Voice screen that lets a worker try it for herself.

Nothing here touches the network. The Space is stood in for at the HTTP layer,
so the client's own code is what runs.
"""
import base64
import json
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "language.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.language import khaya, pipeline, tekyerema  # noqa: E402
from app.language.khaya import LanguageResult  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Phrase  # noqa: E402
from tests.conftest import FakeStream, wav  # noqa: E402

SPACE = "https://space.test"


@pytest.fixture(scope="module")
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    from app.seed import seed
    seed(session)
    session.commit()
    app.dependency_overrides[get_db] = lambda: session
    yield session
    app.dependency_overrides.clear()
    session.close()


@pytest.fixture(scope="module")
def client(db):
    return TestClient(app)


@pytest.fixture(scope="module")
def auth(client):
    r = client.post("/api/auth/login",
                    json={"phone": "+233200000001", "pin": "1234"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(scope="module", autouse=True)
def _clips_made_here_are_removed():
    yield
    import shutil
    shutil.rmtree(pipeline.machine_root() / "hausa", ignore_errors=True)


class _Resp:
    def __init__(self, status=200, body=None, text="", content=b""):
        self.status_code = status
        self._body = body
        self.text = text
        self.content = content

    def json(self):
        return self._body


def _stream(event, data):
    return "event: heartbeat\ndata: null\n\nevent: {}\ndata: {}\n\n".format(
        event, json.dumps(data))


@pytest.fixture
def space(monkeypatch):
    """The Space's Gradio call/stream pair, answered from a table.

    `answers` maps an endpoint name to the stream its GET returns. Everything
    sent is kept, so a test can read back exactly what went over the wire.
    """
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    monkeypatch.delenv("GHANANLP_API_KEY", raising=False)
    monkeypatch.delenv("ALLOW_UNREVIEWED_AUDIO", raising=False)
    wire = {"posts": [], "gets": [], "streams": [], "timeouts": [],
            "audio": wav(),
            "answers": {
                "translate": _stream("complete", [json.dumps(
                    {"translation": "Kana da zazzabi?", "covered": True})]),
                "tts_voice": _stream("complete", [{"path": "/tmp/x.wav"}]),
                "asr_b64": _stream("complete", ["You have a fever."]),
                "health": _stream("complete", [json.dumps(
                    {"ok": True, "languages": ["hau", "eng"]})]),
            }}

    def post(url, json=None, timeout=None):
        wire["posts"].append((url.rsplit("/", 1)[-1], json))
        wire["timeouts"].append(timeout)
        return _Resp(200, {"event_id": "e1"})

    def get(url, timeout=None):
        wire["gets"].append(url)
        wire["timeouts"].append(timeout)
        return _Resp(200, content=wire["audio"])

    def stream(method, url, timeout=None):
        wire["streams"].append(url)
        wire["timeouts"].append(timeout)
        name = url.split("/gradio_api/call/")[1].split("/")[0]
        answer = wire["answers"][name]
        return answer if isinstance(answer, FakeStream) else FakeStream(200, answer)

    monkeypatch.setattr(tekyerema.httpx, "post", post)
    monkeypatch.setattr(tekyerema.httpx, "get", get)
    monkeypatch.setattr(tekyerema.httpx, "stream", stream)
    return wire


@pytest.fixture
def no_space(monkeypatch):
    monkeypatch.delenv("TEKYEREMA_URL", raising=False)
    monkeypatch.delenv("GHANANLP_API_KEY", raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached for the network")
    monkeypatch.setattr(tekyerema.httpx, "post", refuse)
    monkeypatch.setattr(tekyerema.httpx, "get", refuse)
    monkeypatch.setattr(tekyerema.httpx, "stream", refuse)


# ------------------------------------------------------------ the client


def test_speech_is_asked_for_with_the_arguments_the_space_takes(space):
    """tts_voice takes text, language, voice and speed. A fifth was sent."""
    out = tekyerema.synthesise("Kana da zazzabi?", "hausa")
    assert out.ok and out.audio == wav()
    assert space["posts"] == [
        ("tts_voice", {"data": ["Kana da zazzabi?", "hau", "Female", 1.0]})]
    # The clip is fetched from the host we configured, never one a response
    # names.
    assert space["gets"][-1] == SPACE + "/gradio_api/file=/tmp/x.wav"


def test_english_is_spoken_by_our_own_voice(space, monkeypatch):
    # The English voice is ours like the others, so it is on with nothing set.
    monkeypatch.delenv("TEKYEREMA_ENGLISH_VOICE", raising=False)
    assert tekyerema.has_voice("english")
    assert "tekyerema" in pipeline.providers_for("english")
    assert tekyerema.synthesise("Do you have a fever?", "english").ok
    assert space["posts"][0][1]["data"][1] == "eng"


def test_a_deployment_can_switch_the_english_voice_off(space, monkeypatch):
    # With it off nothing is asked of the service in English, and the other
    # languages are untouched.
    monkeypatch.setenv("TEKYEREMA_ENGLISH_VOICE", "0")
    result = tekyerema.synthesise("Do you have a fever?", "english")
    assert not result.ok and result.error == tekyerema.ENGLISH_VOICE_OFF
    assert space["posts"] == []
    assert not tekyerema.has_voice("english")
    assert tekyerema.has_voice("dagbani")
    assert "tekyerema" not in pipeline.providers_for("english")


def test_a_failure_to_reach_the_service_does_not_print_its_address(
        space, monkeypatch):
    def down(*args, **kwargs):
        raise tekyerema.httpx.ConnectError("no route")
    monkeypatch.setattr(tekyerema, "_send", down)
    result = tekyerema.synthesise("Kana da zazzabi?", "hausa")
    assert not result.ok
    assert "ConnectError" in result.error and SPACE not in result.error
    assert "http" not in result.error


def test_someone_waiting_is_given_a_shorter_wait_than_a_batch(space):
    """Each request is given what is left of one budget for the whole clip,
    so the three of them together cannot outlast it."""
    tekyerema.synthesise("Kana da zazzabi?", "hausa")
    batch = space["timeouts"]
    assert len(batch) == 3                      # ask, wait, fetch the file
    assert all(tekyerema.CALL_TIMEOUT - 5 < t <= tekyerema.CALL_TIMEOUT
               for t in batch)
    assert batch == sorted(batch, reverse=True), "the clock ran backwards"

    space["timeouts"] = []
    tekyerema.synthesise("Kana da zazzabi?", "hausa",
                         timeout=tekyerema.INTERACTIVE_TIMEOUT)
    tekyerema.translate("Do you have a fever?", "hausa",
                        timeout=tekyerema.INTERACTIVE_TIMEOUT)
    assert len(space["timeouts"]) == 5
    assert all(tekyerema.INTERACTIVE_TIMEOUT - 5 < t <= tekyerema.INTERACTIVE_TIMEOUT
               for t in space["timeouts"])
    assert tekyerema.INTERACTIVE_TIMEOUT < tekyerema.CALL_TIMEOUT


def test_a_dropped_connection_is_tried_once_more(space, monkeypatch):
    """The proxy in front of the Space resets idle connections. That is not
    the Space being down."""
    answer = tekyerema.httpx.post
    attempts = []

    def flaky(url, json=None, timeout=None):
        attempts.append(url)
        if len(attempts) == 1:
            raise ConnectionResetError("reset by peer")
        return answer(url, json=json, timeout=timeout)
    monkeypatch.setattr(tekyerema.httpx, "post", flaky)

    out = tekyerema.translate("Do you have a fever?", "hausa")
    assert out.ok and out.text == "Kana da zazzabi?"
    assert len(attempts) == 2


def test_a_connection_that_stays_down_is_reported_once_not_for_ever(
        space, monkeypatch):
    attempts = []

    def dead(url, json=None, timeout=None):
        attempts.append(url)
        raise ConnectionResetError("reset by peer")
    monkeypatch.setattr(tekyerema.httpx, "post", dead)

    out = tekyerema.translate("Do you have a fever?", "hausa")
    assert out.ok is False and len(attempts) == 2
    # The words the batch job matches on to stop asking a dead service.
    assert "unavailable" in out.error.lower() and "reach" in out.error.lower()


def test_a_timeout_is_not_waited_out_twice(space, monkeypatch):
    attempts = []

    def slow(url, json=None, timeout=None):
        attempts.append(url)
        raise tekyerema.httpx.ReadTimeout("too slow")
    monkeypatch.setattr(tekyerema.httpx, "post", slow)

    out = tekyerema.synthesise("Kana da zazzabi?", "hausa",
                               timeout=tekyerema.INTERACTIVE_TIMEOUT)
    assert out.ok is False and len(attempts) == 1
    assert "unavailable" in out.error.lower()
    assert "40 seconds" in out.error


@pytest.mark.parametrize("data,expected", [
    (None, "may still be loading the model"),
    ({"error": "CUDA out of memory"}, "CUDA out of memory"),
    ("the queue is full", "the queue is full"),
])
def test_an_error_from_the_space_is_a_failure_a_person_can_read(
        space, data, expected):
    """An error event used to be reported as "failed: None"."""
    space["answers"]["translate"] = _stream("error", data)
    out = tekyerema.translate("Do you have a fever?", "hausa")
    assert out.ok is False
    assert expected in out.error and "None" not in out.error
    # One line's failure. It must not stop the batch asking for the next.
    assert "unavailable" not in out.error.lower()


def test_a_stream_that_ends_on_an_error_with_no_data_is_still_a_failure(space):
    space["answers"]["tts_voice"] = "event: error\n\n"
    out = tekyerema.synthesise("Kana da zazzabi?", "hausa")
    assert out.ok is False and "could not finish tts_voice" in out.error


def test_hearing_sends_the_recording_and_reads_back_the_words(space):
    out = tekyerema.asr(wav(), "english")
    assert out.ok and out.text == "You have a fever."
    name, sent = space["posts"][0]
    assert name == "asr_b64" and sent["data"][1] == "eng"
    assert base64.b64decode(sent["data"][0]) == wav()

    # An object with a text field is read as well.
    space["answers"]["asr_b64"] = _stream("complete", [{"text": " Ina kwana "}])
    assert tekyerema.asr(wav(), "hausa").text == "Ina kwana"


def test_hearing_refuses_what_the_space_cannot_decode(space):
    """A browser's own recorder makes webm. The Space fails on it obscurely."""
    out = tekyerema.asr(b"\x1a\x45\xdf\xa3" + b"\x00" * 900, "hausa")
    assert out.ok is False and "WAV only" in out.error
    assert tekyerema.asr(wav(), "gonja").ok is False
    assert space["posts"] == [], "something unreadable was sent anyway"


# ------------------------------------------------------------- the batch


def _waiting(db, language):
    pipeline.sync_catalogue(db, language)
    db.commit()
    return (db.query(Phrase)
              .filter(Phrase.language == language,
                      Phrase.status.in_(["pending", "failed", "stale"])).count())


def test_a_batch_keeps_what_it_finished_when_a_later_line_blows_up(
        db, monkeypatch):
    """One transaction for the whole run meant line three took lines one and
    two with it."""
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    monkeypatch.delenv("GHANANLP_API_KEY", raising=False)
    waiting = _waiting(db, "hausa")
    asked, open_transactions = [], []

    def translate(text, language):
        asked.append(text)
        open_transactions.append(db.in_transaction())
        if len(asked) == 3:
            raise RuntimeError("the worker was restarted")
        return LanguageResult(True, text="Hausa: " + text, provider="tekyerema")
    monkeypatch.setattr(tekyerema, "translate", translate)

    with pytest.raises(RuntimeError):
        pipeline.translate_pending(db, "hausa", limit=10)
    db.rollback()

    assert _waiting(db, "hausa") == waiting - 2, \
        "the lines already translated were lost with the one that failed"
    # And no write was left open while the service was being asked.
    assert open_transactions == [False, False, False]


def test_speech_made_before_a_failure_is_kept_too(db, monkeypatch):
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    monkeypatch.delenv("GHANANLP_API_KEY", raising=False)
    asked, open_transactions = [], []

    def synthesise(text, language):
        asked.append(text)
        open_transactions.append(db.in_transaction())
        if len(asked) == 2:
            raise RuntimeError("the worker was restarted")
        return LanguageResult(True, audio=wav(), provider="tekyerema")
    monkeypatch.setattr(tekyerema, "synthesise", synthesise)

    with pytest.raises(RuntimeError):
        pipeline.speak_translated(db, "hausa", limit=10)
    db.rollback()

    kept = (db.query(Phrase)
              .filter(Phrase.language == "hausa",
                      Phrase.audio_path.isnot(None)).all())
    assert len(kept) == 1 and kept[0].audio_source == "tekyerema_tts"
    assert pipeline.clip_on_disk("hausa", kept[0].key) is not None
    assert open_transactions == [False, False]


# ------------------------------------------------------------ who does what


def test_the_status_names_the_service_for_each_job(client, db, auth, monkeypatch):
    """The Voice screen guessed, and labelled our own Space as Meta MMS."""
    monkeypatch.delenv("TEKYEREMA_URL", raising=False)
    monkeypatch.delenv("GHANANLP_API_KEY", raising=False)
    for language in pipeline.ALL_LANGUAGES:
        status = pipeline.status(db, language)
        assert status["translator"] == "none" and status["speaker"] in ("none", "mms")

    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    assert pipeline.status(db, "dagbani")["translator"] == "tekyerema"
    assert pipeline.status(db, "hausa")["speaker"] == "tekyerema"
    # The Space has no Frafra. Khaya has, but only with a key.
    assert pipeline.status(db, "frafra")["translator"] == "none"
    monkeypatch.setenv("GHANANLP_API_KEY", "a-key")
    assert pipeline.status(db, "frafra")["translator"] == "khaya"
    assert pipeline.status(db, "frafra")["speaker"] == "khaya"
    assert pipeline.status(db, "dagbani")["speaker"] == "tekyerema"
    # Nobody has a model for Gonja.
    assert pipeline.status(db, "gonja")["translator"] == "none"
    assert pipeline.status(db, "gonja")["speaker"] == "none"

    monkeypatch.delenv("GHANANLP_API_KEY", raising=False)
    monkeypatch.setattr(tekyerema, "health", lambda: {
        "configured": True, "reachable": True, "url": SPACE,
        "languages": ["hau"], "error": None})
    body = client.get("/api/language/status", headers=auth).json()
    named = {row["language"]: (row["translator"], row["speaker"])
             for row in body["languages"]}
    assert named["twi"] == ("tekyerema", "tekyerema")
    assert named["frafra"] == ("none", "none")


# ----------------------------------------------------------------- the bench


def test_the_bench_translates_and_says_a_line(client, db, auth, space):
    r = client.post("/api/language/preview", headers=auth, params={
        "text": "Do you have a fever?", "language": "hausa", "speak": "true"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["translated"] == "Kana da zazzabi?"
    assert body["provider"] == "tekyerema"
    assert base64.b64decode(body["audio_b64"]) == wav()
    assert body["audio_type"] == "audio/wav"
    assert body["audio_provider"] == "tekyerema" and body["audio_error"] is None
    # What was spoken is the translation, not the English.
    spoken = [sent for name, sent in space["posts"] if name == "tts_voice"]
    assert spoken[0]["data"][:2] == ["Kana da zazzabi?", "hau"]

    # Nothing is stored: a sentence typed into a bench is not a script line.
    assert pipeline.clip_on_disk("hausa", "Do you have a fever?") is None


def test_the_bench_only_speaks_when_asked(client, db, auth, space):
    body = client.post("/api/language/preview", headers=auth, params={
        "text": "Do you have a fever?", "language": "hausa"}).json()
    assert body["ok"] is True and "audio_b64" not in body
    assert [name for name, _ in space["posts"]] == ["translate"]


def test_the_bench_speaks_english_without_translating_it(
        client, db, auth, space, monkeypatch):
    monkeypatch.delenv("TEKYEREMA_ENGLISH_VOICE", raising=False)
    body = client.post("/api/language/preview", headers=auth, params={
        "text": "Do you have a fever?", "language": "english",
        "speak": "true"}).json()
    assert body["translated"] == "Do you have a fever?"
    assert body["provider"] == "source" and body["audio_b64"]
    assert [name for name, _ in space["posts"]] == ["tts_voice"]


def test_the_bench_says_why_english_has_no_voice(
        client, db, auth, space, monkeypatch):
    monkeypatch.setenv("TEKYEREMA_ENGLISH_VOICE", "0")
    body = client.post("/api/language/preview", headers=auth, params={
        "text": "Do you have a fever?", "language": "english",
        "speak": "true"}).json()
    assert body["translated"] == "Do you have a fever?"
    assert body["audio_b64"] is None
    assert body["audio_error"] == tekyerema.ENGLISH_VOICE_OFF
    assert space["posts"] == []


def test_a_voice_that_fails_does_not_take_the_translation_with_it(
        client, db, auth, space):
    space["answers"]["tts_voice"] = _stream("error", {"error": "voice not loaded"})
    body = client.post("/api/language/preview", headers=auth, params={
        "text": "Do you have a fever?", "language": "hausa",
        "speak": "true"}).json()
    assert body["ok"] is True and body["translated"] == "Kana da zazzabi?"
    assert body["audio_b64"] is None
    assert "voice not loaded" in body["audio_error"]


def test_the_bench_hears_a_recording(client, db, auth, space):
    r = client.post("/api/language/hear", headers=auth,
                    files={"file": ("try.wav", wav(), "audio/wav")},
                    data={"language": "english"})
    assert r.status_code == 200, r.text
    assert r.json() == {"text": "You have a fever.", "language": "english",
                        "provider": "tekyerema"}

    # The language may travel in the query string instead.
    r = client.post("/api/language/hear", headers=auth,
                    params={"language": "hausa"},
                    files={"file": ("try.wav", wav(), "audio/wav")})
    assert r.status_code == 200 and r.json()["language"] == "hausa"
    assert space["posts"][-1][1]["data"][1] == "hau"


def test_the_bench_says_whose_fault_a_failure_is(client, db, auth, space):
    def hear(content, language="hausa", headers=auth):
        return client.post("/api/language/hear", headers=headers,
                           files={"file": ("try.wav", content, "audio/wav")},
                           data={"language": language})

    assert hear(wav(), headers={}).status_code == 401
    assert hear(wav(), language="klingon").status_code == 422
    # Hers to fix: a recording the service cannot read.
    r = hear(b"\x1a\x45\xdf\xa3" + b"\x00" * 900)
    assert r.status_code == 400 and "WAV only" in r.json()["detail"]
    assert hear(b"RIFF" + b"\x00" * (5 * 1024 * 1024)).status_code == 400
    # Not hers: the service failing.
    space["answers"]["asr_b64"] = _stream("error", None)
    assert hear(wav()).status_code == 503


def test_the_bench_without_a_service_says_so(client, db, auth, no_space):
    r = client.post("/api/language/hear", headers=auth,
                    files={"file": ("try.wav", wav(), "audio/wav")},
                    data={"language": "hausa"})
    assert r.status_code == 503 and "TEKYEREMA_URL" in r.json()["detail"]
    body = client.post("/api/language/preview", headers=auth, params={
        "text": "Do you have a fever?", "language": "english",
        "speak": "true"}).json()
    assert body["ok"] is True and body["audio_b64"] is None
    assert body["audio_error"]
