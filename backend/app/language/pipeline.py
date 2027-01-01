"""English → translate → validate → speak → store → serve.

The order matters, and so does where the work happens. Translation and speech
are done **ahead of the call and cached on disk**, never inside it: a call has a
two-second budget per keypress, and a translation round trip plus a synthesis
round trip is several seconds on a good connection. A pipeline that ran during
the call would be a demo that works on wifi and fails on a rural GSM line.

So the flow is:

  1. The catalogue produces the English source for every line the system says.
  2. Khaya translates it into Dagbani, Kusaal or Frafra.
  3. Cheap validation rejects the obvious failures — empty, an HTML error page,
     the English echoed back.
  4. Khaya speech synthesises it, if the service is up.
  5. The audio is written to backend/audio/_machine/<language>/<key>.wav. A
     recording goes to backend/audio/<language>/, which is the directory that
     ships; a model's clip never does -- see MACHINE_FOLDER.
  6. Anything without audio goes onto the recording list for a human voice.

A recorded human take is never overwritten by a generated one. A speaker who
has read a line is more trustworthy than a model, and re-running the pipeline
must not silently undo an evening in a recording room.
"""
import datetime as dt
import os
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from ..models import Phrase
from . import khaya, mms, tekyerema
from .catalogue import catalogue

AUDIO_ROOT = Path(__file__).resolve().parents[2] / "audio"

# Where clips a model made are kept, apart from the recordings.
#
# AUDIO_ROOT is the repository's own folder: the recordings in it are tracked
# and ship with the build, and a clip found there with no row in the database
# is adopted as one of them -- trusted, and played on real calls. That is right
# for a studio recording and wrong for a clip a model synthesised a minute ago
# from wording nobody has read. Kept beside the recordings, such a clip needed
# only a fresh database (every restart on the free host) or one careless
# `git add` to become audio a pregnant woman is played unreviewed.
#
# So machine clips live in a folder of their own, which adoption never scans
# and the public /audio mount never serves on its own say-so. Whether one may
# play on a real call is decided by a row in the database that says a person
# reviewed its wording -- and by nothing else, so losing the database demotes
# every clip here to "awaiting review" instead of promoting it to "shipped".
MACHINE_FOLDER = "_machine"


def machine_root() -> Path:
    """The folder machine clips live in. AUDIO_MACHINE_DIR moves it, which is
    for pointing it at a disk that outlives a deploy. Read each time, so the
    setting and the tests' sandbox both take effect without a restart."""
    override = os.getenv("AUDIO_MACHINE_DIR", "").strip()
    if override:
        chosen = Path(override)
        # Pointed at the recordings themselves, it would put every machine
        # clip back beside them -- the one arrangement this folder exists to
        # prevent. That setting is ignored rather than obeyed.
        try:
            if chosen.resolve() != AUDIO_ROOT.resolve():
                return chosen
        except OSError:
            return chosen
    return AUDIO_ROOT / MACHINE_FOLDER


def clip_file(audio_path: Optional[str]) -> Optional[Path]:
    """Where a row's clip is on disk.

    A row stores "kusaal/closing.wav" for a recording and
    "_machine/kusaal/closing.wav" for a model's clip. The second is a name,
    not a location: it resolves under machine_root(), wherever that is.
    """
    if not audio_path:
        return None
    prefix = MACHINE_FOLDER + "/"
    if audio_path.startswith(prefix):
        return machine_root() / audio_path[len(prefix):]
    return AUDIO_ROOT / audio_path


def machine_folders() -> List[Path]:
    """Every folder that may hold machine clips: where they go now, and the
    default place beside the recordings. With AUDIO_MACHINE_DIR set those are
    two folders, and clips left in the old one are no less a model's for it."""
    folders = [machine_root()]
    default = AUDIO_ROOT / MACHINE_FOLDER
    if default != folders[0]:
        folders.append(default)
    return folders


def in_machine_folder(path) -> bool:
    """Whether a file on disk is one of the machine clips.

    Asked of the resolved path, so a route to the folder that goes round by
    "." or "..", or spells it in another case on a filesystem that ignores
    case, is still a route to the folder.
    """
    try:
        parents = Path(path).resolve().parents
        return any(folder.resolve() in parents for folder in machine_folders())
    except OSError:
        return False

# Magic numbers for the container formats a telephony provider can actually
# fetch and play. Checked because the alternative is what already happened: a
# 2 kB test fixture of the letter "x" was written to disk, adopted as audio by
# its file extension, counted toward spoken coverage, served in production, and
# played at the end of every Dagbani call -- which is to say, silence, in the
# system whose README promises no call ever ends silently.
AUDIO_MAGIC = (
    b"RIFF",          # WAV
    b"ID3",           # MP3 with an ID3 tag
    b"\xff\xfb", b"\xff\xf3", b"\xff\xf2",   # bare MPEG frame
    b"OggS",          # Ogg
)

# webm/opus is what a browser MediaRecorder produces. It plays in an <audio>
# tag, so a recording made in the workbench looks fine -- and it is not
# something a GSM call can play, which is the only place it matters.
# FLAC sits here rather than above because it is real audio that this system
# cannot serve: _audio_url probes wav, mp3 and ogg only, so a FLAC upload was
# accepted, counted toward spoken coverage, and silently never played.
REJECTED_MAGIC = {b"\x1a\x45\xdf\xa3": "webm or matroska",
                  b"fLaC": "FLAC"}


