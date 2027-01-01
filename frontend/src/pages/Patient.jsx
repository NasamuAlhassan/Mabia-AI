import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { isOffline, post } from '../api'
import { BackLink } from '../App'
import { outbox } from '../db'
import CriticalAction, { ConfirmEmergency } from '../lib/CriticalAction'
import CareCircle from '../components/CareCircle'
import { initialsOf, lastContact } from '../components/PatientCard'
import Spine from '../components/Spine'
import { useData, ago, Failed, Skeleton } from '../lib/data'
import { LANGUAGES } from '../lib/languages'
import { serverTime } from '../lib/time'
import { RISK, Stale, emergencyState, inWords, reasonLabel } from '../lib/care'
import { display as phone } from '../phone'
import * as I from '../components/Icons'
import VoiceNote from '../components/VoiceNote'

// One woman's record, in the order a worker needs it: who she is and whether
// anything is urgent, then what can be done, then what has happened.

// Three states per sign, not two. A sign the worker did not ask about is "not
// asked", which is a different fact from "asked, and she said no". Only what
// was tapped is sent.
const SIGNS = [
  ['bleeding', 'Bleeding'],
  ['severe_headache', 'Bad headache or blurred vision'],
  ['convulsions', 'Convulsions'],
  ['fever', 'Fever'],
  ['reduced_fetal_movement', 'Baby moving less'],
  ['swelling', 'Swollen face or hands'],
  ['severe_abdominal_pain', 'Severe stomach pain'],
]

const ROAD = { good: 'Good road', fair: 'Fair road', poor: 'Poor road' }

const OUTCOMES = [
  ['care_received', 'She reached care'],
  ['not_reached', 'She did not reach the facility'],
  ['refused', 'The family declined'],
  ['other', 'Something else'],
]
const OUTCOME_WORD = { ...Object.fromEntries(OUTCOMES), cancelled: 'Dismissed as a mistake' }

const NO_CONNECTION = 'No connection, so this was not saved. Try again when you have signal.'

const DATE = { day: 'numeric', month: 'short', year: 'numeric' }
// A bare date is a calendar day, so it is read as local. A timestamp is the
// server's clock, which is UTC.
const day = (iso) => new Date(String(iso).length === 10 ? `${iso}T00:00:00` : serverTime(iso))
  .toLocaleDateString(undefined, DATE)
function dayAndTime(iso) {
  const at = serverTime(iso)
  return Number.isNaN(at) ? ''
    : new Date(at).toLocaleString(undefined, { ...DATE, hour: '2-digit', minute: '2-digit' })
}

