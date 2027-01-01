"""Operational settings, entered from the browser rather than the shell.

A CHPS deployment is handed to people who will never open a terminal. So the
Africa's Talking credentials, the voice number, the USSD code and the phone to
test against all live in the database and are edited on a Setup screen.

Secrets are masked on read. The only way to see an API key again is to replace
it, which is the correct behaviour for a field that someone will screenshot.

Every setting also falls back to an environment variable of the same name in
upper case, and that fallback is not cosmetic. This service runs on SQLite on
Render's free plan, where the disk is wiped on every deploy -- so an API key
typed into the Setup screen survived exactly until the next push, and the first
symptom was a call that silently stopped being placed. Anything set in the
environment outlives a deploy; anything typed into the screen still wins over it
while it is there, because someone standing in front of the UI changing a value
must see that value change.
"""
import os
from typing import Dict, Optional

from sqlalchemy.orm import Session

from .models import Setting

SIMULATOR = "simulator"
AFRICASTALKING = "africastalking"

# key -> (default, is_secret, label, help)
SCHEMA = {
    "telephony_provider": (
        SIMULATOR, False, "Telephony provider",
        "Simulator needs no account and runs the whole flow on screen. "
        "Switch to Africa's Talking once your credentials are in."),
    "at_environment": (
        "sandbox", False, "Africa's Talking environment",
        "sandbox for testing, live for real calls to real handsets."),
    "at_username": (
        "sandbox", False, "Africa's Talking username",
        "Use 'sandbox' in the sandbox environment, or your app username when live."),
    "at_api_key": (
        "", True, "Africa's Talking API key",
        "From the Africa's Talking dashboard. Stored server-side and masked after saving."),
    "at_voice_number": (
        "", False, "Voice number",
        "The Africa's Talking number that places calls, e.g. +233XXXXXXXXX. "
        "Outbound calls will not work without it."),
    # Empty by default, and that is the safe direction. An alphanumeric sender
    # ID must be registered with Africa's Talking before it can be used in
    # Ghana, and sending with an unregistered one is refused -- so defaulting to
    # "MABIA" meant a new deployment's first SMS failed, and there was no way to
    # clear it: an empty saved value falls through to the default, so the field
    # could not be emptied from the screen it is edited on. Left blank, no
    # `from` is sent and the message goes out on Africa's Talking's shared
    # shortcode, which always works. Fill it in once the ID is approved.
    "at_sender_id": (
        "", False, "SMS sender ID",
        "Leave blank until Africa's Talking has approved one. An alphanumeric "
        "ID must be registered in Ghana, and sending with an unregistered one "
        "is refused. Blank sends on the shared shortcode."),
    "at_ussd_code": (
        "", False, "USSD code",
        "Your shared code, e.g. *384*1234#. Only needed for the USSD worklist."),
    "public_base_url": (
        "", False, "Public callback URL",
        "The HTTPS address Africa's Talking will call back on. Use an ngrok URL "
        "for local testing. Calls fail silently without this."),
    "test_phone": (
        "", False, "Your test phone number",
        "The handset you want to receive test calls and messages on, e.g. +233XXXXXXXXX."),
    "default_language": (
        "dagbani", False, "Default language",
        "dagbani, kusaal, frafra, gonja, twi, ewe, hausa or english."),
    "hotline_number": (
        "", False, "Hotline number",
        "The number caregivers ring and hang up on. The platform calls them back, "
        "so they spend no airtime."),
}

MASK = "••••••••"

# Set on a database session while the seed is writing through it: see get().
SEEDING = "seeding"