def looks_like_audio(data: bytes):
    """(ok, reason). Reason is human-facing; it is shown to whoever uploaded."""
    if len(data) < 512:
        return False, "the file is too small to be a recording"
    head = data[:4]
    for magic, name in REJECTED_MAGIC.items():
        if data.startswith(magic):
            return False, ("this is {}, which this system cannot play down a "
                           "phone line. Save it as WAV and upload again".format(name))
    if any(head.startswith(m) for m in AUDIO_MAGIC):
        return True, None
    return False, "this does not look like an audio file"

# Khaya's synthesis refuses text much beyond this, which is inconvenient and
# also correct: a prompt that cannot be synthesised in one clip is a prompt a
# woman on a poor line was never going to absorb in one breath either. Measured
# against the live service: 100 characters succeeds, 120 returns HTTP 400.
MAX_SPOKEN_CHARS = 100

# audio_source values that mean "a model made this", as opposed to a person.
# Anything here may be retired when the wording changes; "recorded" never is.
# "machine_tts" is a clip found in the machine folder by a database that never
# saw it made: certainly a model's, and which model is no longer knowable.
UNKNOWN_MODEL = "machine_tts"
SYNTHESISED_SOURCES = ("khaya_tts", "mms_tts", "tekyerema_tts", UNKNOWN_MODEL)
GENERATED_SOURCES = SYNTHESISED_SOURCES + ("shipped",)


def allow_unreviewed_audio() -> bool:
    """The escape hatch for a demo or a test bench, off by default.

    With it on, machine-made clips play on calls before anyone has read the
    wording. That is fine on a laptop in front of the team and wrong on a line
    to a pregnant woman, which is why it is an environment variable somebody
    has to set on purpose and not a button.
    """
    import os
    return os.getenv("ALLOW_UNREVIEWED_AUDIO", "").strip().lower() in (
        "1", "true", "yes", "on")


def audio_is_held_back(phrase) -> bool:
    """A clip a model made from wording nobody has read yet.

    A call plays English instead until a person reviews the line. Better honest
    English than confident Twi that left a word untranslated -- the same rule
    F2M's translator applies, for the same reason. A human recording is never
    held back, and neither is a clip that shipped in the repository: those
    arrived by a person's hand, and holding them would silence the recordings
    this system already has.

    This gates the WORDING. A reviewer who approves the text has not listened
    to how a voice model says it; that is still worth a listen.
    """
    if phrase is None or not phrase.audio_path:
        return False
    if phrase.audio_source not in SYNTHESISED_SOURCES:
        return False
    return phrase.status != "reviewed" and not allow_unreviewed_audio()


def machine_clip_may_play(phrase) -> bool:
    """Whether a clip in the machine folder may be played on a real call.

    Decided from where the file is and from one fact in the database, not from
    what the row says the file is. audio_is_held_back trusts the row's account
    of its own audio, and answers "not held back" for a row that has none --
    which is exactly the row a rebuilt database has for a clip it never saw.
    Here the default is no: with no row, or a row nobody has marked reviewed,
    the clip stays off the line.
    """
    if phrase is None:
        return False
    return phrase.status == "reviewed" or allow_unreviewed_audio()

# Languages a translation service has a model for. Khaya covers dagbani, kusaal,
# frafra, twi and ewe; our own Space covers dagbani, kusaal, twi, ewe and hausa.
# Which of them can actually be reached right now depends on what is configured
# -- see translation_routes().
SPEAKABLE = ["dagbani", "kusaal", "frafra", "twi", "ewe", "hausa"]
RECORD_ONLY = ["gonja"]                          # no model; human voice only
ALL_LANGUAGES = SPEAKABLE + RECORD_ONLY


CACHE_FILE = Path(__file__).resolve().parent / "translations.json"


def load_cached(db: Session, language: str) -> int:
    """Seed translations that were already fetched and committed to the repo.

    The free Khaya tier is a call-volume quota measured in weeks, so a demo that
    re-translates on every deploy would be a demo that stops working. The corpus
    is fetched once, committed, and loaded from disk; the API is only called for
    lines that are genuinely new.
    """
    import json
    if not CACHE_FILE.exists():
        return 0
    try:
        cached = json.loads(CACHE_FILE.read_text(encoding="utf-8")).get(language, {})
    except Exception:
        return 0

    loaded = 0
    for phrase in db.query(Phrase).filter(Phrase.language == language).all():
        entry = cached.get(phrase.key)
        if not entry or phrase.translated_text:
            continue

        # Older caches stored a bare string with no record of its source.
        if isinstance(entry, dict):
            text, source = entry.get("t"), entry.get("src")
        else:
            text, source = entry, None
        if not text:
            continue

        phrase.translated_text = text
        phrase.provider = "khaya"
        # A cached translation of English that has since been rewritten is not
        # a current translation. Marked stale rather than presented as good,
        # because the alternative is confidently speaking a sentence that
        # renders wording nobody says any more.
        if source is not None and source != phrase.source_text:
            phrase.status = "stale"
            phrase.previous_text = text
        else:
            phrase.status = "translated"
        loaded += 1
    db.flush()
    return loaded


