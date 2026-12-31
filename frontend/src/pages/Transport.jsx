import { useId, useState } from 'react'
import { isOffline, patch, post } from '../api'
import { useData, ago, Empty, Failed, Skeleton } from '../lib/data'
import { display as phone } from '../phone'
import * as I from '../components/Icons'

// The second delay: reaching care.
//
// Who would be called for a woman in this village, who is on the road now,
// and which villages have women enrolled and nothing registered that could
// carry one of them.
//
// On the map. No driver in this system has coordinates, because riders in
// villages are on feature phones that emit nothing, and dispatch has always
// worked on community rather than position. So the map is drawn on the axis
// the second delay is actually about: how long a village is from care. A
// scatter of invented pins would look more like a map and be a lie in the one
// screen where a lie costs a vehicle.

const VEHICLE_LABEL = {
  ambulance: 'Ambulance', car: 'Car', motorking: 'Motorking',
  motorbike: 'Motorbike', tricycle: 'Tricycle', bicycle: 'Bicycle',
}

// A bicycle is in the list because people register one; it is not counted as
// cover because it cannot carry a woman in labour.
const CARRIES = ['ambulance', 'car', 'motorking', 'motorbike', 'tricycle']

const vehicle = (type) => VEHICLE_LABEL[type] || type
// A woman or a driver with no village on record is filed under this name.
const placeName = (name) => (name === 'unknown' ? 'No village recorded' : name)

