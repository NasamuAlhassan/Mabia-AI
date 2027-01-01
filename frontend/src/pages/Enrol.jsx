import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { isOffline, post } from '../api'
import { outbox, uuid7 } from '../db'
import CareCircle from '../components/CareCircle'
import { BackLink } from '../App'
import * as I from '../components/Icons'
import { CALLS_SOUND, LANGUAGES } from '../lib/languages'
import { REGIONS } from '../lib/regions'

// Enrolment happens in a compound, standing up, often with no signal.
//
// The id is made here on the device, because the server de-duplicates on it
// and a retry must enrol one woman rather than two. Consent is one step with
// one answer: the server records the same three permissions for everyone it
// enrols, so the screen reads all three out and asks once. "Enrol another"
// keeps the community and language, because she enrols several women in one
// compound.

const TABOOS = [
  ['eggs', 'Eggs'], ['goat', 'Goat meat'], ['guinea_fowl', 'Guinea fowl'],
  ['fresh_fish', 'Fresh fish'], ['milk_fresh', 'Fresh milk'],
]

const STEPS = ['Who she is', 'Where she is', 'Her household', 'Consent']

// Community and region start empty, so a wrong answer is never already filled in.
const BLANK = {
  name: '', phone: '', secondary_name: '', secondary_phone: '',
  language: 'dagbani', community: '', region: '', edd: '',
  minutes_to_facility: '', road_condition: 'fair', affordability: 'low',
}

// However she writes it: 024 000 0001, 024-000-0001, +233 24 000 0001.
const looksLikePhone = (value) => /^\+?\d{9,15}$/.test(value.replace(/[\s()\-.]/g, ''))
const PHONE_HINT = 'A phone number like 024 000 0001.'

