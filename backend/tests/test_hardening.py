"""What an independent review found before the public deploy.

Each test is one way the service could be stopped, slowed or lied to by
someone holding nothing but the demo's public sign-in -- or one promise the
platform made to a woman and did not keep. None of them needs a real fault:
a slow language service, forty people pressing one button, a request sent
twice at once.

Nothing here touches the network. The language service is stood in for.
"""
import inspect
import json
import os
import tempfile
import threading
import time

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "hardening.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import events as ev  # noqa: E402
from app import main, stage  # noqa: E402
from app.api import language as language_api  # noqa: E402
from app.api import simulator as simulator_api  # noqa: E402
from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.language import pipeline, tekyerema, warmup  # noqa: E402
from app.language.khaya import LanguageResult  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CallSession, Emergency, Message, Patient, Phrase  # noqa: E402
from app.telephony import ivr  # noqa: E402
from tests.conftest import FakeStream, wav  # noqa: E402

CHO = "+233200000001"
SPACE = "https://space.test"
LANGUAGE = "twi"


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
    r = client.post("/api/auth/login", json={"phone": CHO, "pin": "1234"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(scope="module", autouse=True)
def _clips_made_here_are_removed():
    yield
    import shutil
    for folder in (pipeline.AUDIO_ROOT / LANGUAGE,
                   pipeline.machine_root() / LANGUAGE):
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(autouse=True)
def _nothing_reaches_the_network(monkeypatch):
    for name in ("TEKYEREMA_URL", "GHANANLP_API_KEY", "ALLOW_UNREVIEWED_AUDIO",
                 "DEMO_MODE", "PUBLIC_DEMO", "RENDER"):
        monkeypatch.delenv(name, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached for the network")
    for call in ("post", "get", "stream"):
        monkeypatch.setattr(tekyerema.httpx, call, refuse)


@pytest.fixture
def space(monkeypatch, db):
    """The language service, stood in for at the pipeline's edge."""
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    seen = {"translate": [], "speak": [], "meanwhile": None}

    def translate(text, language, timeout=None):
        seen["translate"].append(text)
        if seen["meanwhile"]:
            seen["meanwhile"](text)
        return LanguageResult(True, text="[{}] {}".format(language, text),
                              provider="tekyerema")

    def synthesise(text, language, timeout=None):
        seen["speak"].append(text)
        if seen["meanwhile"]:
            seen["meanwhile"](text)
        return LanguageResult(True, audio=wav(), provider="tekyerema")

    monkeypatch.setattr(tekyerema, "translate", translate)
    monkeypatch.setattr(tekyerema, "synthesise", synthesise)
    return seen


def _woman(db, name):
    return db.query(Patient).filter(Patient.name == name).one()


def _line(db, key, wording="Wo ho te sen?", status="translated"):
    """One Twi line with wording, no clip, and nothing else going on."""
    pipeline.sync_catalogue(db, LANGUAGE)
    phrase = (db.query(Phrase)
                .filter(Phrase.language == LANGUAGE, Phrase.key == key).one())
    phrase.translated_text, phrase.status = wording, status
    phrase.audio_path = phrase.audio_source = phrase.error = None
    db.commit()
    for clip in (pipeline.recording_on_disk(LANGUAGE, key),
                 pipeline.machine_clip_on_disk(LANGUAGE, key)):
        if clip is not None:
            clip.unlink()
    return phrase


def _clip(client, auth, key, language=LANGUAGE):
    return client.get("/api/simulator/audio/{}/{}".format(language, key),
                      headers=auth)


# ------------------------------------------- 1. waiting for a clip


def test_a_request_waiting_for_a_clip_holds_no_database_connection(
        client, db, auth, space, monkeypatch):
    """Sixteen requests for one missing clip, queued on its lock with the
    sign-in check's connection still checked out, used every connection in the
    pool. Every other route then waited for one and failed."""
    _line(db, "danger_fever")
    waited = []

    class Busy:
        def acquire(self, timeout=None):
            waited.append((timeout, db.in_transaction()))
            return False            # somebody else is still making it

        def release(self):
            raise AssertionError("released a lock that was never held")

    monkeypatch.setattr(pipeline, "_clip_lock", lambda language, key: Busy())
    r = _clip(client, auth, "danger_fever")

    assert r.status_code == 503
    assert r.json()["detail"] == "That clip is still being made. Try again shortly."
    # It let go of the database before queueing, and did not queue for ever.
    assert waited == [(pipeline.CLIP_WAIT, False)]
    assert pipeline.CLIP_WAIT <= 10
    assert space["speak"] == [], "a waiter made the clip a second time"


def test_the_wait_for_a_clip_really_ends(client, db, auth, space, monkeypatch):
    """The same, with a real lock held by a real maker."""
    _line(db, "danger_convulsions")
    monkeypatch.setattr(pipeline, "CLIP_WAIT", 0.2)
    lock = pipeline._clip_lock(LANGUAGE, "danger_convulsions")
    assert lock.acquire(timeout=1)
    try:
        began = time.monotonic()
        r = _clip(client, auth, "danger_convulsions")
        assert r.status_code == 503 and time.monotonic() - began < 5
    finally:
        lock.release()
    # Once the maker is done, the next request is served.
    assert _clip(client, auth, "danger_convulsions").status_code == 200


def test_a_served_clip_leaves_no_transaction_behind(client, db, auth, space):
    _line(db, "birth_plan")
    assert _clip(client, auth, "birth_plan").status_code == 200
    assert db.in_transaction() is False
    # From disk, the second time, and still nothing held.
    assert _clip(client, auth, "birth_plan").status_code == 200
    assert db.in_transaction() is False


# ---------------------------------------- 2. the Space has a real ceiling


class _Heartbeats(FakeStream):
    """A Space that is alive, queueing, and never answers."""

    def iter_lines(self):
        for _ in range(2000):
            if self.closed:
                return
            yield "event: heartbeat"
            yield "data: null"
            time.sleep(0.01)


def _a_space_at_the_wire(monkeypatch, stream):
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)

    class Started:
        status_code = 200

        def json(self):
            return {"event_id": "e1"}

    monkeypatch.setattr(tekyerema.httpx, "post",
                        lambda url, json=None, timeout=None: Started())
    monkeypatch.setattr(tekyerema.httpx, "stream",
                        lambda method, url, timeout=None: stream)


def test_a_stream_of_heartbeats_cannot_outlast_the_timeout(monkeypatch):
    """A read timeout starts again with every byte, and the result stream
    sends a heartbeat every few seconds. "timeout=40" was not a limit."""
    beating = _Heartbeats()
    _a_space_at_the_wire(monkeypatch, beating)

    began = time.monotonic()
    out = tekyerema.translate("Do you have a fever?", "hausa", timeout=0.3)
    took = time.monotonic() - began

    assert out.ok is False and took < 2.0, "waited {:.1f}s".format(took)
    assert "unavailable" in out.error.lower() and "no answer within" in out.error
    assert beating.closed, "the stream was left open after the deadline"


def test_only_a_few_calls_to_the_space_run_at_once(monkeypatch):
    assert tekyerema.MAX_CONCURRENT == 4
    _a_space_at_the_wire(monkeypatch, FakeStream(200, "event: complete\ndata: " + json.dumps(
        [json.dumps({"translation": "Kana da zazzabi?", "covered": True})])))
    monkeypatch.setattr(tekyerema, "BUSY_WAIT", 0.05)

    for _ in range(tekyerema.MAX_CONCURRENT):       # every place is taken
        assert tekyerema._SLOTS.acquire(timeout=1)
    try:
        # Somebody at a screen is told at once, in words that are not "down".
        began = time.monotonic()
        out = tekyerema.translate("Do you have a fever?", "hausa",
                                  timeout=tekyerema.INTERACTIVE_TIMEOUT)
        assert out.ok is False and time.monotonic() - began < 1.0
        assert tekyerema.is_busy(out.error)
        assert "unavailable" not in out.error.lower(), \
            "a full queue would make a batch give the Space up for dead"
        assert tekyerema.health()["busy"] is True

        # A job nobody is watching waits its turn.
        done = []
        job = threading.Thread(target=lambda: done.append(
            tekyerema.translate("Do you have a fever?", "hausa")))
        job.start()
        job.join(0.3)
        assert job.is_alive() and done == [], "the batch did not wait"
        tekyerema._SLOTS.release()
        job.join(5)
        assert done and done[0].ok
        assert tekyerema._SLOTS.acquire(timeout=1)   # put the place back
    finally:
        for _ in range(tekyerema.MAX_CONCURRENT):
            tekyerema._SLOTS.release()

    # Every place given back: one more than the limit can never be released.
    with pytest.raises(ValueError):
        tekyerema._SLOTS.release()


def test_a_busy_service_is_a_503_at_a_screen(client, db, auth, monkeypatch):
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    # With the English voice switched off there is nothing to be busy, and
    # this test is about the queue, so make sure it is on.
    monkeypatch.delenv("TEKYEREMA_ENGLISH_VOICE", raising=False)
    monkeypatch.setattr(tekyerema, "BUSY_WAIT", 0.05)
    _line(db, "closing")
    for _ in range(tekyerema.MAX_CONCURRENT):
        assert tekyerema._SLOTS.acquire(timeout=1)
    try:
        said = client.post("/api/language/preview", headers=auth, params={
            "text": "Hello.", "language": "english", "speak": "true"})
        translated = client.post("/api/language/preview", headers=auth, params={
            "text": "Do you have a fever?", "language": LANGUAGE})
        heard = client.post("/api/language/hear", headers=auth,
                            files={"file": ("a.wav", wav(), "audio/wav")},
                            data={"language": "english"})
        clip = _clip(client, auth, "closing")
    finally:
        for _ in range(tekyerema.MAX_CONCURRENT):
            tekyerema._SLOTS.release()
    for response in (said, translated, heard, clip):
        assert response.status_code == 503
        assert "busy" in response.json()["detail"]


def test_only_one_batch_runs_at_a_time(client, db, auth):
    assert language_api._BATCH.acquire(blocking=False)   # a run is under way
    try:
        for job in ("translate", "speak"):
            r = client.post("/api/language/" + job, headers=auth,
                            params={"language": "dagbani"})
            assert r.status_code == 409
            assert "already under way" in r.json()["detail"]
    finally:
        language_api._BATCH.release()
    # And the lock is given back when a run ends, however it ends.
    assert client.post("/api/language/translate", headers=auth,
                       params={"language": "gonja"}).status_code == 200
    assert language_api._BATCH.acquire(blocking=False)
    language_api._BATCH.release()
    assert client.post("/api/language/translate", headers=auth,
                       params={"language": "dagbani", "limit": 5000}).status_code == 422


def test_the_health_check_cannot_be_starved(client):
    """An ordinary route runs on a worker thread, and those can all be busy.
    This one is answered by the event loop and touches nothing that blocks."""
    assert inspect.iscoroutinefunction(main.health)
    source = inspect.getsource(main.health)
    assert "db" not in inspect.signature(main.health).parameters
    assert "Depends" not in source
    assert client.get("/api/health").json()["ok"] is True


@pytest.fixture
def warm_by_hand(monkeypatch, db):
    """The warm-up, with its runner held back until the test lets it go."""
    held, order = [], []
    monkeypatch.setenv("TEKYEREMA_URL", SPACE)
    monkeypatch.setattr(warmup, "spawn", held.append)
    monkeypatch.setattr(warmup, "WORKERS", 1)
    monkeypatch.setattr(warmup, "_JOBS", {})
    monkeypatch.setattr(warmup, "_QUEUE", [])
    monkeypatch.setattr(warmup, "_RUNNER", {"alive": False})

    class Borrowed:
        def __getattr__(self, name):
            return getattr(db, name)

        def close(self):
            pass
    monkeypatch.setattr(warmup, "session_factory", lambda: Borrowed())
    monkeypatch.setattr(pipeline, "clip_on_disk", lambda language, key: None)
    monkeypatch.setattr(pipeline, "prepare_clip",
                        lambda db, language, key, timeout=None:
                        order.append(language))
    return held, order


def _speaks(db, name, language):
    woman = _woman(db, name)
    woman.language = language
    db.commit()
    return woman


def test_one_language_is_warmed_at_a_time_in_the_whole_service(
        client, db, auth, warm_by_hand):
    """"A couple at a time" was per language. Seven visitors choosing seven
    languages was fourteen requests in flight."""
    held, order = warm_by_hand
    first = _speaks(db, "Hawa Sulemana", "twi")
    second = _speaks(db, "Rahma Osman", "ewe")
    try:
        one = client.post("/api/simulator/warm", headers=auth,
                          json={"patient_id": first.id}).json()
        two = client.post("/api/simulator/warm", headers=auth,
                          json={"patient_id": second.id}).json()
        # Both are under way as far as a page is concerned; one runner exists.
        assert one["warming"] is True and two["warming"] is True
        assert len(held) == 1, "a second runner was started for a second language"
        assert [language for language, _ in warmup._QUEUE] == ["twi", "ewe"]

        held[0]()                                    # let the runner go
        assert order and order == sorted(order, reverse=True), \
            "the two languages were warmed together, not in turn"
        assert set(order) == {"twi", "ewe"}
        assert warmup._RUNNER == {"alive": False} and warmup._QUEUE == []
        assert not warmup._JOBS["twi"]["running"]
        assert not warmup._JOBS["ewe"]["running"]
    finally:
        _speaks(db, "Hawa Sulemana", "dagbani")
        _speaks(db, "Rahma Osman", "dagbani")


def test_a_warm_up_that_cannot_start_does_not_claim_to_be_running(
        client, db, auth, warm_by_hand, monkeypatch):
    def no_threads(job):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(warmup, "spawn", no_threads)
    hawa = _speaks(db, "Hawa Sulemana", "twi")
    try:
        audio = client.post("/api/simulator/warm", headers=auth,
                            json={"patient_id": hawa.id}).json()
        assert audio["warming"] is False, "stuck on 'warming' for ever"
        assert audio["error"] == warmup.WENT_WRONG
        assert warmup._RUNNER == {"alive": False} and warmup._QUEUE == []
    finally:
        _speaks(db, "Hawa Sulemana", "dagbani")


def test_what_went_wrong_inside_is_not_shown_to_a_visitor(
        client, db, auth, warm_by_hand, monkeypatch, caplog):
    held, _ = warm_by_hand

    def broken(db, language, key, timeout=None):
        raise RuntimeError("(sqlite3.OperationalError) SELECT pin_hash FROM users")
    monkeypatch.setattr(pipeline, "prepare_clip", broken)
    hawa = _speaks(db, "Hawa Sulemana", "twi")
    try:
        client.post("/api/simulator/warm", headers=auth,
                    json={"patient_id": hawa.id})
        with caplog.at_level("ERROR", logger="mabia.warmup"):
            held[0]()
        shown = client.get("/api/simulator/stage", headers=auth,
                           params={"patient_id": hawa.id}).json()["audio"]
        assert shown["error"] == warmup.WENT_WRONG
        assert "pin_hash" not in json.dumps(shown)
        assert "pin_hash" in caplog.text, "the detail was not logged either"
    finally:
        _speaks(db, "Hawa Sulemana", "dagbani")


# --------------------------------------------------- 5. the size of a request


def test_a_request_too_large_to_read_is_refused_unread(client, auth):
    over = main.MAX_BODY_BYTES + 1024
    # Declared: refused on the header alone.
    declared = client.post("/api/auth/login", content=b"x" * over,
                           headers={"content-type": "application/json"})
    assert declared.status_code == 413
    assert "too large" in declared.json()["detail"]

    # Not declared: sent in chunks, counted as it arrives.
    def chunks():
        for _ in range(over // (256 * 1024) + 1):
            yield b"y" * (256 * 1024)
    chunked = client.post("/api/auth/login", content=chunks(),
                          headers={"content-type": "application/json"})
    assert "content-length" not in chunked.request.headers
    assert chunked.status_code == 413

    # Before sign-in: neither of those carried a token.
    assert client.post("/api/language/hear", headers=auth,
                       files={"file": ("a.wav", wav(over), "audio/wav")},
                       data={"language": "english"}).status_code == 413
    # And an ordinary request is not in the way.
    assert client.post("/api/auth/login",
                       json={"phone": CHO, "pin": "1234"}).status_code == 200


# ------------------------------------------------------- 6. what is stored


def test_a_keypress_is_one_key(client, db, auth):
    memuna = _woman(db, "Memuna Iddris")
    session_id = client.post("/api/simulator/call", headers=auth,
                             json={"patient_id": memuna.id}).json()["session_id"]
    for digit in ("12", "a", "", " 1", "<b>", "1" * 5000):
        r = client.post("/api/simulator/press", headers=auth,
                        json={"session_id": session_id, "digit": digit})
        assert r.status_code == 422, repr(digit)[:20]
    db.expire_all()
    assert db.get(CallSession, session_id).ringing is True, "a bad key answered"

    for digit in (None, "1", "*", "#"):
        r = client.post("/api/simulator/press", headers=auth,
                        json={"session_id": session_id, "digit": digit})
        assert r.status_code == 200, digit
    client.post("/api/simulator/hangup", headers=auth,
                json={"session_id": session_id})
    assert client.post("/api/simulator/press", headers=auth, json={
        "session_id": "s" * 65, "digit": "1"}).status_code == 422


def test_text_that_is_stored_has_a_length(client, db, auth):
    phrase = _line(db, "reschedule")
    long = "a" * (language_api.MAX_WORDING + 1)
    assert client.put("/api/language/phrases/{}".format(phrase.id), headers=auth,
                      json={"translated_text": long}).status_code == 422
    assert client.post("/api/language/preview", headers=auth, params={
        "text": long, "language": "english"}).status_code == 422
    assert client.post("/api/language/preview", headers=auth, params={
        "text": "", "language": "english"}).status_code == 422

    case = db.query(Emergency).first()
    assert client.post("/api/emergencies/{}/outcome".format(case.id), headers=auth,
                       json={"outcome": "care_received",
                             "note": "n" * 501}).status_code == 422
    assert client.post("/api/emergencies/{}/cancel".format(case.id), headers=auth,
                       json={"reason": "r" * 201}).status_code == 422
    assert client.put("/api/setup", headers=auth, json={
        "values": {"hotline_number": "9" * 401}}).status_code == 422
    assert client.post("/api/sync/push", headers=auth, json={"events": [{
        "event_id": "big-1", "event_type": "visit_recorded",
        "occurred_at": "2026-12-01T10:00:00",
        "payload": {"note": "n" * 20000}}]}).status_code == 422
    db.expire_all()
    assert phrase.translated_text == "Wo ho te sen?"


def test_what_a_provider_posts_is_bounded_before_it_is_kept(client, db):
    hawa = _woman(db, "Hawa Sulemana")
    from app.telephony import service as tel
    session, _ = tel.start_call(db, phone=hawa.phone, patient_id=hawa.id,
                                purpose="outreach", language="english")
    db.commit()
    client.post("/api/telephony/voice", data={
        "sessionId": session.id, "isActive": "1", "direction": "outbound",
        "destinationNumber": hawa.phone})
    client.post("/api/telephony/voice", data={
        "sessionId": session.id, "isActive": "1", "direction": "outbound",
        "destinationNumber": hawa.phone, "dtmfDigits": "7" * 5000})
    db.expire_all()
    call = db.get(CallSession, session.id)
    assert all(len(entry.get("pressed") or "") <= 4 for entry in call.transcript)
    client.post("/api/telephony/voice", data={
        "sessionId": session.id, "isActive": "0", "direction": "outbound",
        "destinationNumber": hawa.phone})


# ------------------------------------- 7. "your health worker is being told"


def _check_in(client, auth, patient, answers):
    """Ring her, have her agree to talk, and give these answers in order."""
    session_id = client.post("/api/simulator/call", headers=auth,
                             json={"patient_id": patient.id}).json()["session_id"]

    def press(digit=None):
        r = client.post("/api/simulator/press", headers=auth,
                        json={"session_id": session_id, "digit": digit})
        assert r.status_code == 200, r.text
        return [part["key"] for part in r.json()["turn"]["parts"]]

    press()
    press("1")
    for digit in answers:
        keys = press(digit)
    assert keys == ["birth_plan"], keys
    return press("1")


def _alerts(db, patient):
    db.expire_all()
    return [m.body for m in db.query(Message)
            .filter(Message.patient_id == patient.id,
                    Message.kind.in_(["red_alert", "alert"]))
            .order_by(Message.created_at).all()]


def test_a_sign_repeated_on_an_open_case_still_reaches_her_worker(
        client, db, auth):
    """Amina has a case open for bleeding. She is rung, says yes to bleeding,
    and is told her health worker is being told. Nobody was."""
    amina = _woman(db, "Amina Fuseini")
    before = _alerts(db, amina)
    cases = db.query(Emergency).filter(Emergency.patient_id == amina.id).count()

    goodbye = _check_in(client, auth, amina, ["1", "2", "2", "2", "2"])
    assert "red_closing" in goodbye

    after = _alerts(db, amina)
    assert len(after) == len(before) + 1, \
        "she was told her worker is being told, and nobody was"
    assert after[-1].startswith("Mabia: Amina Fuseini reported on her check-in call")
    assert "bleeding" in after[-1].lower()
    assert "Her case is still pending validation." in after[-1]
    assert "hotline" not in after[-1]
    # No second case for the same sign, and exactly one message.
    assert db.query(Emergency).filter(
        Emergency.patient_id == amina.id).count() == cases


def test_a_milder_sign_from_a_woman_near_care_still_reaches_her_worker(
        client, db, auth):
    """Fever alone, twenty minutes from the facility, is a visit this week:
    amber, and no emergency. She hears the same goodbye."""
    memuna = _woman(db, "Memuna Iddris")
    before = _alerts(db, memuna)

    goodbye = _check_in(client, auth, memuna, ["2", "2", "2", "1"])  # 12 weeks
    assert "red_closing" in goodbye

    assert db.query(Emergency).filter(
        Emergency.patient_id == memuna.id).count() == 0
    after = _alerts(db, memuna)
    assert len(after) == len(before) + 1
    assert after[-1].startswith("Mabia: Memuna Iddris reported on her check-in call: Fever.")
    assert "Call her:" in after[-1]


def test_a_call_that_raises_its_own_alert_is_not_told_twice(client, db, auth):
    zeinab = _woman(db, "Zeinab Mahama")
    before = _alerts(db, zeinab)
    _check_in(client, auth, zeinab, ["1", "2", "2", "2", "2"])
    after = _alerts(db, zeinab)
    assert len(after) == len(before) + 1 and after[-1].startswith("RED: Zeinab")


# ------------------------------------ 8. a slow model and a quick reviewer


def test_a_clip_made_while_the_line_was_being_corrected_is_thrown_away(
        client, db, auth, space):
    """The model takes thirty seconds. A speaker corrects and approves the
    wording in ten. Her line must not end up carrying the old wording's
    audio."""
    phrase = _line(db, "next_visit_prefix", wording="The old wording")

    def a_speaker_corrects_it(text):
        phrase.translated_text = "What a speaker wrote"
        phrase.status = "reviewed"
        db.commit()
    space["meanwhile"] = a_speaker_corrects_it

    r = _clip(client, auth, "next_visit_prefix")
    assert r.status_code == 503
    assert "changed while its clip was being made" in r.json()["detail"]
    assert space["speak"] == ["The old wording"]

    db.expire_all()
    assert phrase.translated_text == "What a speaker wrote"
    assert phrase.status == "reviewed" and phrase.audio_path is None
    assert pipeline.clip_on_disk(LANGUAGE, "next_visit_prefix") is None
    assert "<Play" not in ivr.say_or_play(db, "", LANGUAGE, "next_visit_prefix", "x")

    # Asked again, the clip is of what she wrote.
    space["meanwhile"] = None
    assert _clip(client, auth, "next_visit_prefix").status_code == 200
    assert space["speak"][-1] == "What a speaker wrote"


def test_a_translation_that_arrives_late_does_not_replace_a_persons(
        client, db, auth, space):
    phrase = _line(db, "weeks_3", wording="", status="pending")

    def a_speaker_writes_it(text):
        phrase.translated_text = "Nnawotwe mmiensa."
        phrase.status = "reviewed"
        phrase.provider = "manual"
        db.commit()
    space["meanwhile"] = a_speaker_writes_it

    r = _clip(client, auth, "weeks_3")
    assert r.status_code == 503
    db.expire_all()
    assert phrase.translated_text == "Nnawotwe mmiensa."
    assert phrase.status == "reviewed" and phrase.provider == "manual"
    assert space["speak"] == [], "the model's wording was spoken anyway"


def test_a_batch_does_not_overwrite_what_changed_while_it_waited(
        client, db, auth, space):
    """Two ways a speaker can get in first, and the batch must lose both:
    she writes the line while the model is working on that very line, or she
    writes one further down the list before its turn comes."""
    during = _line(db, "weeks_5", wording="", status="pending")
    before_its_turn = _line(db, "weeks_4", wording="", status="pending")
    order = [p.key for p in db.query(Phrase).filter(
        Phrase.language == LANGUAGE,
        Phrase.status.in_(["pending", "failed", "stale"])).all()]
    first = order[0]

    def a_speaker_writes(text):
        if text == during.source_text and during.status == "pending":
            during.translated_text, during.status = "Nnawotwe num.", "reviewed"
            db.commit()
        if len(space["translate"]) == 1 and first != "weeks_4":
            before_its_turn.translated_text = "Nnawotwe nan."
            before_its_turn.status = "reviewed"
            db.commit()
    space["meanwhile"] = a_speaker_writes
    pipeline.translate_pending(db, LANGUAGE, limit=500)
    db.expire_all()
    assert (during.translated_text, during.status) == ("Nnawotwe num.", "reviewed")
    if first != "weeks_4":
        assert (before_its_turn.translated_text,
                before_its_turn.status) == ("Nnawotwe nan.", "reviewed")
        assert before_its_turn.source_text not in space["translate"], \
            "a line a speaker had already written was sent to be translated"

    # The same for speech: a clip of the old wording must never land on a
    # line that has since been corrected and approved.
    spoken = _line(db, "weeks_6", wording="The old wording")

    def a_speaker_corrects(text):
        if text == "The old wording":
            spoken.translated_text, spoken.status = "Nnawotwe nsia.", "reviewed"
            db.commit()
    space["meanwhile"] = a_speaker_corrects
    pipeline.speak_translated(db, LANGUAGE, limit=500)
    db.expire_all()
    assert spoken.audio_path is None, \
        "audio of the old wording was put on a line marked reviewed"
    assert pipeline.clip_on_disk(LANGUAGE, "weeks_6") is None
    assert (spoken.translated_text, spoken.status) == ("Nnawotwe nsia.", "reviewed")


# ------------------------------------------------------------------- notes


def test_a_clip_is_never_half_written(db, monkeypatch):
    phrase = _line(db, "weeks_7")
    folder = pipeline.machine_root() / LANGUAGE

    def power_cut(source, target):
        raise OSError("disk full")
    monkeypatch.setattr(pipeline.os, "replace", power_cut)
    with pytest.raises(OSError):
        pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.rollback()
    assert pipeline.clip_on_disk(LANGUAGE, "weeks_7") is None
    assert not list(folder.glob("weeks_7*")), "a partial file was left behind"

    monkeypatch.undo()
    phrase = _line(db, "weeks_7")
    # Written beside its name and moved onto it: the final name only ever
    # holds a whole clip.
    seen = []
    replace = pipeline.os.replace

    def watched(source, target):
        seen.append((str(source).endswith(pipeline.PARTIAL),
                     os.path.exists(target)))
        replace(source, target)
    monkeypatch.setattr(pipeline.os, "replace", watched)
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()
    assert seen == [(True, False)]
    assert pipeline.clip_on_disk(LANGUAGE, "weeks_7").read_bytes() == wav()
    assert not list(folder.glob("*" + pipeline.PARTIAL))


def test_two_requests_cannot_ring_one_phone_twice(client, db, auth, monkeypatch):
    """"Is her phone free" and "ring it" were two steps."""
    rahma = _woman(db, "Rahma Osman")
    locked = []
    live_call = stage.live_call

    def checked(db_, phone):
        locked.append(simulator_api._RINGING.locked())
        return live_call(db_, phone)
    monkeypatch.setattr(stage, "live_call", checked)

    first = client.post("/api/simulator/call", headers=auth,
                        json={"patient_id": rahma.id})
    assert first.status_code == 200
    assert client.post("/api/simulator/call", headers=auth,
                       json={"patient_id": rahma.id}).status_code == 409
    assert client.post("/api/simulator/flash", headers=auth,
                       json={"patient_id": rahma.id}).status_code == 409
    assert locked == [True, True, True], \
        "the phone was checked outside the lock that places the call"
    assert not simulator_api._RINGING.locked()
    client.post("/api/simulator/hangup", headers=auth,
                json={"session_id": first.json()["session_id"]})


def test_the_public_mount_hides_both_machine_folders(db, tmp_path, monkeypatch):
    """With the folder moved, clips left in the old one are a model's still."""
    phrase = _line(db, "weeks_8")
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()
    left_behind = pipeline.AUDIO_ROOT / "_machine" / LANGUAGE / "weeks_8.wav"
    assert left_behind.is_file()

    monkeypatch.setenv("AUDIO_MACHINE_DIR", str(tmp_path))
    assert pipeline.machine_root() == tmp_path
    assert pipeline.in_machine_folder(left_behind)
    mount = main.Recordings(directory=str(pipeline.AUDIO_ROOT))
    for path in ("_machine/twi/weeks_8.wav",
                 "./_machine/twi/weeks_8.wav",          # what %2e decodes to
                 "dagbani/../_machine/twi/weeks_8.wav"):
        full, found = mount.lookup_path(path)
        assert found is None and full == "", path
    assert mount.lookup_path("dagbani/closing.wav")[1] is not None


def test_a_language_nobody_knows_is_spoken_in_english_not_silence(
        client, db, auth):
    """Her record's language is whatever was typed, or arrived from a queue
    filled offline. An invented one made a real call play a file that does
    not exist."""
    enrolled = client.post("/api/patients", headers=auth, json={
        "name": "Abena Unknown", "phone": "0241230077", "community": "Kpale",
        "region": "Northern", "language": "klingon", "consent": True})
    assert enrolled.status_code == 200, "an unknown language refused an enrolment"
    assert client.post("/api/patients", headers=auth, json={
        "name": "Too Long", "phone": "0241230078", "community": "Kpale",
        "region": "Northern", "language": "k" * 41,
        "consent": True}).status_code == 422

    session_id = client.post("/api/simulator/call", headers=auth, json={
        "patient_id": enrolled.json()["id"]}).json()["session_id"]
    body = client.post("/api/simulator/press", headers=auth,
                       json={"session_id": session_id}).json()
    assert "<Say>" in body["xml"] and "<Play" not in body["xml"]
    assert body["turn"]["parts"][0]["audio_url"] is None
    client.post("/api/simulator/hangup", headers=auth,
                json={"session_id": session_id})

    # Nor is it ever used to look for a file.
    for language in ("../dagbani", "dagbani/../dagbani", "_machine", ""):
        said = ivr.say_or_play(db, "http://x", language, "danger_bleeding", "x")
        assert said == "<Say>x</Say>", language


def test_an_upload_from_nobody_is_refused_before_it_is_read(client, db, auth):
    """A file is read before the route runs, and so before its sign-in check.
    Without this anybody could have the service read six megabytes at a time."""
    import asyncio

    def ask(headers):
        sent = []

        async def receive():
            raise AssertionError("the body of an upload from nobody was read")

        async def send(message):
            sent.append(message)
        scope = {"type": "http", "method": "POST", "http_version": "1.1",
                 "scheme": "http", "path": "/api/language/hear",
                 "raw_path": b"/api/language/hear", "query_string": b"",
                 "root_path": "", "server": ("testserver", 80),
                 "client": ("203.0.113.9", 1),
                 "headers": [(b"content-type",
                              b"multipart/form-data; boundary=x"),
                             (b"content-length", b"5000000")] + headers}
        asyncio.run(app(scope, receive, send))
        return sent[0]["status"], json.loads(sent[1]["body"])["detail"]

    assert ask([]) == (401, "Sign in first")
    assert ask([(b"authorization", b"Bearer not-a-token")]) == (401, "Session expired")

    # A worker who is signed in is still heard, and a form that is not a file
    # (a telephone provider's webhook) is not asked for a token here.
    said = client.post("/api/language/hear", headers=auth,
                       data={"language": LANGUAGE},
                       files={"file": ("a.wav", wav(), "audio/wav")})
    assert said.status_code != 401