export default function Patient() {
  const { id } = useParams()
  const { data: p, error, loading, reload } = useData(`/api/patients/${id}`)
  const [mode, setMode] = useState('read')
  const [note, setNote] = useState('')

  if (loading && !p) return <Skeleton rows={4} />
  if (!p) return <><BackLink /><Failed error={error} onRetry={() => reload()} /></>

  const refresh = () => reload({ quiet: true })
  // The form replaces the record on the same address, so start it at the top.
  const show = (next) => { setMode(next); window.scrollTo(0, 0) }

  if (mode === 'visit') {
    return (
      <VisitFlow patient={p} startingNote={note}
                 onDone={() => { show('read'); setNote(''); refresh() }}
                 onCancel={() => show('read')} />
    )
  }

  const open = (p.emergencies || []).find(
    e => !['closed', 'cancelled'].includes(e.status))
  const level = p.risk_level in RISK ? p.risk_level : null
  const reasons = p.reason_codes || []
  const language = LANGUAGES.find(l => l.key === p.language)?.label || inWords(p.language)

  return (
    <>
      <BackLink />

      <div className="person-head">
        <span className="avatar" aria-hidden="true">{initialsOf(p.name)}</span>
        <div className="grow">
          <div className="row wrap">
            <h1>{p.name}</h1>
            <span className={`pill ${level ? RISK[level].pill : ''}`}>
              {level ? RISK[level].word : 'Risk not assessed'}
            </span>
          </div>
          <div className="meta">
            {[p.community,
              p.weeks_pregnant != null && `${p.weeks_pregnant} weeks pregnant`]
              .filter(Boolean).join(' · ')}
          </div>
        </div>
      </div>

      <div className="person-acts">
        <button className="primary" onClick={() => show('visit')}>
          <I.Note size={16} /> Record a visit
        </button>
        {p.phone && (
          <a className="btn" href={`tel:${p.phone}`}>
            <I.Phone size={16} /> Call her
          </a>
        )}
        <Link className="btn" to="/visits/facility">
          <I.Clinic size={16} /> Facility board
        </Link>
      </div>

      {error && <Stale onRetry={reload} />}

      <div className="grid record-grid">
        {/* Whether anything is urgent, and why. */}
        <div className="record-col">
          {open && <Emergency emergency={open} community={p.community} onDone={refresh} />}

          <section className="card" aria-labelledby="pt-concerns"
                   data-edge={level === 'red' ? 'red' : level === 'amber' ? 'amber' : undefined}>
            <div className="card-head">
              <I.Info size={16} />
              <h2 id="pt-concerns">Concerns</h2>
            </div>
            <div className="card-body">
              {reasons.length > 0 ? (
                <ul className="concerns">
                  {reasons.map(r => <li key={r}>{reasonLabel(r)}</li>)}
                </ul>
              ) : (
                <p className="muted mb-0">Nothing reported needs a visit.</p>
              )}
            </div>
          </section>

          <section className="card" aria-labelledby="pt-nutrition">
            <div className="card-head">
              <I.Chart size={16} />
              <h2 id="pt-nutrition">Nutrition</h2>
            </div>
            <div className="card-body rows">
              <div className="summary-row">
                <span className="k">Arm measurement (MUAC)</span><span className="spacer" />
                <span className="v">
                  {p.muac_mother != null ? `${p.muac_mother} cm` : 'Not measured'}
                </span>
              </div>
              {p.muac_child != null && (
                <div className="summary-row">
                  <span className="k">Child’s arm measurement</span><span className="spacer" />
                  <span className="v">{p.muac_child} cm</span>
                </div>
              )}
              <div className="summary-row">
                <span className="k">Food groups eaten in a day</span><span className="spacer" />
                <span className="v">
                  {p.mdd_score != null
                    ? `${p.mdd_score} of ${p.mdd_instrument === 'mdd_child' ? 8 : 10}`
                    : 'Not asked'}
                </span>
              </div>
              <div className="summary-row">
                <span className="k">Iron and folic acid tablets</span><span className="spacer" />
                <span className="v">
                  {p.ifa_adherent === true ? 'Taking'
                    : p.ifa_adherent === false ? 'Not taking' : 'Not asked'}
                </span>
              </div>
            </div>
          </section>
        </div>

        {/* Who to reach, and what she is due. */}
        <div className="record-col">
          <section className="card" aria-labelledby="pt-circle">
            <div className="card-head">
              <I.People size={16} />
              <h2 id="pt-circle">Care circle</h2>
            </div>
            <div className="card-body"><CareCircle patientId={p.id} /></div>
          </section>

          <section className="card" aria-labelledby="pt-contacts">
            <div className="card-head">
              <I.Calendar size={16} />
              <h2 id="pt-contacts">Antenatal contacts</h2>
            </div>
            <div className="card-body">
              <Spine patientId={p.id} weeks={p.weeks_pregnant} />
            </div>
          </section>
        </div>

        {/* The facts about her, and a note to carry into the next visit. */}
        <div className="record-col last">
          <section className="card" aria-labelledby="pt-about">
            <div className="card-head">
              <I.Note size={16} />
              <h2 id="pt-about">About her</h2>
            </div>
            <div className="card-body rows">
              <div className="factrow">
                <I.Phone /><span className="k">Phone</span>
                <span className="spacer" />
                <span className="v">
                  {p.phone
                    ? <a className="callnum" href={`tel:${p.phone}`}>{phone(p.phone)}</a>
                    : 'Not recorded'}
                </span>
              </div>
              <div className="factrow">
                <I.Globe /><span className="k">Language</span>
                <span className="spacer" />
                <span className="v">{language || 'Not recorded'}</span>
              </div>
              <div className="factrow">
                <I.Calendar size={16} /><span className="k">Expected delivery</span>
                <span className="spacer" />
                <span className="v">{p.edd ? day(p.edd) : 'Not recorded'}</span>
              </div>
              <div className="factrow">
                <I.Pin /><span className="k">From care</span>
                <span className="spacer" />
                <span className="v">
                  {p.minutes_to_facility != null ? `${p.minutes_to_facility} min` : 'Not recorded'}
                  {ROAD[p.road_condition] && <small>{ROAD[p.road_condition]}</small>}
                </span>
              </div>
              <div className="factrow">
                <I.Card /><span className="k">Household budget</span>
                <span className="spacer" />
                <span className="v">{inWords(p.affordability || 'low')}</span>
              </div>
              <div className="factrow">
                <I.Clock /><span className="k">Last contact</span>
                <span className="spacer" />
                <span className="v">{lastContact(p.last_contact_at)}</span>
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <I.Message size={16} />
              <label htmlFor="pt-note">Note for the next visit</label>
            </div>
            <div className="card-body stack">
              <textarea id="pt-note" rows={3} value={note}
                        onChange={e => setNote(e.target.value)} />
              <button className="wide" disabled={!note.trim()}
                      onClick={() => show('visit')}>
                Record a visit with this note
              </button>
              <div className="help">It is saved when you save the visit.</div>
            </div>
          </section>
        </div>
      </div>

      {(p.voice_reports || []).length > 0 && <VoiceMessages reports={p.voice_reports} />}

      <History events={p.events || []} />
    </>
  )
}