def get(db: Session, key: str) -> str:
    # On the public demo the provider is the simulator, whatever a saved
    # setting or an environment variable says. Its sign-in is public, so
    # anything else would let a stranger ring a real handset, or send a real
    # text, at the project's expense. Decided here, where every reader of the
    # setting comes through, so that no caller can forget to ask.
    if key == "telephony_provider":
        from .config import public_demo
        if public_demo():
            return SIMULATOR
        # Nor while the demo caseload is being written. The seed puts its past
        # emergencies through the functions a live one goes through, and those
        # text a family and ring a driver. Every number in that caseload is
        # made up, so a deployment with real credentials in its environment
        # must not dial them on its first start.
        if getattr(db, "info", {}).get(SEEDING):
            return SIMULATOR
    row = db.get(Setting, key)
    if row is not None and row.value is not None and row.value != "":
        return row.value
    # The environment, before the default. On a free-plan deploy the database
    # is a fresh file, so this is the only reason credentials still exist after
    # a push -- and "the default" for an API key is the empty string, which
    # fails as a silence rather than as an error.
    from_env = os.getenv(key.upper(), "")
    if from_env:
        return from_env
    default, _, _, _ = SCHEMA.get(key, ("", False, "", ""))
    return default


def source(db: Session, key: str) -> str:
    """Where the value in force actually came from.

    Setup shows this, because "saved" and "in force" came apart the moment
    there were two places a value could live, and a worker looking at a filled
    field needs to know whether it will still be filled tomorrow.
    """
    row = db.get(Setting, key)
    if row is not None and row.value is not None and row.value != "":
        return "saved"
    if os.getenv(key.upper(), ""):
        return "environment"
    return "default"


def set_value(db: Session, key: str, value: str) -> None:
    if key not in SCHEMA:
        return
    _, is_secret, _, _ = SCHEMA[key]
    # A masked value coming back from the browser means "unchanged".
    if is_secret and value == MASK:
        return
    row = db.get(Setting, key)
    if row is None:
        row = Setting(key=key, value=value)
        db.add(row)
    else:
        row.value = value
    db.flush()


def set_many(db: Session, values: Dict[str, str]) -> None:
    for key, value in values.items():
        set_value(db, key, value if value is not None else "")


# ------------------------------------------------------- which database this is

# The hosted demo keeps its database on a disk that is wiped whenever the host
# restarts, and a demo is reset between showings. Either way the web app is
# then talking to a different database from the one its offline cache was
# filled from, with the same address and the same sign-in, and nothing told
# it. So every database carries an id made once, when it is first set up, and
# changed when it is rebuilt. It is a random number and says nothing about
# what is in the database, which is why the health check may print it.
#
# Not in SCHEMA on purpose: it is not a setting, so the Setup screen neither
# shows it nor can write it.
EPOCH_KEY = "database_epoch"

# The last value read from or written to the database by this process. The
# health check answers from here, because it must not wait on a database.
_EPOCH = {"value": None}


def new_epoch(db: Session) -> str:
    """Give this database a new id. The caller commits.

    Called when the demo caseload is first written and again when it is
    rebuilt, which is what tells a browser that what it kept is from before.
    """
    import secrets

    value = secrets.token_hex(8)
    row = db.get(Setting, EPOCH_KEY)
    if row is None:
        db.add(Setting(key=EPOCH_KEY, value=value))
    else:
        row.value = value
    db.flush()
    return value


def epoch(db: Session) -> str:
    """This database's id, made now if it has never had one.

    Made and committed here, not left to the caller. The routes that read it
    write nothing, and an id that is made and then rolled back with the
    request is a different id on the next one, which is the one thing it must
    never be.
    """
    row = db.get(Setting, EPOCH_KEY)
    if row is None or not row.value:
        new_epoch(db)
        db.commit()
        row = db.get(Setting, EPOCH_KEY)
    _EPOCH["value"] = row.value
    return row.value


def known_epoch() -> Optional[str]:
    """The id as this process last saw it, without asking the database.

    None until something has asked. Startup asks, so in a running service
    that is never what a caller sees.
    """
    return _EPOCH["value"]


def public_view(db: Session):
    """Everything the Setup screen needs, with secrets masked."""
    out = []
    for key, (default, is_secret, label, help_text) in SCHEMA.items():
        raw = get(db, key)
        out.append({
            "key": key,
            "label": label,
            "help": help_text,
            "secret": is_secret,
            "value": MASK if (is_secret and raw) else ("" if is_secret else raw),
            "configured": bool(raw),
            # Whether this survives the next deploy. On the free plan a value
            # typed here lives on a disk that is wiped on every push, and the
            # first symptom of losing it is a call that stops being placed
            # without anything on screen changing.
            "source": source(db, key),
        })
    return out