export default function Enrol() {
  const navigate = useNavigate()
  const [step, setStep] = useState(0)
  const [f, setF] = useState(BLANK)
  const [taboos, setTaboos] = useState([])
  const [agreed, setAgreed] = useState(false)
  const [flash, setFlash] = useState(null)
  const [busy, setBusy] = useState(false)
  const [errors, setErrors] = useState({})

  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  // Each step checks only the fields it shows, so an error is never on a
  // field that is not on screen.
  function validate(forStep) {
    const next = {}
    if (forStep === 0) {
      if (!f.name.trim()) next.name = 'Her name is needed.'
      if (!looksLikePhone(f.phone)) next.phone = PHONE_HINT
    }
    if (forStep === 1) {
      if (!f.community.trim()) next.community = 'Which community?'
      if (!REGIONS.includes(f.region)) next.region = 'Which region?'
      const minutes = f.minutes_to_facility.trim()
      if (minutes && !(/^\d+$/.test(minutes) && Number(minutes) <= 1440)) {
        next.minutes_to_facility = 'A number of minutes, like 45.'
      }
    }
    if (forStep === 2) {
      if (f.secondary_phone.trim() && !looksLikePhone(f.secondary_phone)) {
        next.secondary_phone = PHONE_HINT
      }
    }
    setErrors(next)
    return Object.keys(next).length === 0
  }

  async function submit() {
    if (!agreed) return
    // Stop on the first step with a problem, so the error is shown where it
    // belongs.
    for (const s of [0, 1, 2]) {
      if (!validate(s)) { setStep(s); return }
    }
    setBusy(true); setFlash(null)
    const event_id = uuid7()
    const body = {
      ...f, taboos, consent: agreed, event_id,
      edd: f.edd || null,
      minutes_to_facility: f.minutes_to_facility.trim()
        ? parseInt(f.minutes_to_facility, 10) : null,
    }
    try {
      const created = await post('/api/patients', body)
      setFlash({ ok: true, id: created.id, name: created.name })
      setStep(4)
    } catch (err) {
      if (isOffline(err)) {
        await outbox.add({
          event_id, event_type: 'enrolment', payload: body,
          occurred_at: new Date().toISOString(),
        })
        setFlash({ queued: true, name: f.name })
        setStep(4)
      } else {
        const said = typeof err.message === 'string' && !err.message.startsWith('[object')
        setFlash({
          bad: true,
          text: said ? err.message
            : 'The server did not accept this. Check each step and try again.',
        })
      }
    } finally { setBusy(false) }
  }

  function another() {
    // Keep where we are and who we speak to; clear the person.
    setF({ ...BLANK, community: f.community, region: f.region,
           language: f.language, road_condition: f.road_condition,
           minutes_to_facility: f.minutes_to_facility })
    setTaboos([]); setAgreed(false)
    setFlash(null); setErrors({}); setStep(0)
  }

  // What a field needs to point at its own error message.
  const invalid = (key) => (errors[key]
    ? { 'aria-invalid': true, 'aria-describedby': `err-${key}` } : {})
  const problem = (key) => errors[key]
    && <div className="error" id={`err-${key}`}>{errors[key]}</div>

  if (step === 4) {
    return (
      <div className="wizard">
        <h1 className="title">{flash?.queued ? 'Saved on this phone' : 'Enrolled'}</h1>
        <p className="lede">
          <strong>{flash?.name}</strong>{' '}
          {flash?.queued
            ? 'will be enrolled when you have signal. Nothing more is needed from you.'
            : f.edd
              ? 'is enrolled, and her eight antenatal contacts are scheduled.'
              : 'is enrolled. She has no schedule yet, because no delivery date was given.'}
        </p>

        {/* Asked here, while the worker is still with the family. */}
        {flash?.id && !flash?.queued && (
          <section className="card" aria-labelledby="enrol-circle">
            <div className="card-head">
              <I.People size={16} />
              <h2 id="enrol-circle">Her care circle</h2>
            </div>
            <div className="card-body">
              <p className="muted">Ask now, while you are with the family.</p>
              <CareCircle patientId={flash.id} />
            </div>
          </section>
        )}

        <div className="stack wizard-done">
          <button className="primary wide" onClick={another}>
            Enrol another{f.community ? ` in ${f.community}` : ''}
          </button>
          {flash?.id && (
            <button className="wide" onClick={() => navigate(`/patients/${flash.id}`)}>
              Open her record
            </button>
          )}
          <button className="quiet wide" onClick={() => navigate('/dashboard')}>
            Back to the dashboard
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="wizard">
      <BackLink to="/visits" label="Back to Visits" />
      <div className="eyebrow">Enrol a household</div>
      <h1 className="title">{STEPS[step]}</h1>

      <ol className="stepper" aria-label={`Step ${step + 1} of ${STEPS.length}`}>
        {STEPS.map((name, i) => (
          <li key={name} className={i < step ? 'done' : i === step ? 'now' : ''}
              aria-current={i === step ? 'step' : undefined}>
            <span className="stepper-dot">{i < step ? <I.Check size={13} /> : i + 1}</span>
            <span className="stepper-name">{name}</span>
          </li>
        ))}
      </ol>

      {flash?.bad && <div className="notice bad mb-2" role="alert">{flash.text}</div>}

      <div className="card">
        {step === 0 && (
          <>
            <div className="field">
              <label htmlFor="n">Her name</label>
              <input id="n" value={f.name} onChange={set('name')}
                     autoComplete="off" {...invalid('name')} />
              {problem('name')}
            </div>
            <div className="field">
              <label htmlFor="p">Her phone</label>
              <input id="p" type="tel" inputMode="tel" value={f.phone} onChange={set('phone')}
                     autoComplete="off" placeholder="024 000 0001" {...invalid('phone')} />
              {problem('phone')}
            </div>
            <div className="field">
              <label htmlFor="lang">Language she speaks</label>
              <select id="lang" value={f.language} onChange={set('language')}>
                {LANGUAGES.map(({ key, label }) =>
                  <option key={key} value={key}>{label}</option>)}
              </select>
              <div className="help">{CALLS_SOUND[f.language] || 'Her calls will be in this language.'}</div>
            </div>
            <div className="field">
              <label htmlFor="e">Expected delivery date, if known</label>
              <input id="e" type="date" value={f.edd} onChange={set('edd')} />
              <div className="help">
                Her eight antenatal contacts are scheduled from this date.
                Without it she gets no calls.
              </div>
            </div>
          </>
        )}

        {step === 1 && (
          <>
            <div className="field">
              <label htmlFor="c">Community</label>
              <input id="c" value={f.community} onChange={set('community')}
                     {...invalid('community')} />
              {problem('community')}
              <div className="help">Drivers are matched by community.</div>
            </div>
            <div className="field">
              <label htmlFor="r">Region</label>
              <select id="r" value={f.region} onChange={set('region')}
                      {...invalid('region')}>
                <option value="" disabled>Choose a region</option>
                {REGIONS.map(x => <option key={x} value={x}>{x}</option>)}
              </select>
              {problem('region')}
              <div className="help">Food advice depends on the region and the season.</div>
            </div>
            <div className="field">
              <label htmlFor="mins">Minutes to the health centre</label>
              <input id="mins" inputMode="numeric" value={f.minutes_to_facility}
                     onChange={set('minutes_to_facility')} placeholder="45"
                     {...invalid('minutes_to_facility')} />
              {problem('minutes_to_facility')}
              <div className="help">
                By the way she would usually travel. Women far from care are
                followed up sooner.
              </div>
            </div>
            <div className="field">
              <label htmlFor="road">The road</label>
              <select id="road" value={f.road_condition} onChange={set('road_condition')}>
                <option value="good">Good, passable all year</option>
                <option value="fair">Fair</option>
                <option value="poor">Poor, hard in the rains</option>
              </select>
            </div>
          </>
        )}

        {step === 2 && (
          <>
            <div className="field">
              <label htmlFor="sn">Second contact’s name</label>
              <input id="sn" value={f.secondary_name} onChange={set('secondary_name')}
                     autoComplete="off" />
              <div className="help">Someone she trusts, who may be called about her pregnancy.</div>
            </div>
            <div className="field">
              <label htmlFor="s">Second contact’s phone</label>
              <input id="s" type="tel" inputMode="tel" value={f.secondary_phone}
                     onChange={set('secondary_phone')} autoComplete="off"
                     {...invalid('secondary_phone')} />
              {problem('secondary_phone')}
              <div className="help">Called if she cannot be reached.</div>
            </div>
            <div className="field">
              <label htmlFor="a">What the household can afford</label>
              <select id="a" value={f.affordability} onChange={set('affordability')}>
                <option value="low">Little to spare: free and cheap foods</option>
                <option value="medium">Can sometimes buy eggs, fish or milk</option>
              </select>
              <div className="help">Food advice is kept to what she can afford.</div>
            </div>
            <fieldset className="field choice">
              <legend>Foods she will not eat</legend>
              <div className="chips">
                {TABOOS.map(([k, l]) => (
                  <button type="button" key={k} className="chip"
                          aria-pressed={taboos.includes(k)}
                          onClick={() => setTaboos(t =>
                            t.includes(k) ? t.filter(x => x !== k) : [...t, k])}>
                    {l}
                  </button>
                ))}
              </div>
              <div className="help">She is offered another food from the same group.</div>
            </fieldset>
          </>
        )}

        {step === 3 && (
          <div className="consent">
            <p className="t-headline">Read this to her</p>
            <ul>
              <li>We will call her phone on a schedule about her pregnancy.</li>
              <li>We will keep a record of her health information.</li>
              <li>We may call her second contact if we cannot reach her.</li>
            </ul>
            <label className="check">
              <input type="checkbox" checked={agreed}
                     onChange={e => setAgreed(e.target.checked)} />
              She has heard this and agrees
            </label>
            {!agreed && (
              <p className="help">She cannot be enrolled until she agrees.</p>
            )}
          </div>
        )}
      </div>

      <div className="row wizard-actions">
        {step > 0 && (
          <button type="button" className="quiet" onClick={() => setStep(s => s - 1)}>
            <I.ChevronLeft /> Back
          </button>
        )}
        <span className="spacer" />
        {step < 3 ? (
          <button type="button" className="primary" onClick={() => {
            if (!validate(step)) return
            setStep(s => s + 1)
          }}>Next</button>
        ) : (
          <button type="button" className="primary" onClick={submit}
                  disabled={!agreed || busy} aria-busy={busy || undefined}>
            {busy ? <span className="spin" /> : `Enrol ${f.name.trim() || 'her'}`}
          </button>
        )}
      </div>
    </div>
  )
}