def adopt_audio_on_disk(db: Session, language: str) -> int:
    """Notice clips that exist on disk but not in this database.

    The audio ships in the repository; the database does not. On a host with an
    ephemeral disk the database is recreated on every deploy, and without this
    the platform would sit on a folder of real Dagbani and Kusaal recordings
    while telling every caller its English fallback -- silently, because nothing
    was actually broken.

    A row already pointing at a human recording is left alone.

    Only the language's own folder is trusted this way. Clips in the machine
    folder are noticed too, by the second half of this function, and are never
    adopted as shipped: see _register_machine_clips.
    """
    on_disk = _clips_in(AUDIO_ROOT / language)
    adopted = 0
    rows = db.query(Phrase).filter(Phrase.language == language).all()
    for phrase in rows:
        path = on_disk.get(phrase.key)
        if path is None or phrase.audio_path:
            continue
        phrase.audio_path = "{}/{}".format(language, path.name)
        # Where it came from is no longer knowable from the file alone, so it
        # is recorded as what it certainly is: audio that shipped with the build.
        phrase.audio_source = "shipped"
        phrase.audio_bytes = path.stat().st_size
        adopted += 1
    adopted += _register_machine_clips(language, rows)
    db.flush()
    return adopted


def _clips_in(folder: Path) -> Dict[str, Path]:
    """The playable files in one folder, by the line they are a clip of."""
    found: Dict[str, Path] = {}
    if not folder.is_dir():
        return found
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in (".wav", ".mp3"):
            continue
        # An extension is a claim, not evidence. Read the header.
        try:
            ok, _ = looks_like_audio(path.read_bytes()[:1024])
        except OSError:
            continue
        if ok:
            found.setdefault(path.stem, path)
    return found


def _register_machine_clips(language: str, rows) -> int:
    """Clips in the machine folder that this database has no record of.

    The database was lost, or this is a new one beside an old disk. Each such
    clip is put back on its line as what it is -- a model's clip, awaiting
    review -- so the Voice screen lists it and nobody pays to make it again.

    It is never registered as shipped, and never as reviewed. "Reviewed" is a
    fact about a person having read the wording, it lives only in the database,
    and the database is what was lost: the safe reading of a clip nobody can
    vouch for is that nobody has vouched for it. It will not play on a real
    call until someone does.
    """
    made = _clips_in(machine_root() / language)
    registered = 0
    for phrase in rows:
        path = made.get(phrase.key)
        if path is None:
            continue
        source = UNKNOWN_MODEL
        if phrase.audio_path:
            # A row that remembers a model's clip somewhere it no longer is.
            # Machine clips used to be written beside the recordings; one that
            # has since been moved here is the same clip, so the row is pointed
            # at it and keeps what it knows about which model made it.
            if phrase.audio_source not in SYNTHESISED_SOURCES:
                continue
            current = clip_file(phrase.audio_path)
            if current is not None and current.exists():
                continue
            source = phrase.audio_source
        phrase.audio_path = "{}/{}/{}".format(MACHINE_FOLDER, language, path.name)
        phrase.audio_source = source
        phrase.audio_bytes = path.stat().st_size
        registered += 1
    return registered


def sync_catalogue(db: Session, language: str) -> int:
    """Make sure every English line has a row for this language."""
    existing = {p.key: p for p in db.query(Phrase).filter(
        Phrase.language == language).all()}
    added = 0
    for row in catalogue():
        phrase = existing.get(row["key"])
        if phrase is None:
            db.add(Phrase(key=row["key"], language=language,
                          category=row["category"], source_text=row["text"],
                          status="unsupported" if language in RECORD_ONLY
                          else "pending"))
            added += 1
        elif phrase.source_text != row["text"]:
            # The English changed, so the translation no longer matches it.
            #
            # The old wording is KEPT rather than deleted. Deleting it assumes a
            # replacement is a request away, and with the quota exhausted it is
            # not -- a translation thrown away here cannot be regenerated for
            # weeks. So it is marked stale: still visible, still playable if
            # someone judges it close enough, and clearly flagged as describing
            # the previous English.
            phrase.previous_text = phrase.translated_text
            phrase.source_text = row["text"]
            phrase.status = "stale"
            if phrase.audio_source in GENERATED_SOURCES:
                # Move the file aside rather than only clearing the row. It used
                # to be cleared and then re-adopted from disk by the call three
                # lines below, in the same function, so the invalidation was a
                # no-op and the clip came back relabelled "shipped".
                _retire_audio(phrase)
                phrase.audio_path = None
                phrase.audio_source = None
    db.flush()
    load_cached(db, language)
    adopt_audio_on_disk(db, language)
    return added


def _retire_audio(phrase: Phrase) -> None:
    """Take a clip out of service without destroying it.

    Renamed rather than deleted: the recording is still a real human voice
    saying real words, and with the quota exhausted it cannot be regenerated
    for weeks. It keeps a .retired suffix so adopt_audio_on_disk will not pick
    it up and a person can listen and decide.
    """
    if not phrase.audio_path:
        return
    try:
        current = clip_file(phrase.audio_path)
        if current is not None and current.exists():
            _retire_file(current)
    except OSError:
        pass


def _retire_file(path) -> None:
    """Move a clip out of service without landing on an earlier one.

    rename() overwrites on POSIX, so retiring a second take of the same key
    silently destroyed the first -- in the function whose whole reason for
    renaming rather than deleting is that a recording is a real human voice
    that cannot be regenerated for weeks.
    """
    target = path.with_suffix(path.suffix + ".retired")
    n = 2
    while target.exists():
        target = path.with_suffix("{}.retired.{}".format(path.suffix, n))
        n += 1
    try:
        path.rename(target)
    except OSError:
        pass