def readiness(db: Session) -> Dict[str, object]:
    """What can actually be done right now, and what is missing to do more.

    The Setup screen shows this verbatim, so it has to be honest: half-configured
    telephony that silently does nothing is worse than telephony that says why.
    """
    provider = get(db, "telephony_provider")
    checks = []

    if provider == SIMULATOR:
        checks.append({"name": "Simulator", "ok": True,
                       "detail": "Every flow runs on screen. No credentials needed."})
        return {"provider": provider, "can_call": True, "can_sms": True,
                "live": False, "checks": checks}

    api_key = get(db, "at_api_key")
    username = get(db, "at_username")
    voice_number = get(db, "at_voice_number")
    base_url = get(db, "public_base_url")
    test_phone = get(db, "test_phone")

    environment = get(db, "at_environment")

    checks.append({"name": "API key", "ok": bool(api_key),
                   "detail": "Set" if api_key else "Missing — nothing will send"})

    # Filled is not the same as coherent, and this panel was only ever checking
    # filled. "sandbox" is the literal username of the sandbox environment and
    # cannot authenticate against the live host, so this pairing is a certain
    # 401 -- and it showed as five green ticks, which sends someone hunting a
    # network fault for an hour. It costs nothing to know: no call has to be
    # placed to see that these two disagree.
    sandbox_name = (username or "").strip().lower() == "sandbox"
    mismatched = bool(username) and (
        (environment == "live" and sandbox_name)
        or (environment == "sandbox" and not sandbox_name))
    if mismatched and environment == "live":
        detail = ("'sandbox' is the sandbox environment's own username and "
                  "cannot sign in to live. Use your live app's username, or "
                  "set the environment back to sandbox.")
    elif mismatched:
        detail = ("In sandbox the username must be the word 'sandbox'. Set it "
                  "to that, or switch the environment to live.")
    else:
        detail = username or "Missing"
    checks.append({"name": "Username", "ok": bool(username) and not mismatched,
                   "detail": detail})

    # A voice number is one Africa's Talking issued to you; the platform calls
    # out FROM it. Someone's own mobile in this field is the commonest way to
    # fill it in wrongly, because it is the number they are holding -- but that
    # is the handset the test should ring, which is the field below.
    own_handset = bool(voice_number) and voice_number == test_phone
    checks.append({
        "name": "Voice number",
        "ok": bool(voice_number) and not own_handset,
        "detail": ("This is the same number as the test phone. A voice number "
                   "is one Africa's Talking issued for calling out FROM; your "
                   "own handset goes in Test phone, which is what gets rung."
                   if own_handset
                   else voice_number
                   or "Missing — outbound calls cannot be placed")})
    checks.append({
        "name": "Public callback URL", "ok": bool(base_url),
        "detail": base_url or
        "Missing — a call will connect and then go silent, because Africa's "
        "Talking has nowhere to ask what to play"})
    # Not a blocker for placing calls, so it does not touch can_call -- but a
    # live deployment without it answers anyone who posts to the webhooks.
    webhook_secret = bool(os.getenv("WEBHOOK_TOKEN", "").strip())
    checks.append({
        "name": "Webhook token", "ok": webhook_secret,
        "detail": "Set. Callback URLs given to Africa's Talking carry it."
        if webhook_secret else
        "Not set — anyone can post keypresses and USSD requests to this "
        "service. Set WEBHOOK_TOKEN and add ?token=<value> to the callback "
        "URLs in the Africa's Talking dashboard."})
    checks.append({"name": "Test phone", "ok": bool(test_phone),
                   "detail": test_phone or "Missing — set one to try a real call"})

    # A credential pair that cannot authenticate is not "can". Reporting True
    # here is what puts a green tick above a button that returns 401.
    can_sms = bool(api_key and username) and not mismatched
    can_call = (bool(api_key and username and voice_number and base_url)
                and not mismatched and not own_handset)
    return {"provider": provider, "can_call": can_call, "can_sms": can_sms,
            "live": get(db, "at_environment") == "live", "checks": checks}
