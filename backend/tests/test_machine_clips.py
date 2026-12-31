"""Where a model's clip is kept, and what may be done with it.

A clip found beside the recordings, by a database that has no row for it, is
adopted as audio that shipped with the build -- trusted, and played on real
calls. That is right for a studio recording. For a clip a model synthesised a
minute ago it was a way round the review gate that needed nothing more than a
fresh database, which the free host provides on every restart.

So machine clips live in a folder of their own. These tests hold that folder
to its one job: nothing in it reaches a real call until a person has reviewed
the wording, whatever else is lost, moved or mislabelled along the way.
"""
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "machine.db")
os.environ["SEED_ON_START"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db import Base, SessionLocal, engine, get_db  # noqa: E402
from app.language import pipeline  # noqa: E402
from app.main import Recordings, app  # noqa: E402
from app.models import Phrase  # noqa: E402
from app.telephony import ivr, turns  # noqa: E402
from tests.conftest import wav  # noqa: E402

LANGUAGE = "hausa"
SAID = "We could not hear any answer. Your health worker will visit you. Goodbye."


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


@pytest.fixture(autouse=True)
def _a_clean_folder(monkeypatch):
    """Each test starts with no Hausa clips anywhere, and no escape hatch."""
    import shutil
    monkeypatch.delenv("ALLOW_UNREVIEWED_AUDIO", raising=False)
    monkeypatch.delenv("TEKYEREMA_URL", raising=False)
    monkeypatch.delenv("GHANANLP_API_KEY", raising=False)
    for folder in (pipeline.AUDIO_ROOT / LANGUAGE,
                   pipeline.machine_root() / LANGUAGE):
        shutil.rmtree(folder, ignore_errors=True)
    yield
    for folder in (pipeline.AUDIO_ROOT / LANGUAGE,
                   pipeline.machine_root() / LANGUAGE):
        shutil.rmtree(folder, ignore_errors=True)


def _line(db, key="no_answer", status="translated"):
    """One Hausa line with wording and no clip."""
    pipeline.sync_catalogue(db, LANGUAGE)
    phrase = (db.query(Phrase)
                .filter(Phrase.language == LANGUAGE, Phrase.key == key).one())
    phrase.translated_text = "Ba mu ji amsa ba."
    phrase.status = status
    phrase.audio_path = phrase.audio_source = phrase.audio_bytes = None
    db.commit()
    return phrase


def _a_new_database():
    """What a restart on the free host leaves: the disk, and no rows."""
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(bind=fresh)
    return sessionmaker(bind=fresh)()


def _on_a_real_call(db, key="no_answer"):
    return ivr.say_or_play(db, "", LANGUAGE, key, SAID)


def _on_the_stage(db):
    return turns.parts(db, LANGUAGE,
                       "<Response><Say>{}</Say></Response>".format(SAID))[0]


# ------------------------------------------------------------ where it goes


@pytest.mark.parametrize("source", ["tekyerema_tts", "khaya_tts", "mms_tts"])
def test_a_models_clip_is_never_written_beside_the_recordings(db, source):
    phrase = _line(db)
    pipeline.write_audio(db, phrase, wav(), source=source)
    db.commit()

    assert phrase.audio_path == "_machine/hausa/no_answer.wav"
    assert (pipeline.machine_root() / LANGUAGE / "no_answer.wav").is_file()
    assert not (pipeline.AUDIO_ROOT / LANGUAGE).exists(), \
        "a machine clip was written into the folder that ships"
    assert pipeline.recording_on_disk(LANGUAGE, "no_answer") is None
    assert pipeline.in_machine_folder(pipeline.clip_on_disk(LANGUAGE, "no_answer"))
    assert pipeline.clip_file(phrase.audio_path).read_bytes() == wav()


def test_a_persons_recording_goes_where_it_always_did(db):
    phrase = _line(db)
    pipeline.write_audio(db, phrase, wav(), source="recorded")
    db.commit()
    assert phrase.audio_path == "hausa/no_answer.wav"
    assert (pipeline.AUDIO_ROOT / LANGUAGE / "no_answer.wav").is_file()
    assert not (pipeline.machine_root() / LANGUAGE).exists()
    assert "<Play" in _on_a_real_call(db)


def test_a_line_never_has_two_live_clips(db):
    """A new recording takes the model's clip out of service."""
    phrase = _line(db)
    pipeline.write_audio(db, phrase, wav(900), source="tekyerema_tts")
    pipeline.write_audio(db, phrase, wav(1800), source="recorded")
    db.commit()
    assert pipeline.machine_clip_on_disk(LANGUAGE, "no_answer") is None
    assert phrase.audio_source == "recorded"
    # Retired, not destroyed.
    assert list((pipeline.machine_root() / LANGUAGE).glob("no_answer.*retired*"))


def test_a_name_cannot_carry_a_clip_across_the_two_folders(db):
    phrase = _line(db)
    phrase.language = "_machine"
    with pytest.raises(ValueError):
        pipeline.write_audio(db, phrase, wav(), source="recorded")
    phrase.language = "../hausa"
    with pytest.raises(ValueError):
        pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.rollback()


# ------------------------------------------------------- losing the database


def test_a_machine_clip_and_an_empty_database_is_not_played_to_a_real_call(db):
    """The hole this folder closes. Beside the recordings, this clip would
    have been adopted as "shipped" and played."""
    phrase = _line(db, status="reviewed")
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()
    assert "<Play" in _on_a_real_call(db), "a reviewed clip should play"

    fresh = _a_new_database()
    try:
        # Before anything has even looked at the disk.
        assert _on_a_real_call(fresh).startswith("<Say>")

        pipeline.sync_catalogue(fresh, LANGUAGE)
        fresh.commit()
        row = (fresh.query(Phrase)
                    .filter(Phrase.language == LANGUAGE,
                            Phrase.key == "no_answer").one())
        # Put back on its line as what it is, so nobody pays to make it again.
        assert row.audio_path == "_machine/hausa/no_answer.wav"
        assert row.audio_source == "machine_tts" != "shipped"
        assert row.audio_source in pipeline.SYNTHESISED_SOURCES
        # The review lived in the database that was lost. It is gone with it.
        assert row.status != "reviewed"
        assert pipeline.audio_is_held_back(row)
        assert pipeline.status(fresh, LANGUAGE)["held_back"] == 1

        assert _on_a_real_call(fresh).startswith("<Say>"), \
            "a machine clip nobody can vouch for went down a real line"
        # With no database to ask at all, the answer is still no.
        assert _on_a_real_call(None).startswith("<Say>")

        # The stage may still play it, and says what it is playing.
        part = _on_the_stage(fresh)
        assert part["voice"] == "machine" and part["held_back"] is True
        assert part["audio_url"] == "/api/simulator/audio/hausa/no_answer"
    finally:
        fresh.close()


def test_approving_the_wording_is_what_puts_it_on_a_real_call(client, db, auth):
    phrase = _line(db)
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()
    public = "/audio/_machine/hausa/no_answer.wav"

    # Unreviewed: English on the line, and nothing at the public address.
    assert _on_a_real_call(db).startswith("<Say>")
    assert client.get(public).status_code == 404
    # The signed-in simulator route is the only place it can be heard.
    heard = client.get("/api/simulator/audio/hausa/no_answer", headers=auth)
    assert heard.status_code == 200 and heard.content == wav()
    assert heard.headers["x-mabia-voice"] == "machine"
    assert client.get("/api/simulator/audio/hausa/no_answer").status_code == 401

    # A person reads the line and approves it as it stands.
    r = client.put("/api/language/phrases/{}".format(phrase.id), headers=auth,
                   json={"translated_text": phrase.translated_text,
                         "reviewed": True})
    assert r.status_code == 200
    db.expire_all()

    assert _on_a_real_call(db) == '<Play url="{}"/>'.format(public)
    # And the address a telephone network is handed resolves, without sign-in.
    fetched = client.get(public)
    assert fetched.status_code == 200 and fetched.content == wav()
    part = _on_the_stage(db)
    assert part["voice"] == "reviewed" and part["held_back"] is False
    assert client.get("/api/simulator/audio/hausa/no_answer",
                      headers=auth).headers["x-mabia-voice"] == "reviewed"


def test_a_recording_in_the_language_folder_still_ships(db):
    """Adoption is unchanged for the folder it was always meant for."""
    folder = pipeline.AUDIO_ROOT / LANGUAGE
    folder.mkdir(parents=True)
    (folder / "no_answer.wav").write_bytes(wav())

    fresh = _a_new_database()
    try:
        pipeline.sync_catalogue(fresh, LANGUAGE)
        fresh.commit()
        row = (fresh.query(Phrase)
                    .filter(Phrase.language == LANGUAGE,
                            Phrase.key == "no_answer").one())
        assert row.audio_path == "hausa/no_answer.wav"
        assert row.audio_source == "shipped"
        assert not pipeline.audio_is_held_back(row)
        assert _on_a_real_call(fresh) == '<Play url="/audio/hausa/no_answer.wav"/>'
        assert _on_the_stage(fresh)["voice"] == "reviewed"
    finally:
        fresh.close()


def test_a_recording_outranks_a_models_clip_of_the_same_line(db):
    for folder in (pipeline.AUDIO_ROOT / LANGUAGE,
                   pipeline.machine_root() / LANGUAGE):
        folder.mkdir(parents=True)
    (pipeline.AUDIO_ROOT / LANGUAGE / "no_answer.wav").write_bytes(wav(1500))
    (pipeline.machine_root() / LANGUAGE / "no_answer.wav").write_bytes(wav(700))

    fresh = _a_new_database()
    try:
        pipeline.sync_catalogue(fresh, LANGUAGE)
        fresh.commit()
        row = (fresh.query(Phrase)
                    .filter(Phrase.language == LANGUAGE,
                            Phrase.key == "no_answer").one())
        assert row.audio_source == "shipped"
        assert pipeline.clip_on_disk(LANGUAGE, "no_answer").read_bytes() == wav(1500)
        assert "/audio/hausa/no_answer.wav" in _on_a_real_call(fresh)
    finally:
        fresh.close()


def test_a_clip_moved_into_the_machine_folder_is_found_by_its_row(db):
    """Machine clips used to be written beside the recordings. One that has
    been moved to where it belongs is the same clip."""
    phrase = _line(db)
    phrase.audio_path = "hausa/no_answer.wav"
    phrase.audio_source = "tekyerema_tts"
    db.commit()
    folder = pipeline.machine_root() / LANGUAGE
    folder.mkdir(parents=True)
    (folder / "no_answer.wav").write_bytes(wav())

    pipeline.sync_catalogue(db, LANGUAGE)
    db.commit()
    assert phrase.audio_path == "_machine/hausa/no_answer.wav"
    assert phrase.audio_source == "tekyerema_tts", \
        "what the row knew about which model made it was thrown away"
    assert pipeline.audio_is_held_back(phrase)


def test_the_demo_escape_hatch_still_works_and_is_still_off_by_default(
        client, db, monkeypatch):
    phrase = _line(db)
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()
    assert _on_a_real_call(db).startswith("<Say>")

    monkeypatch.setenv("ALLOW_UNREVIEWED_AUDIO", "1")
    assert "<Play" in _on_a_real_call(db)
    assert client.get("/audio/_machine/hausa/no_answer.wav").status_code == 200
    # Still a machine clip, but no longer one a call would hold back.
    part = _on_the_stage(db)
    assert part["voice"] == "machine" and part["held_back"] is False


# ---------------------------------------------------------- the public mount


def test_the_public_mount_never_serves_the_machine_folder(db):
    phrase = _line(db)
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()
    mount = Recordings(directory=str(pipeline.AUDIO_ROOT))

    # The recordings are served as before.
    _, found = mount.lookup_path("dagbani/closing.wav")
    assert found is not None

    for path in ("_machine/hausa/no_answer.wav",
                 "dagbani/../_machine/hausa/no_answer.wav",
                 "_machine/./hausa/no_answer.wav",
                 "_MACHINE/hausa/no_answer.wav"):
        full, found = mount.lookup_path(path)
        assert found is None and full == "", \
            "the public mount served a machine clip at {}".format(path)


def test_the_public_address_answers_only_for_a_reviewed_line_of_the_script(
        client, db):
    phrase = _line(db, status="reviewed")
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()
    assert client.get("/audio/_machine/hausa/no_answer.wav").status_code == 200

    for path in ("/audio/_machine/hausa/no_answer.mp3",      # not the file
                 "/audio/_machine/hausa/no_answer",
                 "/audio/_machine/hausa/not_a_line.wav",
                 "/audio/_machine/klingon/no_answer.wav",
                 "/audio/_machine/hausa/closing.wav",        # no clip
                 "/audio/_machine/hausa/no_answer.wav.retired",
                 "/audio/_machine/hausa"):
        assert client.get(path).status_code == 404, path

    phrase.status = "translated"
    db.commit()
    assert client.get("/audio/_machine/hausa/no_answer.wav").status_code == 404


def test_the_machine_folder_can_be_pointed_at_another_disk(
        client, db, tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIO_MACHINE_DIR", str(tmp_path))
    assert pipeline.machine_root() == tmp_path

    phrase = _line(db, status="reviewed")
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()

    assert (tmp_path / LANGUAGE / "no_answer.wav").is_file()
    assert not (pipeline.AUDIO_ROOT / "_machine" / LANGUAGE).exists()
    # The row's name for it does not change with where the folder is.
    assert phrase.audio_path == "_machine/hausa/no_answer.wav"
    assert pipeline.clip_file(phrase.audio_path) == tmp_path / LANGUAGE / "no_answer.wav"
    assert _on_a_real_call(db) == '<Play url="/audio/_machine/hausa/no_answer.wav"/>'
    assert client.get("/audio/_machine/hausa/no_answer.wav").content == wav()

    # Pointed at the recordings themselves it would undo the separation, so
    # that one setting is ignored.
    monkeypatch.setenv("AUDIO_MACHINE_DIR", str(pipeline.AUDIO_ROOT))
    assert pipeline.machine_root() == pipeline.AUDIO_ROOT / "_machine"


# ------------------------------------------------------- reviewing by ear


def test_a_reviewer_can_still_hear_a_clip_the_public_mount_withholds(
        client, db, auth):
    """Approving a line means listening to it first."""
    phrase = _line(db)
    pipeline.write_audio(db, phrase, wav(), source="tekyerema_tts")
    db.commit()

    rows = client.get("/api/language/phrases", headers=auth,
                      params={"language": LANGUAGE}).json()["phrases"]
    row = next(r for r in rows if r["key"] == "no_answer")
    assert row["held_back"] is True
    assert row["audio_url"] == "/audio/_machine/hausa/no_answer.wav"
    assert client.get(row["audio_url"]).status_code == 404
    assert row["listen_url"] == "/api/language/phrases/{}/audio".format(phrase.id)

    assert client.get(row["listen_url"]).status_code == 401
    heard = client.get(row["listen_url"], headers=auth)
    assert heard.status_code == 200 and heard.content == wav()
    assert heard.headers["content-type"] == "audio/wav"

    quiet = next(r for r in rows if r["key"] == "closing")
    assert quiet["listen_url"] is None and quiet["held_back"] is False
    assert client.get("/api/language/phrases/nothing/audio",
                      headers=auth).status_code == 404
