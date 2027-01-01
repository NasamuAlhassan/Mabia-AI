"""Run the real-speech check on Kaggle, so no audio comes to a laptop.

eval_real_speech.py fetches clips of people speaking and sends each one to
the language service. On a slow or metered connection that is the costly
part. This file is a Kaggle script that does the same run on Kaggle's
machine: it takes this repository at one commit, runs eval_real_speech.py
there, and leaves only text behind.

What comes back is four small files: the three result files that belong in
docs/evaluation/, and run-info.json, which says which commit ran, when, and
how many clips were fetched. The audio stays in a temporary folder on
Kaggle's machine and is not saved with the output.

How to run it, with the Kaggle command line tool signed in:

    mkdir job && cp backend/scripts/kaggle_real_speech.py job/run.py
    cd job && kaggle kernels init
    # In kernel-metadata.json set a title and the matching id, and:
    #   "code_file": "run.py", "language": "python", "kernel_type": "script",
    #   "is_private": "true", "enable_internet": "true"
    kaggle kernels push
    kaggle kernels status <you>/<the id>        # until it says COMPLETE
    kaggle kernels output <you>/<the id> -p results

Then copy the three recogniser-real-speech files from results/ into
docs/evaluation/. Internet has to be on for the notebook, which Kaggle
allows once the account's phone number is verified. No GPU is needed: the
recogniser runs in the language service, not here.

The run continues from the results file already in the repository, so a
clip that was heard before is not fetched or heard again.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = "https://github.com/NasamuAlhassan/Mabia-AI.git"
# A branch, or a full commit to repeat a page exactly. The commit that ran
# is written to run-info.json either way.
REF = "main"
SERVICE = "https://princealhassannasamu-tekyerema-lang.hf.space"
LANGUAGES = "dagbani"
CLIPS, SPREAD, MAX_CALLS = 100, 10, 400

OUT = Path("/kaggle/working")
RESULTS = ["recogniser-real-speech.calls.jsonl", "recogniser-real-speech.json",
           "recogniser-real-speech.md"]


def sh(args, **kw):
    print("$", " ".join(str(a) for a in args), flush=True)
    return subprocess.run([str(a) for a in args], check=True, **kw)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def main() -> int:
    started = _now()
    temp = Path(tempfile.mkdtemp(prefix="speech-check-"))
    src = temp / "src"
    src.mkdir()

    sh(["git", "init", "-q", src])
    sh(["git", "-C", src, "remote", "add", "origin", REPO])
    sh(["git", "-C", src, "fetch", "-q", "--depth", "1", "origin", REF])
    sh(["git", "-C", src, "checkout", "-q", "FETCH_HEAD"])
    commit = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                            capture_output=True, text=True).stdout.strip()
    print("commit", commit, flush=True)

    # The corpus viewer serves MP3 and the recogniser reads WAV.
    if not shutil.which("ffmpeg"):
        sh(["apt-get", "install", "-y", "-qq", "ffmpeg"])
    try:
        import httpx  # noqa: F401
    except ImportError:
        sh([sys.executable, "-m", "pip", "install", "-q", "httpx==0.28.1"])

    clips = temp / "clips"
    env = dict(os.environ, TEKYEREMA_URL=SERVICE, PYTHONUNBUFFERED="1")
    code = subprocess.run(
        [sys.executable, "scripts/eval_real_speech.py",
         "--languages", LANGUAGES, "--clips", str(CLIPS),
         "--spread", str(SPREAD), "--max-calls", str(MAX_CALLS),
         "--audio-cache", str(clips), "--ran-on", "Kaggle"],
        cwd=str(src / "backend"), env=env).returncode
    print("eval_real_speech.py ended with", code, flush=True)

    kept = []
    for name in RESULTS:
        made = src / "docs" / "evaluation" / name
        if made.is_file():
            shutil.copyfile(made, OUT / name)
            kept.append(name)
    audio = list(clips.rglob("*.wav")) if clips.is_dir() else []
    (OUT / "run-info.json").write_text(json.dumps({
        "started": started, "finished": _now(),
        "repository": REPO, "ref": REF, "commit": commit,
        "service": SERVICE, "languages": LANGUAGES,
        "clips_asked": CLIPS, "runs_through_the_split": SPREAD,
        "max_calls": MAX_CALLS, "script_exit_code": code,
        "results": kept,
        "audio_clips_fetched": len(audio),
        "audio_megabytes_as_wav": round(
            sum(p.stat().st_size for p in audio) / 1e6, 1),
        "audio_saved_with_output": False,
        "python": platform.python_version(),
    }, indent=1) + "\n", encoding="utf-8")
    shutil.rmtree(temp, ignore_errors=True)
    # A run that stopped early still has results worth keeping, so the
    # notebook itself ends cleanly; how the script ended is printed above
    # and written to run-info.json.
    return 0


if __name__ == "__main__":
    sys.exit(main())
