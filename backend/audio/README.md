# Recorded prompts

Files here are served publicly at `/audio/<language>/<key>.wav` so that Africa's
Talking can fetch them during a call. Anything missing falls back to spoken
English, so the flow is always testable before the recordings exist.

Keys come from `app/prompts.py`. The set needed for one complete language:

    greet_consent  danger_bleeding  danger_severe_headache  danger_convulsions
    danger_fever   danger_reduced_fetal_movement  birth_plan  closing
    reschedule     weeks_1 … weeks_8  nurse_connecting  nurse_unavailable
    driver_request driver_accepted  driver_declined
    diet_<group>   for each food group in the instrument

Record at 16 kHz mono. Telephony is narrowband, so judge them on a real call,
not on laptop speakers.

## What does not belong here

Clips a model made -- by the "Generate speech" job, the demo stage or its
warm-up -- are written to `_machine/<language>/<key>.wav`, never beside the
recordings. A clip found in a language folder by a database with no record of
it is adopted as one that shipped: trusted, and played on real calls. That is
right for a recording and wrong for a synthesised clip nobody has reviewed.

`_machine/` is ignored by git and is not served by the public mount. A clip in
it reaches a real call only once a worker has reviewed its wording on the Voice
screen; that review lives in the database, so a clip that outlives its database
goes back to waiting for one. `AUDIO_MACHINE_DIR` moves the folder, for a disk
that outlives a deploy.

Dagbani first and complete; the other three follow.