// What went wrong, as a sentence. A reason the server wrote for a person is
// shown as it is; a status code is not.
function reason(e, fallback) {
  if (isOffline(e)) return 'No connection. Nothing was changed. Try again when you have signal.'
  const said = typeof e?.message === 'string' ? e.message : ''
  const readable = said && e?.status >= 400 && e.status < 500
    && !/failed \(\d+\)|\[object/.test(said)
  return readable ? said : fallback
}

export default function Transport() {
  const roster = useData('/api/drivers?include_retired=true')
  const coverage = useData('/api/drivers/map', { interval: 60000 })

  return (
    <>
      <h1>Transport</h1>
      <p className="sub">
        Who can carry a woman to a facility, from which village, and how long
        the journey takes.
      </p>

      {roster.loading && !roster.data ? <Skeleton rows={4} />
        : !roster.data ? <Failed error={roster.error} onRetry={roster.reload} />
        : <Board roster={roster} coverage={coverage} />}
    </>
  )
}

function Board({ roster, coverage }) {
  const [adding, setAdding] = useState(false)

  const drivers = roster.data.drivers || []
  const communities = coverage.data?.communities || []
  const uncovered = (coverage.data?.uncovered || []).map(placeName)
  // A run outside this worker's reach shows as busy on the driver's tile,
  // nothing more.
  const onRun = drivers.filter(d => d.on_run && d.on_run.in_reach !== false)
  const available = drivers.filter(d => d.available).length
  const reload = () => { roster.reload(); coverage.reload() }

  return (
    <>
      {uncovered.length > 0 && (
        <div className="notice bad with-icon" role="alert">
          <I.Warning size={18} />
          <div>
            <strong>No vehicle in {uncovered.join(', ')}.</strong>{' '}
            Women are enrolled there and nothing registered can carry them.
            Register a driver before one is needed.
          </div>
        </div>
      )}

      {onRun.length > 0 && (
        <>
          <h2 className="band-head">On the road now · {onRun.length}</h2>
          {onRun.map(d => <Run key={d.id} driver={d} onDone={reload} />)}
        </>
      )}

      <h2 className="band-head">Time from care</h2>
      <Coverage state={coverage} />

      <div className="band-row">
        <h2 className="band-head">Roster · {available} available</h2>
        <button className="small" aria-expanded={adding}
                onClick={() => setAdding(a => !a)}>
          {adding ? <><I.Close size={15} /> Cancel</>
                  : <><I.Plus size={15} /> Register a driver</>}
        </button>
      </div>
      {adding && (
        <AddDriver
          communities={communities.map(c => c.community).filter(c => c !== 'unknown')}
          onDone={() => { setAdding(false); reload() }}
        />
      )}
      <Roster drivers={drivers} onChange={reload} />
    </>
  )
}

/* ------------------------------------------------------------- the map
 *
 * One axis, in minutes, because that is the unit a health worker knows and a
 * kilometre on a bad road is not a kilometre. A village sits where its
 * furthest household sits: a mean would hide the compound an hour out.
 */

function Coverage({ state }) {
  const communities = state.data?.communities || []

  if (!state.data) {
    return state.error
      ? <Failed error={state.error} onRetry={state.reload} />
      : <Skeleton rows={2} />
  }
  if (!communities.length) {
    return (
      <div className="card">
        <Empty title="No villages yet">
          Villages appear here once women are enrolled in them.
        </Empty>
      </div>
    )
  }

  const furthest = Math.max(60, ...communities.map(c => c.minutes_to_facility || 0))
  const ticks = [0, Math.round(furthest / 2), furthest]

  return (
    <div className="card">
      <div className="tmap">
        {communities.map(c => (
          <Place key={c.community} place={c} furthest={furthest} />
        ))}

        <div className="tmap__axis" aria-hidden="true">
          <span className="tmap__label" />
          <div className="tmap__ticks">
            {ticks.map((t, i) => (
              <span key={t} style={{ '--at': `${(t / furthest) * 100}%` }}
                    data-align={i === 0 ? 'start' : i === ticks.length - 1 ? 'end' : 'mid'}>
                {t === 0 ? 'At the facility' : `${t} min`}
              </span>
            ))}
          </div>
          <span className="tmap__count" />
        </div>
      </div>
    </div>
  )
}

function Place({ place, furthest }) {
  const minutes = place.minutes_to_facility
  const at = minutes === null || minutes === undefined
    ? null : Math.min(100, (minutes / furthest) * 100)
  const carrying = (place.vehicles || []).filter(v => CARRIES.includes(v))
  const rough = place.road_condition === 'poor'

  return (
    <div className={`tmap__row ${place.uncovered ? 'uncovered' : ''}`}>
      <span className="tmap__label">
        {placeName(place.community)}
        <small>
          {place.patients} {place.patients === 1 ? 'woman' : 'women'}
          {place.road_condition && (
            <> · <span className={rough ? 'rough' : ''}>{place.road_condition} road</span></>
          )}
        </small>
      </span>

      <div className={`tmap__track ${rough ? 'rough' : ''}`}>
        {at === null ? (
          <span className="tmap__unknown">Distance not recorded</span>
        ) : (
          <span className="tmap__marker" style={{ '--at': `${at}%` }}>
            <span className="tmap__dot" />
            {/* Centred over the dot, except at the ends. The furthest village
                sits at 100% by definition, and a centred label there hangs off
                the track. */}
            <span className="tmap__min"
                  data-align={at > 88 ? 'end' : at < 8 ? 'start' : 'mid'}>
              {minutes} min
            </span>
          </span>
        )}
      </div>

      <span className="tmap__count">
        {carrying.length === 0 ? (
          <span className={`pill ${place.uncovered ? 'high' : ''}`}>No vehicle</span>
        ) : (
          <span className="tmap__vehicles">
            {carrying.map(vehicle).join(' · ')}
            {place.on_a_run > 0 && <small>{place.on_a_run} on a run</small>}
          </span>
        )}
      </span>
    </div>
  )
}

/* ------------------------------------------------------------ the roster */

function Roster({ drivers, onChange }) {
  if (!drivers.length) {
    return (
      <div className="card">
        <Empty title="Nobody is registered">
          Until a driver is on this list, an emergency can only be answered
          with a phone call you make yourself.
        </Empty>
      </div>
    )
  }

  const places = []
  for (const d of drivers) {
    let group = places.find(p => p.name === d.community)
    if (!group) { group = { name: d.community, drivers: [] }; places.push(group) }
    group.drivers.push(d)
  }
  places.sort((a, b) => String(a.name).localeCompare(String(b.name)))

  return places.map(place => (
    <section className="card" key={place.name}
             aria-label={`Drivers in ${placeName(place.name)}`}>
      <div className="card-head">
        <I.Pin size={17} />
        <h2>{placeName(place.name)}</h2>
        <span className="spacer" />
        <span className="count-badge quiet"
              aria-label={`${place.drivers.length} registered`}>
          {place.drivers.length}
        </span>
      </div>
      <div className="card-body">
        <div className="cards compact">
          {place.drivers.map(d => (
            <DriverCard key={d.id} driver={d} onChange={onChange} />
          ))}
        </div>
      </div>
    </section>
  ))
}

function DriverCard({ driver, onChange }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  async function toggle() {
    setBusy(true); setError(null)
    try {
      await patch(`/api/drivers/${driver.id}`, { available: !driver.available })
      onChange()
    } catch (e) {
      setError(e?.status === 409
        ? `${driver.name} is on a run right now. Change this once the run ends.`
        : reason(e, `Could not change whether ${driver.name} is on duty. Try again.`))
    } finally {
      setBusy(false)
    }
  }

  const rate = driver.response_rate
  const percent = rate === null || rate === undefined ? null : Math.round(rate * 100)
  const named = driver.named_by_households || 0
  const households = `${named} ${named === 1 ? 'household' : 'households'}`
  const origin = driver.source === 'care_circle'
    ? `Named by ${named > 1 ? households : 'a household'}`
    : `Registered with the programme${named > 0 ? ` · named by ${households}` : ''}`

  return (
    <article className={`tile driver ${driver.available ? '' : 'retired'}`}>
      <div className="tile-top">
        <span className="avatar tone-green" aria-hidden="true">
          {driver.name.split(' ').filter(Boolean).slice(0, 2).map(w => w[0]).join('').toUpperCase()}
        </span>
        <div className="tile-title">
          <h3>{driver.name}</h3>
          <div className="meta">
            {vehicle(driver.vehicle_type)}
            {!driver.carries_a_patient && ' · cannot carry a patient'}
          </div>
        </div>
        {driver.on_run
          ? <span className="pill medium">On a run</span>
          : !driver.available && <span className="pill">Off duty</span>}
      </div>

      {/* No rate for a driver nobody has called. The queue ranks them in the
          middle; the screen must not print that as if it were measured. */}
      <div className="meter">
        <div className="meter-top">
          <span>Answers calls</span>
          {percent === null
            ? <span className="muted">Not called yet</span>
            : <span><b>{percent}%</b> <span className="muted">· {driver.accepted_count} of {driver.offered_count}</span></span>}
        </div>
        <div className="funnel-track" aria-hidden="true">
          <div className="funnel-bar scaled" style={{ '--at': `${percent ?? 0}%` }} />
        </div>
      </div>

      <div className="meta">{origin}</div>

      <div className="tile-foot">
        {/* On a handset this dials the driver. */}
        <a href={`tel:${driver.phone}`} className="btn small tile-act primary"
           aria-label={`Call ${driver.name} on ${phone(driver.phone)}`}>
          <I.Phone size={15} /> {phone(driver.phone)}
        </a>
        {!driver.on_run && (
          <button className="quiet small" onClick={toggle} disabled={busy}
                  aria-label={`${driver.available ? 'Take' : 'Put'} ${driver.name} ${driver.available ? 'off duty' : 'back on duty'}`}>
            {driver.available ? 'Take off duty' : 'Put back on duty'}
          </button>
        )}
      </div>
      {error && <div className="notice bad" role="alert">{error}</div>}
    </article>
  )
}

/* -------------------------------------------------------------- a live run */

function Run({ driver, onDone }) {
  const run = driver.on_run
  const field = useId()
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  async function report(e) {
    e.preventDefault()
    if (!note.trim()) return
    setBusy(true); setError(null)
    try {
      await post(`/api/drivers/dispatches/${run.dispatch_id}/location`,
                 { note: note.trim() })
      setNote('')
      onDone()
    } catch (err) {
      setError(err?.status === 409
        ? 'This emergency has been closed, so the location was not saved.'
        : reason(err, 'The location was not saved. Try again.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" data-edge="red"
             aria-label={`Run for ${run.patient_name || 'a patient'}`}>
      <div className="row">
        <h2>{run.patient_name}</h2>
        <span className="spacer" />
        <span className="pill critical">
          {run.status === 'accepted' ? 'On the road' : 'Calling the driver'}
        </span>
      </div>
      <p className="meta">
        {driver.name} · {vehicle(driver.vehicle_type)}
        {' · '}
        <a className="callnum" href={`tel:${driver.phone}`}>{phone(driver.phone)}</a>
        {run.community && ` · from ${run.community}`}
      </p>

      <p>
        {run.location_note
          ? <>Last reported <strong>{run.location_note}</strong>, {ago(run.location_at)}.</>
          : <span className="muted">No location reported yet.</span>}
      </p>

      {/* Typed by a person, because the handset cannot report a position.
          Nothing here is automatic and the screen should not imply it is. */}
      <form className="run-note" onSubmit={report}>
        <label htmlFor={field}>Where the driver says they are</label>
        <div className="row">
          <input id={field} className="grow" value={note} maxLength={200}
                 onChange={e => setNote(e.target.value)}
                 aria-describedby={`${field}-help`} />
          <button className="primary nowrap" disabled={busy || !note.trim()}>
            {busy ? 'Saving…' : 'Save location'}
          </button>
        </div>
        <p className="help" id={`${field}-help`}>
          As told on the phone. The handset is not tracked.
        </p>
      </form>
      {error && <div className="notice bad" role="alert">{error}</div>}
    </section>
  )
}

/* ---------------------------------------------------------------- adding */

function AddDriver({ communities, onDone }) {
  // The coverage list arrives worst-first, so the form opens pointed at the
  // village with women in it and nothing that can carry them. That is the one
  // this button is nearly always being pressed for.
  const [form, setForm] = useState({
    name: '', phone: '', community: communities[0] || '',
    vehicle_type: 'motorking',
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }))

  async function submit(e) {
    e.preventDefault()
    setBusy(true); setError(null)
    try {
      await post('/api/drivers', form)
      onDone()
    } catch (err) {
      setError(reason(err, 'The driver was not registered. Check the details and try again.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="card" onSubmit={submit} aria-labelledby="d-title">
      <h2 id="d-title">Register a driver</h2>

      <div className="field">
        <label htmlFor="d-name">Name</label>
        <input id="d-name" value={form.name} onChange={set('name')}
               required maxLength={120} autoFocus autoComplete="off" />
      </div>

      <div className="field">
        <label htmlFor="d-phone">Phone</label>
        <input id="d-phone" value={form.phone} type="tel" onChange={set('phone')}
               required placeholder="024 000 0000" aria-describedby="d-phone-help" />
        <div className="help" id="d-phone-help">
          The number called in an emergency. One that cannot be dialled is
          refused here.
        </div>
      </div>

      <div className="field">
        <label htmlFor="d-community">Village</label>
        <input id="d-community" value={form.community} onChange={set('community')}
               required maxLength={120} list="d-communities"
               aria-describedby="d-community-help" />
        <datalist id="d-communities">
          {communities.map(c => <option key={c} value={c} />)}
        </datalist>
        <div className="help" id="d-community-help">
          Where the driver lives. Drivers in a woman’s own village are called
          first, then those in the next.
        </div>
      </div>

      <div className="field">
        <label htmlFor="d-vehicle">Vehicle</label>
        <select id="d-vehicle" value={form.vehicle_type} onChange={set('vehicle_type')}>
          {Object.entries(VEHICLE_LABEL).map(([value, label]) => (
            <option key={value} value={value}>
              {label}{CARRIES.includes(value) ? '' : ' (cannot carry a patient)'}
            </option>
          ))}
        </select>
      </div>

      {error && <div className="notice bad" role="alert">{error}</div>}

      <button className="primary" disabled={busy}>
        {busy ? 'Registering…' : 'Add to the roster'}
      </button>
    </form>
  )
}