def translate_pending(db: Session, language: str, limit: int = 200) -> Dict:
    """Translate everything still waiting. Safe to re-run."""
    if language in RECORD_ONLY:
        return {"language": language, "translated": 0, "failed": 0,
                "note": khaya.UNSUPPORTED_NOTE}

    sync_catalogue(db, language)
    # Committed here and after every line below. The whole batch used to sit in
    # one transaction until the handler's final commit: a failure on line sixty
    # rolled back the fifty-nine translations already paid for, and on SQLite
    # the open write blocked every keypress on every call for as long as the
    # batch ran -- minutes, when the Space is waking up.
    db.commit()
    pending = (db.query(Phrase)
                 .filter(Phrase.language == language,
                         Phrase.status.in_(["pending", "failed", "stale"]))
                 .limit(limit).all())

    routes = translation_routes(language)
    if not routes:
        # Said once, up front. Falling through to the loop marked every line
        # "failed" with no error at all, which reads as a fault in the lines
        # and not as a service that was never configured.
        return {"language": language, "translated": 0, "failed": 0,
                "note": "No translation service is configured for {}. Set "
                        "TEKYEREMA_URL (our language service) to translate it, "
                        "or record it by voice.".format(language)}
    translated, failed, errors = 0, 0, []
    down = {}
    for phrase in pending:
        # Read what is needed, then let the connection go. Even a read leaves a
        # transaction open, and the request below can take minutes.
        #
        # And read it now, not when the batch began. The list was drawn up
        # before the first request went out, and by the time a line's turn
        # comes a speaker may have written or approved it by hand. A line that
        # no longer needs translating is left alone.
        if phrase.status not in ("pending", "failed", "stale"):
            db.commit()
            continue
        source = phrase.source_text
        sent = _wording_of(phrase)
        db.commit()
        accepted, last_error, outage = None, None, False
        for route in routes:
            if route in down:
                last_error = last_error or down[route]
                continue
            provider = tekyerema if route == "tekyerema" else khaya
            result = provider.translate(source, language)
            if not result.ok:
                last_error = result.error
                # An outage or a quota applies to every remaining line. Stop
                # asking that route for the rest of the batch -- a service that
                # hangs for three minutes would otherwise do it once per line.
                if result.error and any(k in result.error.lower() for k in
                                        ("429", "reach", "unavailable", "quota")):
                    down[route] = result.error
                    outage = True
                continue
            problem = khaya.validate(source, result.text, language)
            if problem:
                last_error = "rejected: " + problem
                outage = False
                continue
            accepted = (route, result)
            break

        # The row is read again here, after the wait. A speaker may have
        # corrected or approved this very line while the service was thinking,
        # and what she wrote is not ours to replace with what a model said --
        # nor to mark "failed" because a model had trouble.
        if _wording_of(phrase) != sent:
            db.commit()
            continue

        if accepted is None:
            phrase.status = "failed"
            phrase.error = last_error
            failed += 1
            errors.append(last_error)
            db.commit()
            # Every route is down: the remaining lines will fail identically.
            if outage and len(down) == len(routes):
                break
            continue

        route, result = accepted
        phrase.translated_text = result.text
        phrase.status = "translated"
        phrase.provider = route
        phrase.error = None
        translated += 1
        db.commit()

    db.commit()
    return {"language": language, "translated": translated, "failed": failed,
            "errors": sorted(set(e for e in errors if e))[:3],
            "remaining": db.query(Phrase).filter(
                Phrase.language == language,
                Phrase.status.in_(["pending", "failed", "stale"])).count()}


# The container formats a call can play, in the order a call looks for them.
# ivr._audio_url probes the same three in the same order; the two must agree,
# or the demo stage would play one take while a real call played another.
CLIP_SUFFIXES = (".wav", ".mp3", ".ogg")
# A clip on its way to disk. Never a suffix anything plays or adopts.
PARTIAL = ".partial"


def _clip_in(root: Path, language: str, key: str) -> Optional[Path]:
    try:
        root = root.resolve()
        folder = (root / language).resolve()
    except OSError:
        return None
    if root not in folder.parents:
        return None
    for suffix in CLIP_SUFFIXES:
        path = folder / (key + suffix)
        if path.parent == folder and path.exists():
            return path
    return None


def recording_on_disk(language: str, key: str) -> Optional[Path]:
    """The recording a call would find for this line, or None.

    Looks on disk and not at the row, because that is what a call does: the
    file is what gets played, whatever the database believes about it.
    """
    return _clip_in(AUDIO_ROOT, language, key)


def machine_clip_on_disk(language: str, key: str) -> Optional[Path]:
    """A model's clip for this line, or None. Whether it may be played is a
    separate question: see machine_clip_may_play."""
    return _clip_in(machine_root(), language, key)


def clip_on_disk(language: str, key: str) -> Optional[Path]:
    """Any clip for this line: a recording first, a model's clip behind it.

    For the demo stage and the Voice screen, which may play both. A real call
    does not ask this -- it asks for a recording, and for a machine clip only
    once its wording is reviewed.
    """
    return (recording_on_disk(language, key)
            or machine_clip_on_disk(language, key))


def translator_for(language: str) -> str:
    """The service that would translate this language right now, by name.

    translation_routes lists Khaya for every language Khaya has a model for,
    key or no key, because the batch job wants to report "no key" per line. A
    screen asking "who would do this" needs the one that can actually be
    reached, and "none" when nothing can.
    """
    if tekyerema.configured() and tekyerema.supports(language):
        return "tekyerema"
    if khaya.configured() and khaya.KHAYA_CODE.get(language):
        return "khaya"
    return "none"