/* ── An open emergency ──────────────────────────────────────────────── */

function Emergency({ emergency, community, onDone }) {
  const pending = emergency.status === 'pending_validation'

  return (
    <section className="card" aria-labelledby="pt-emergency">
      <div className="card-head alarm">
        <I.Warning size={16} />
        <h2 id="pt-emergency">Open emergency</h2>
        <span className="spacer" />
        <span className="meta">Raised {ago(emergency.created_at)}</span>
      </div>
      <div className="card-body emergency-body">
        {emergency.voice && <VoiceNote voice={emergency.voice} />}
        {emergency.alert_failed && (
          <div className="notice bad">
            A text message about this emergency was not delivered.
            {emergency.alert_error ? ` ${emergency.alert_error}` : ''}{' '}
            Check who needs to be told, and phone them.
          </div>
        )}

        {pending ? (
          <>
            <p>Nothing has been sent yet. Confirming texts her family and calls a driver.</p>
            <ConfirmEmergency id={emergency.id} onDone={onDone} />
            <CancelEmergency id={emergency.id} onDone={onDone} />
          </>
        ) : (
          <>
            <p>
              <strong>{emergencyState(emergency.status)}.</strong>{' '}
              It stays open until you record what happened.
            </p>
            <Cascade emergency={emergency} community={community} onDone={onDone} />
            <Outcome id={emergency.id} onDone={onDone} />
          </>
        )}
      </div>
    </section>
  )
}

// A way out for a key pressed by mistake that does not involve confirming it,
// because confirming texts her family and rings a driver.
function CancelEmergency({ id, onDone }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')

  if (!open) {
    return (
      <button type="button" className="quiet small" onClick={() => setOpen(true)}>
        This is not an emergency
      </button>
    )
  }
  return (
    <div className="dismiss">
      <div className="field">
        <label htmlFor="cancel-why">Why is this not an emergency?</label>
        <input id="cancel-why" value={reason} autoFocus
               onChange={e => setReason(e.target.value)} />
        <div className="help">For example, a key pressed by mistake.</div>
      </div>
      <div className="pair">
        <CriticalAction path={`/api/emergencies/${id}/cancel`}
                        body={{ reason }}
                        label="Dismiss this emergency"
                        busyLabel="Dismissing…" doneLabel="Dismissed"
                        holdMs={500} onDone={onDone} />
        <button type="button" onClick={() => setOpen(false)}>Keep it open</button>
      </div>
    </div>
  )
}


/* The drivers, while they are being called.
 *
 * The question the worker is asking is whether somebody is coming and, if not,
 * whether to start arranging a vehicle herself. The answer is the end of this
 * list: who is still to be tried, or that nobody is. */