def speaker_for(language: str) -> str:
    """The service that would speak this language right now, by name."""
    if tekyerema.configured() and tekyerema.has_voice(language):
        return "tekyerema"
    if khaya.configured() and khaya.KHAYA_CODE.get(language):
        return "khaya"
    if mms.available_for(language) and mms.installed():
        return "mms"
    return "none"


def _wording_of(phrase) -> Tuple:
    """What a line says and where it stands, to compare before and after a
    wait. If any of it has moved, someone else has been at the line."""
    return (phrase.source_text, (phrase.translated_text or "").strip(),
            phrase.status, phrase.audio_path)


def translation_routes(language: str) -> List[str]:
    """Which services can translate into this language, best first.

    Our own Space first when it is configured and has a model for the
    language; Khaya behind it for the languages Khaya covers.
    """
    routes = []
    if tekyerema.configured() and tekyerema.supports(language):
        routes.append("tekyerema")
    if khaya.KHAYA_CODE.get(language):
        routes.append("khaya")
    return routes


def providers_for(language: str) -> List[str]:
    """Which synthesis routes exist for this language, best first.

    Our own Space first where it is configured and has a voice: no quota, and
    no upstream we cannot fix. Khaya next, where it has a model. MMS after that
    because it runs here, needs no credits and cannot be rate-limited. A human
    recording always outranks all of them and is never overwritten.
    """
    routes = []
    if tekyerema.configured() and tekyerema.has_voice(language):
        routes.append("tekyerema")
    if khaya.KHAYA_CODE.get(language):
        routes.append("khaya")
    if mms.available_for(language):
        routes.append("mms")
    return routes


def speak_translated(db: Session, language: str, limit: int = 200) -> Dict:
    """Synthesise audio for translated lines that have none.

    Tries each provider in turn. A quota exhausted at one does not end the job
    if another can still speak the language.
    """
    rows = (db.query(Phrase)
              .filter(Phrase.language == language,
                      Phrase.status.in_(["translated", "reviewed"]),
                      Phrase.audio_path.is_(None))
              .limit(limit).all())

    made, failed, note = 0, 0, None
    routes = providers_for(language)
    if not routes:
        return {"language": language, "generated": 0, "failed": 0,
                "note": "No synthesis model exists for {} at any provider. "
                        "These lines need a recorded human voice.".format(language),
                "needs_recording": needs_recording_count(db, language)}

    # Nothing left pending before the first request goes out, and a commit
    # after every line: see translate_pending for why.
    db.commit()
    blocked = {}
    for phrase in rows:
        # The 100-character ceiling was measured against Khaya's live service.
        # It is not MMS's limit -- MMS synthesises 400 characters happily -- so
        # applying it above the route loop refused lines the local model could
        # have spoken today, which is why eight long Kusaal lines were reported
        # unspeakable while a working route sat right there.
        # As in translate_pending: the line as it is now, not as it was when
        # the batch began. One that has since been given a voice, or lost its
        # wording, is not this job's to speak.
        if (phrase.audio_path
                or phrase.status not in ("translated", "reviewed")):
            db.commit()
            continue
        wording = phrase.translated_text or ""
        sent = _wording_of(phrase)
        db.commit()        # as above: nothing held while a service is asked
        length = len(wording)
        usable = [r for r in routes
                  if r not in blocked
                  and not (r == "khaya" and length > MAX_SPOKEN_CHARS)]
        if not usable:
            failed += 1
            # Say every reason, not the first one that happens to match. A line
            # skipped by Khaya for length and by MMS for being uninstalled was
            # reported as an MMS problem, so the operator was never told about
            # the 100-character ceiling that was the actual reason -- and that
            # was exactly the case for the long Kusaal lines.
            reasons = []
            if length > MAX_SPOKEN_CHARS and "khaya" in routes:
                reasons.append(
                    "khaya: too long at {} characters (limit {}) — shorten the "
                    "English and re-translate".format(length, MAX_SPOKEN_CHARS))
            reasons += ["{}: {}".format(r, blocked[r])
                        for r in routes if r in blocked]
            phrase.error = "; ".join(reasons) or "No route available."
            db.commit()
            continue

        # Reset per phrase. This used to be module-flow state carried across
        # iterations, so once every route was blocked the last error seen was
        # written onto phrases that had never been sent to any provider.
        last_error = None
        for route in usable:
            if route == "tekyerema":
                result = tekyerema.synthesise(wording, language)
                ok, audio, error = result.ok, result.audio, result.error
            elif route == "khaya":
                result = khaya.synthesise(wording, language)
                ok, audio, error = result.ok, result.audio, result.error
            else:
                ok, audio, error = mms.synthesise(wording, language)

            # Read again after the wait. If the wording was corrected, or the
            # line approved, or a person recorded it while the model was
            # speaking, this clip is of something the line no longer says:
            # writing it would put old wording on a line marked reviewed, or
            # take a human recording out of service.
            changed = _wording_of(phrase) != sent
            db.commit()     # and let go again before the next route is asked
            if changed:
                last_error = None
                break

            if ok:
                try:
                    write_audio(db, phrase, audio, source=route + "_tts")
                except ValueError as exc:
                    # A 200 that is not audio. Khaya's documented failure mode
                    # is an Azure "unavailable" HTML page served with a 200, and
                    # letting that raise out of here used to 500 the endpoint
                    # and roll back the whole batch -- leaving every clip
                    # already written orphaned on disk with no database row,
                    # ready for the next sync to adopt as "shipped".
                    last_error = "{} returned something that is not audio: {}".format(
                        route, exc)
                    blocked[route] = last_error
                    continue
                made += 1
                last_error = None
                # It worked. Leaving the previous failure on the row showed a
                # red error beside a line that now has a voice.
                phrase.error = None
                break

            last_error = error
            # A quota or an outage applies to every remaining line, not just
            # this one. Stop asking that provider and try the next route.
            if error and ("quota" in error.lower() or "429" in error
                          or "unavailable" in error.lower()
                          or "not installed" in error.lower()):
                blocked[route] = error
        else:
            failed += 1
            phrase.error = last_error
        note = last_error or note
        db.commit()

    db.commit()
    return {"language": language, "generated": made, "failed": failed,
            "note": note, "routes": routes,
            "blocked": sorted(blocked),
            "blocked_because": dict(blocked),
            "needs_recording": needs_recording_count(db, language)}


# ------------------------------------------------------------ one line, now


class ClipError(Exception):
    """Why a clip could not be had.

    `missing` separates the two things a caller can do about it. True means
    there is nothing to wait for -- not a line of the script, or a language no
    service can speak -- and asking again will not help. False means a service
    was asked and did not deliver, which a retry in a minute may fix.
    """

    def __init__(self, message: str, missing: bool = False):
        super().__init__(message)
        self.missing = missing


def translate_text(text: str, language: str,
                   timeout: Optional[float] = None) -> Tuple[bool, str, Optional[str], Optional[str]]:
    """One line through the translation routes, best first.

    Returns (ok, translation, route, error). The same routes, the same order
    and the same validation as the batch job, for a single line.
    """
    first_error = None
    for route in translation_routes(language):
        if route == "tekyerema":
            result = (tekyerema.translate(text, language, timeout=timeout)
                      if timeout else tekyerema.translate(text, language))
        else:
            result = khaya.translate(text, language)
        if not result.ok:
            first_error = first_error or result.error
            continue
        problem = khaya.validate(text, result.text, language)
        if problem:
            first_error = first_error or "rejected: " + problem
            continue
        return True, result.text, route, None
    return False, "", None, first_error or (
        "No translation service is configured for {}.".format(language))


def speak_text(text: str, language: str,
               timeout: Optional[float] = None) -> Tuple[bool, bytes, Optional[str], Optional[str]]:
    """One line through the synthesis routes, best first.

    Returns (ok, audio, route, error). The error reported is the first
    route's: when our own Space is down, "Khaya has no key" from the route
    behind it is true and is not the thing to fix.
    """
    first_error = None
    if (language == "english" and tekyerema.configured()
            and not tekyerema.has_voice(language)):
        # Our own service is passed over for English on purpose. If nothing
        # behind it can speak either, that is the reason worth reading.
        first_error = tekyerema.ENGLISH_VOICE_OFF
    for route in providers_for(language):
        if route == "tekyerema":
            result = (tekyerema.synthesise(text, language, timeout=timeout)
                      if timeout else tekyerema.synthesise(text, language))
            ok, audio, error = result.ok, result.audio, result.error
        elif route == "khaya":
            if len(text) > MAX_SPOKEN_CHARS:
                first_error = first_error or (
                    "khaya: too long at {} characters".format(len(text)))
                continue
            result = khaya.synthesise(text, language)
            ok, audio, error = result.ok, result.audio, result.error
        else:
            ok, audio, error = mms.synthesise(text, language)
        if ok:
            # A 200 that is not audio is a failure, however it was labelled.
            good, reason = looks_like_audio(audio)
            if good:
                return True, audio, route, None
            error = "{} returned something that is not audio: {}".format(
                route, reason)
        first_error = first_error or error
    return False, b"", None, first_error or (
        "No service can speak {}.".format(language))


_CLIP_LOCKS: Dict[Tuple[str, str], threading.Lock] = {}
_CLIP_LOCKS_GUARD = threading.Lock()

# How long a request waits for a clip somebody else is already making. Short:
# every waiter is a worker thread that can do nothing else meanwhile.
CLIP_WAIT = 10.0

STILL_BEING_MADE = "That clip is still being made. Try again shortly."
CHANGED_MEANWHILE = ("That line was changed while its clip was being made. "
                     "Try again.")


def _clip_lock(language: str, key: str) -> threading.Lock:
    with _CLIP_LOCKS_GUARD:
        return _CLIP_LOCKS.setdefault((language, key), threading.Lock())


def prepare_clip(db: Session, language: str, key: str,
                 timeout: Optional[float] = None) -> Path:
    """The clip for one line of the script, made now if there is none.

    This is the batch pipeline for a single line, in the same order: translate
    if the line has no current wording, validate, synthesise, and write the
    file where a call looks for it. What it makes is stored exactly as the
    batch job stores it -- a machine clip of unreviewed wording -- so the Voice
    screen lists it for review and a real call goes on holding it back.

    Three things are different, and all are about being asked by a person who
    is waiting.

    No transaction is open while anything is waited for -- a service, or the
    lock on a line somebody else is already making. The second mattered more
    than it looks: the sign-in check leaves the request's connection checked
    out, so sixteen requests for one missing clip, all queued on the lock,
    held every connection in the pool and every other route then waited for
    one and failed.

    One line is only ever made once at a time, and nobody waits long for it.
    A request that finds the line being made waits a few seconds and is then
    told to come back, instead of holding a worker thread for as long as the
    Space takes.

    And what the wait produces is only kept if the line is still what was
    sent. A speaker who corrects or approves the wording while a model is
    still speaking the old one must not have her work overwritten, or find
    the old wording's audio on the line she has just marked reviewed.
    """
    from .catalogue import by_key

    if language not in ALL_LANGUAGES or key not in by_key():
        raise ClipError("That is not a line this platform says.", missing=True)

    found = clip_on_disk(language, key)
    if found is not None:
        return found

    # Let the connection go before queueing behind whoever is making it.
    db.commit()
    lock = _clip_lock(language, key)
    if not lock.acquire(timeout=CLIP_WAIT):
        raise ClipError(STILL_BEING_MADE)
    try:
        return _make_clip(db, language, key, timeout)
    finally:
        lock.release()