const DISPATCH_WORD = {
  offered: 'Ringing now',
  accepted: 'On the way',
  declined: 'Cannot come',
  no_answer: 'No answer',
  cancelled: 'Stood down',
}

function Cascade({ emergency, onDone, community }) {
  // Absent and empty are different facts, and only one is safe to announce. A
  // copy of this record saved on the phone before these fields existed carries
  // neither, and reading that as "nobody is registered" would send a worker
  // off to find a car while a driver was already on the way.
  const known = Array.isArray(emergency.dispatches)
             && Array.isArray(emergency.queue_remaining)
  if (!known) return null

  const tried = emergency.dispatches
  const remaining = emergency.queue_remaining
  const accepted = tried.find(d => d.status === 'accepted')
  const exhausted = tried.length > 0 && !accepted && remaining.length === 0

  if (tried.length === 0 && remaining.length === 0) {
    return (
      <div className="notice bad" role="alert">
        <strong>No driver is registered for {community || 'her community'}.</strong>{' '}
        Nobody can be called. Arrange a vehicle yourself now.
      </div>
    )
  }

  return (
    <div>
      <h3 className="minor-head">Drivers</h3>

      <ol className="cascade">
        {tried.map(d => (
          <li key={d.id} className={`cascade__step ${d.status}`}>
            <span className="cascade__who">
              {d.driver?.name || 'Driver'}
              <small>
                {[d.driver?.vehicle && inWords(d.driver.vehicle), d.driver?.community]
                  .filter(Boolean).join(' · ')}
                {d.driver?.phone && <> · <a href={`tel:${d.driver.phone}`}>
                  {phone(d.driver.phone)}</a></>}
              </small>
            </span>
            <span className="cascade__state">
              {DISPATCH_WORD[d.status] || inWords(d.status)}
              <small>{ago(d.responded_at || d.offered_at)}</small>
            </span>
          </li>
        ))}

        {/* Not yet rung, and still part of the same list: the queue has not
            stopped. */}
        {!accepted && remaining.map(d => (
          <li key={d.id} className="cascade__step waiting">
            <span className="cascade__who">
              {d.name}
              <small>{[d.vehicle && inWords(d.vehicle), d.community].filter(Boolean).join(' · ')}</small>
            </span>
            <span className="cascade__state">Not tried yet</span>
          </li>
        ))}
      </ol>

      {accepted && <Whereabouts dispatch={accepted} onDone={onDone} />}

      {exhausted && (
        <div className="notice bad" role="alert">
          <strong>Every driver has been tried and none can come.</strong>{' '}
          Nothing more will happen on its own. Arrange a vehicle yourself.
        </div>
      )}
    </div>
  )
}

// What the driver said on the phone, written down. No handset is tracked, and
// the screen must not suggest one is.
function Whereabouts({ dispatch, onDone }) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')

  async function report(e) {
    e.preventDefault()
    if (!note.trim()) return
    setBusy(true); setProblem('')
    try {
      await post(`/api/drivers/dispatches/${dispatch.id}/location`,
                 { note: note.trim() })
      setNote('')
      onDone()
    } catch (err) {
      setProblem(isOffline(err) ? NO_CONNECTION : err.message)
    } finally { setBusy(false) }
  }

  return (
    <form className="whereabouts" onSubmit={report}>
      <p className="meta">
        {dispatch.location_note
          ? <>Last reported <strong>{dispatch.location_note}</strong>, {ago(dispatch.location_at)}.</>
          : 'Nobody has asked the driver where they are yet.'}
      </p>
      <div className="field">
        <label htmlFor="driver-where">Where the driver says they are</label>
        <div className="row">
          <input id="driver-where" value={note} maxLength={200}
                 onChange={e => setNote(e.target.value)} />
          <button className="nowrap" disabled={busy || !note.trim()}>
            {busy ? <span className="spin" /> : 'Save'}
          </button>
        </div>
        <div className="help">From a phone call. The driver’s phone is not tracked.</div>
        {problem && <div className="error" role="alert">{problem}</div>}
      </div>
    </form>
  )
}