def _make_clip(db: Session, language: str, key: str,
               timeout: Optional[float]) -> Path:
    found = clip_on_disk(language, key)
    if found is not None:
        return found

    phrase = (db.query(Phrase)
                .filter(Phrase.language == language, Phrase.key == key).first())
    if phrase is None:
        sync_catalogue(db, language)
        db.commit()
        phrase = (db.query(Phrase)
                    .filter(Phrase.language == language,
                            Phrase.key == key).first())
    if phrase is None:
        raise ClipError("That is not a line this platform says.",
                        missing=True)
    if speaker_for(language) == "none":
        db.commit()
        raise ClipError(
            "No service can speak {} here. This line needs a recorded "
            "voice.".format(language), missing=True)

    phrase_id, source = phrase.id, phrase.source_text
    wording = (phrase.translated_text or "").strip()
    sent = _wording_of(phrase)
    # A stale translation renders English that has since been rewritten.
    # Speaking it would put a voice to a sentence nobody says any more.
    if not wording or phrase.status in ("pending", "failed", "stale"):
        db.commit()
        ok, wording, route, error = translate_text(source, language, timeout)
        phrase = db.get(Phrase, phrase_id)
        if phrase is None or _wording_of(phrase) != sent:
            db.commit()
            raise ClipError(CHANGED_MEANWHILE)
        if not ok:
            phrase.error = error
            db.commit()
            raise ClipError(error or "The line could not be translated.")
        phrase.translated_text = wording
        phrase.status = "translated"
        phrase.provider = route
        phrase.error = None
        sent = _wording_of(phrase)

    db.commit()
    ok, audio, route, error = speak_text(wording, language, timeout)
    phrase = db.get(Phrase, phrase_id)
    if phrase is None or _wording_of(phrase) != sent:
        db.commit()
        # A recording made meanwhile is a clip for this line; anything else is
        # a change of wording, and this audio is of the old one.
        found = clip_on_disk(language, key)
        if found is not None:
            return found
        raise ClipError(CHANGED_MEANWHILE)
    if not ok:
        phrase.error = error
        db.commit()
        raise ClipError(error or "The line could not be spoken.")
    try:
        write_audio(db, phrase, audio, source=route + "_tts")
    except ValueError as exc:
        db.rollback()
        raise ClipError(str(exc))
    phrase.error = None
    db.commit()

    found = clip_on_disk(language, key)
    if found is None:
        raise ClipError("The clip was made and could not be stored.")
    return found


def write_audio(db: Session, phrase: Phrase, data: bytes,
                source: str = "recorded") -> Phrase:
    """Put audio on disk where a call will look for it.

    A recording goes in the language's own folder, beside the ones that ship.
    A clip a model made goes in the machine folder, whichever job made it --
    the batch run, the demo stage, the warm-up. See MACHINE_FOLDER for why the
    two are never mixed.
    """
    ok, reason = looks_like_audio(data)
    if not ok:
        raise ValueError(reason)

    made_by_a_model = source in SYNTHESISED_SOURCES
    name = phrase.key + _extension(data)

    # The API whitelists the language, but this function is the one that
    # touches the filesystem and it must not depend on its caller having been
    # careful. Both segments are resolved and checked to be inside the folder
    # they belong in, so a language or key carrying "../" cannot write outside
    # it -- and a recording cannot be slipped into the machine folder, or a
    # machine clip out of it, by a language named to do that.
    recordings = AUDIO_ROOT.resolve()
    machine = machine_root().resolve()
    root = machine if made_by_a_model else recordings
    path = (root / phrase.language / name).resolve()
    if root not in path.parents or (
            not made_by_a_model and in_machine_folder(path)):
        raise ValueError("That language or key would write outside the audio "
                         "folder, so it was refused.")

    # Retire whatever was here first. Files are named <key>.<ext>, so an mp3
    # take used to land beside the wav it replaced -- and _audio_url probes
    # .wav first, so the superseded recording kept playing. Any extension for
    # this key goes, not just the one the row happens to name.
    # Including a take with the same extension. That case was skipped, so the
    # commonest replacement of all -- a second WAV over the first -- destroyed
    # the previous recording outright, in the code whose whole reason for
    # renaming rather than deleting is that a human voice cannot be regenerated
    # for weeks.
    # In both folders, so a line never has two live clips: a new recording
    # takes the model's clip out of service, and the other way about.
    for folder in (recordings / phrase.language, machine / phrase.language):
        if not folder.is_dir():
            continue
        for stale in folder.glob(phrase.key + ".*"):
            if ".retired" not in stale.name and not stale.name.endswith(PARTIAL):
                _retire_file(stale)

    # Written beside its final name and then moved onto it, which is one step
    # for the filesystem. A clip written in place exists, half-finished, for
    # as long as the write takes -- and a call or a page that looks in that
    # moment finds a file, and plays the first third of a sentence.
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name("{}.{}{}".format(path.name, uuid.uuid4().hex[:8],
                                              PARTIAL))
    try:
        partial.write_bytes(data)
        os.replace(str(partial), str(path))
    finally:
        if partial.exists():
            try:
                partial.unlink()
            except OSError:
                pass
    phrase.audio_path = ("{}/{}/{}".format(MACHINE_FOLDER, phrase.language, name)
                         if made_by_a_model
                         else "{}/{}".format(phrase.language, name))
    phrase.audio_source = source
    phrase.audio_bytes = len(data)
    phrase.updated_at = dt.datetime.utcnow()
    db.flush()
    return phrase