function Outcome({ id, onDone }) {
  const [outcome, setOutcome] = useState('care_received')
  const [note, setNote] = useState('')
  return (
    <div className="outcome">
      <h3 className="minor-head">When it is over</h3>
      <div className="field">
        <label htmlFor="outcome">What happened?</label>
        <select id="outcome" value={outcome}
                onChange={e => setOutcome(e.target.value)}>
          {OUTCOMES.map(([value, label]) =>
            <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
      <div className="field">
        <label htmlFor="outcome-note">Anything to add</label>
        <input id="outcome-note" value={note}
               onChange={e => setNote(e.target.value)} />
      </div>
      <CriticalAction path={`/api/emergencies/${id}/outcome`}
                      body={{ outcome, note }}
                      label="Record this and close the emergency"
                      busyLabel="Recording…"
                      doneLabel="Recorded"
                      onDone={onDone} />
    </div>
  )
}


/* ── Recording a visit ──────────────────────────────────────────────── */

// A measurement as typed: empty, a number, or something that is neither.
function reading(text) {
  const trimmed = text.trim().replace(',', '.')
  if (!trimmed) return { value: null }
  const value = Number(trimmed)
  return Number.isFinite(value) && value > 0 ? { value } : { bad: true }
}

function VisitFlow({ patient, onDone, onCancel, startingNote = '' }) {
  const [answers, setAnswers] = useState({})     // key -> true | false (absent = not asked)
  const [muacMother, setMuacMother] = useState('')
  const [muacChild, setMuacChild] = useState('')
  const [ifa, setIfa] = useState('')
  const [note, setNote] = useState(startingNote)
  const [state, setState] = useState('idle')     // idle | busy | done | queued | failed
  const [message, setMessage] = useState('')

  const mother = reading(muacMother)
  const child = reading(muacChild)
  const anything = Object.keys(answers).length > 0 || muacMother.trim()
    || muacChild.trim() || ifa || note.trim()
  const settled = state === 'done' || state === 'queued'

  const answer = (key, value) => setAnswers(a => (
    a[key] === value
      ? Object.fromEntries(Object.entries(a).filter(([k]) => k !== key))
      : { ...a, [key]: value }))

  async function save(e) {
    e.preventDefault()
    if (mother.bad || child.bad) {
      setState('failed')
      setMessage('Not saved. An arm measurement should be a number, like 22.5.')
      return
    }
    setState('busy'); setMessage('')
    const body = {
      signs: Object.entries(answers).filter(([, v]) => v).map(([k]) => k),
      denied: Object.entries(answers).filter(([, v]) => v === false).map(([k]) => k),
      muac_mother: mother.value,
      muac_child: child.value,
      ifa_adherent: ifa === '' ? null : ifa === 'yes',
      note: note.trim() || null,
      occurred_at: new Date().toISOString(),
    }
    try {
      await post(`/api/patients/${patient.id}/observations`, body)
      setState('done')
      setMessage(`Saved for ${patient.name} at ${new Date().toLocaleTimeString(
        [], { hour: '2-digit', minute: '2-digit' })}.`)
      setTimeout(onDone, 1200)
    } catch (err) {
      if (isOffline(err)) {
        // The whole visit is queued, not only the danger signs.
        await outbox.add({
          patient_id: patient.id, event_type: 'visit_recorded',
          payload: body, occurred_at: body.occurred_at,
        })
        setState('queued')
        setMessage('No connection. The whole visit is saved on this phone and '
                   + 'will be sent when you have signal.')
        setTimeout(onDone, 1800)
      } else {
        setState('failed')
        setMessage(`Not saved. ${err.message}`)
      }
    }
  }

  return (
    <>
      <button type="button" className="quiet small backlink" onClick={onCancel}>
        <I.Back size={17} /> Back to {patient.name}
      </button>
      <h1>Record a visit</h1>
      <p className="sub">
        Mark only what you asked. Anything left blank is saved as not asked,
        not as no.
      </p>

      <form className="visit" onSubmit={save}>
        <section className="card" aria-labelledby="visit-signs">
          <div className="card-head"><h2 id="visit-signs">Danger signs</h2></div>
          <div className="card-body rows">
            {SIGNS.map(([key, label]) => (
              <div className="signrow" role="group" aria-labelledby={`sign-${key}`} key={key}>
                <span className="k" id={`sign-${key}`}>{label}</span>
                <span className="chips">
                  <button type="button" className="chip" aria-pressed={answers[key] === true}
                          onClick={() => answer(key, true)}>Yes</button>
                  <button type="button" className="chip" aria-pressed={answers[key] === false}
                          onClick={() => answer(key, false)}>No</button>
                </span>
              </div>
            ))}
          </div>
        </section>

        <section className="card" aria-labelledby="visit-measures">
          <div className="card-head"><h2 id="visit-measures">Measurements</h2></div>
          <div className="card-body">
            <div className="fieldpair">
              <div className="field">
                <label htmlFor="mm">Her arm measurement (MUAC), in cm</label>
                <input id="mm" inputMode="decimal" value={muacMother} placeholder="22.5"
                       aria-invalid={mother.bad || undefined} aria-describedby="mm-help"
                       onChange={e => setMuacMother(e.target.value)} />
                <div className="help" id="mm-help">Below 23 cm needs follow-up.</div>
              </div>
              <div className="field">
                <label htmlFor="mc">Child’s arm measurement, in cm</label>
                <input id="mc" inputMode="decimal" value={muacChild} placeholder="12.1"
                       aria-invalid={child.bad || undefined} aria-describedby="mc-help"
                       onChange={e => setMuacChild(e.target.value)} />
                <div className="help" id="mc-help">Below 11.5 cm is severe.</div>
              </div>
            </div>
            <div className="field">
              <label htmlFor="ifa">Is she taking her iron and folic acid tablets?</label>
              <select id="ifa" value={ifa} onChange={e => setIfa(e.target.value)}>
                <option value="">Not asked</option>
                <option value="yes">Yes</option>
                <option value="no">No</option>
              </select>
            </div>
          </div>
        </section>

        <section className="card">
          <div className="card-head"><label htmlFor="visit-note">Notes</label></div>
          <div className="card-body">
            <textarea id="visit-note" value={note} onChange={e => setNote(e.target.value)} />
          </div>
        </section>

        {message && (
          <div className={`notice visit-result ${state === 'failed' ? 'bad'
                          : state === 'queued' ? 'warn' : 'ok'}`} role="status">
            {message}
          </div>
        )}

        {/* The commit sits at the bottom, where her thumb already is, with
            the result directly above it. */}
        <div className="row wizard-actions">
          <button type="button" className="quiet" onClick={onCancel}>Cancel</button>
          <span className="spacer" />
          <button className="primary" disabled={state === 'busy' || settled || !anything}
                  aria-busy={state === 'busy' || undefined}>
            {state === 'busy' ? <span className="spin" /> : 'Save visit'}
          </button>
        </div>
      </form>
    </>
  )
}


/* ── What she has said in her own words ─────────────────────────────── */

// Every message she has left, whether or not a danger sign was found in it.
// One with no sign in it is still hers and still worth a listen: the machine
// reading it is the part that can be wrong.
function VoiceMessages({ reports }) {
  const [all, setAll] = useState(false)
  const shown = all ? reports : reports.slice(0, 2)
  return (
    <section className="card" aria-labelledby="pt-voice">
      <div className="card-head">
        <I.Mic size={16} />
        <h2 id="pt-voice">Voice messages</h2>
        <span className="spacer" />
        <span className="meta">{reports.length}</span>
      </div>
      <div className="card-body">
        {shown.map(report => (
          <div className="voicemsg" key={report.event_id}>
            <div className="voicemsg-when">
              {ago(report.at)}
              {(report.signs || []).length > 0
                ? ` · ${report.signs.map(sign => sign.label || sign.code).join(', ')}`
                : ' · no danger sign found'}
            </div>
            <VoiceNote voice={report} />
          </div>
        ))}
        {reports.length > 2 && !all && (
          <button type="button" className="quiet small" onClick={() => setAll(true)}>
            Show all {reports.length}
          </button>
        )}
      </div>
    </section>
  )
}


/* ── What has happened ──────────────────────────────────────────────── */

const TITLES = {
  enrolment: 'Enrolled', consent_given: 'Consent recorded',
  danger_signs_reported: 'Danger signs checked', diet_recall: 'Diet asked about',
  muac_measured: 'Arm measured', ifa_adherence: 'Iron tablets asked about',
  visit_recorded: 'Visit', call_attempted: 'Call attempted',
  call_completed: 'Call completed', emergency_raised: 'Emergency raised',
  emergency_validated: 'Emergency confirmed', referral_outcome: 'Outcome recorded',
  nurse_routed: 'Put through to a nurse', transport_requested: 'Transport asked for',
  red_closed: 'Emergency closed', delivered: 'Delivered',
  care_circle_set: 'Care circle changed', voice_report: 'Voice message',
}

const SHOWN_FIRST = 8

function History({ events }) {
  const [all, setAll] = useState(false)
  const newest = [...events].reverse()
  const shown = all ? newest : newest.slice(0, SHOWN_FIRST)

  return (
    <section className="card" aria-labelledby="pt-history">
      <div className="card-head">
        <I.Clock size={16} />
        <h2 id="pt-history">History</h2>
      </div>
      <div className="card-body">
        {newest.length === 0 ? (
          <p className="muted mb-0">Nothing has been recorded yet.</p>
        ) : (
          <ol className="timeline">
            {shown.map(e => {
              const more = detail(e)
              return (
                <li className="item" key={e.event_id}>
                  <div className="grow">
                    <div className="what">{TITLES[e.type] || inWords(e.type)}</div>
                    {more && <div className="tiny muted">{more}</div>}
                  </div>
                  <span className="when">{dayAndTime(e.occurred_at)}</span>
                </li>
              )
            })}
          </ol>
        )}
        {newest.length > SHOWN_FIRST && (
          <button type="button" className="small mt-2" aria-expanded={all}
                  onClick={() => setAll(v => !v)}>
            {all ? 'Show fewer' : `Show all ${newest.length} records`}
          </button>
        )}
      </div>
    </section>
  )
}

const signs = (keys) => keys.map(k => reasonLabel(`sign.${k}`)).join(', ')
const shorten = (text, max = 90) =>
  (text.length > max ? `${text.slice(0, max).trimEnd()}…` : text)

function detail(e) {
  const p = e.payload || {}
  switch (e.type) {
    case 'danger_signs_reported': {
      const parts = []
      if (p.signs?.length) parts.push(`Reported: ${signs(p.signs)}`)
      if (p.denied?.length) parts.push(`Said no to: ${signs(p.denied)}`)
      if (p.unanswered?.length) parts.push(`No answer on: ${signs(p.unanswered)}`)
      return parts.join(' · ') || 'Nothing reported'
    }
    case 'diet_recall':
      return `${p.score} of ${p.total} food groups`
        + (p.message ? `. Advised: ${shorten(p.message)}` : '')
    case 'muac_measured':
      return `${p.subject === 'child' ? 'Child' : 'Mother'}: ${p.value_cm} cm`
    case 'ifa_adherence':
      return p.adherent ? 'Taking them' : 'Not taking them'
    case 'call_attempted':
      return p.outcome === 'unreachable' ? 'No answer'
        : p.outcome === 'alert_failed' ? 'A text message was not delivered'
        : p.outcome ? inWords(p.outcome) : ''
    case 'referral_outcome':
    case 'red_closed':
      return [OUTCOME_WORD[p.outcome] || (p.outcome && inWords(p.outcome)), p.note]
        .filter(Boolean).join('. ')
    case 'care_circle_set':
      return [p.role && inWords(p.role), p.now?.name].filter(Boolean).join(': ')
    case 'voice_report': {
      const found = (p.signs || []).map(sign => sign.label || reasonLabel(`sign.${sign.code}`))
      return [
        p.english || p.heard ? `"${shorten(p.english || p.heard, 140)}"` : 'Nothing could be written down',
        found.length ? `Danger signs found: ${found.join(', ')}` : 'No danger sign found',
      ].join(' · ')
    }
    default:
      return typeof p.note === 'string' ? p.note : ''
  }
}