def _extension(data: bytes) -> str:
    """Name the file after what it actually is.

    Everything used to be saved as .wav regardless of contents, so an MP3 or an
    Ogg upload was accepted and then served to the telephony provider under a
    name that lied about it -- the precise failure the header check above exists
    to prevent, reintroduced one line later.
    """
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return ".mp3"
    if data[:4] == b"OggS":
        return ".ogg"
    # No .flac: _audio_url probes wav, mp3 and ogg, so a flac was accepted,
    # counted toward spoken coverage, and silently unplayable. Refusing it is
    # honest; pretending to store it was not.
    return ".wav"


def too_long_to_speak(db: Session, language: str):
    """Lines that cannot be synthesised as one clip, and should be shortened.

    Reported rather than silently failed: each one is a prompt to rewrite, not a
    bug to work around.
    """
    rows = (db.query(Phrase)
              .filter(Phrase.language == language,
                      Phrase.translated_text.isnot(None)).all())
    return [{"key": p.key, "chars": len(p.translated_text),
             "category": p.category}
            for p in rows if len(p.translated_text) > MAX_SPOKEN_CHARS]


def needs_recording_count(db: Session, language: str) -> int:
    return (db.query(Phrase)
              .filter(Phrase.language == language,
                      Phrase.audio_path.is_(None)).count())


# Which lines every ordinary outreach call plays, as opposed to lines that
# depend on the month, her gaps, the week she is at, or a flow she may never
# enter. Recording the first set is what makes a call sound like her language;
# recording a food message she will not be offered until July does not.
CORE_CATEGORIES = ("script", "diet")


def status(db: Session, language: str) -> Dict:
    rows = db.query(Phrase).filter(Phrase.language == language).all()
    total = len(rows)
    core = [p for p in rows if p.category in CORE_CATEGORIES]
    core_with_audio = sum(1 for p in core if p.audio_path)
    translated = sum(1 for p in rows if p.status in ("translated", "reviewed"))
    stale = sum(1 for p in rows if p.status == "stale")
    reviewed = sum(1 for p in rows if p.status == "reviewed")
    with_audio = sum(1 for p in rows if p.audio_path)
    recorded = sum(1 for p in rows if p.audio_source == "recorded")
    return {
        "language": language,
        "total": total,
        "translated": translated,
        "reviewed": reviewed,
        "stale": stale,
        "with_audio": with_audio,
        "recorded_by_human": recorded,
        "synthesised": with_audio - recorded,
        "needs_recording": total - with_audio,
        # Clips that exist but will not play yet because nobody has reviewed the
        # wording. They are in with_audio and in core_coverage; they are not in
        # core_playable_coverage, which is the number a caller actually hears.
        "held_back": sum(1 for p in rows if audio_is_held_back(p)),
        "core_held_back": sum(1 for p in core if audio_is_held_back(p)),
        "core_playable_coverage": (round(100.0 * sum(
            1 for p in core if p.audio_path and not audio_is_held_back(p))
            / len(core), 1) if core else 0.0),
        "allow_unreviewed_audio": allow_unreviewed_audio(),
        # SPEAKABLE says a model exists somewhere; routes says one is reachable.
        "can_translate": bool(translation_routes(language)),
        "note": khaya.UNSUPPORTED_NOTE if language in RECORD_ONLY else None,
        # Two numbers, because one was misleading. spoken_coverage counts every
        # line in the catalogue equally, including thirty-four food messages of
        # which a given call plays exactly one, and eight next-visit intervals
        # of which it plays one. core_coverage is the spine every outreach call
        # walks -- greeting, consent, the five danger signs, the diet block, the
        # closing -- and it is the number behind any claim that we speak her
        # language.
        "spoken_coverage": round(100.0 * with_audio / total, 1) if total else 0.0,
        "core_total": len(core),
        "core_with_audio": core_with_audio,
        "core_coverage": (round(100.0 * core_with_audio / len(core), 1)
                          if core else 0.0),
        "too_long": too_long_to_speak(db, language),
        "routes": providers_for(language),
        "translate_routes": translation_routes(language),
        # The one service that would do each job today, by name, so a screen
        # does not have to work it out from the lists above -- it used to
        # guess, and labelled our own Space as Meta MMS. "none" means a human
        # voice, or a translation typed in by a speaker.
        "translator": translator_for(language),
        "speaker": speaker_for(language),
        "mms": mms.describe() if mms.available_for(language) else None,
    }


def recording_pack(db: Session, language: str) -> List[Dict]:
    """The list a native speaker works through, in the order they should record."""
    rows = (db.query(Phrase)
              .filter(Phrase.language == language,
                      Phrase.audio_path.is_(None))
              .all())
    priority = {"script": 0, "diet": 1, "food": 2}
    rows.sort(key=lambda p: (priority.get(p.category, 3), p.key))
    return [{"key": p.key, "category": p.category,
             "english": p.source_text,
             "to_read": p.translated_text or "(needs translation first)",
             "filename": "{}.wav".format(p.key)} for p in rows]
