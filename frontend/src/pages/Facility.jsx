import { useEffect, useState } from 'react'
import { BackLink } from '../App'
import CriticalAction from '../lib/CriticalAction'
import { useData, Empty, Failed, Skeleton } from '../lib/data'
import { Stale, inWords, reasonLabel } from '../lib/care'
import { serverTime } from '../lib/time'
import { display as phone } from '../phone'
import * as I from '../components/Icons'

// The receiving desk: who is coming, why, and how long it has been.
//
// One response carries both lists. A case whose status is "arrived" has
// reached the facility (the server keeps it on the board for a day); every
// other case is still coming. Time is on every card, because a referral
// confirmed four minutes ago and one confirmed ninety minutes ago are not the
// same thing to prepare for.

function minutesBetween(from, to) {
  const ms = (to ? serverTime(to) : Date.now()) - serverTime(from)
  return Number.isNaN(ms) ? null : Math.max(0, Math.round(ms / 60000))
}

const span = (minutes) => (minutes < 60 ? `${minutes} min`
  : minutes % 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min`
  : `${minutes / 60} h`)

// When she arrived, as a clock time. The board keeps an arrival for a day, so
// it was either today or yesterday.
function arrivedAt(value) {
  const at = serverTime(value)
  if (Number.isNaN(at)) return ''
  const when = new Date(at)
  const time = when.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  return when.toDateString() === new Date().toDateString() ? time : `yesterday, ${time}`
}

function useOnline() {
  const [online, setOnline] = useState(navigator.onLine)
  useEffect(() => {
    const up = () => setOnline(true)
    const down = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', down)
    return () => {
      window.removeEventListener('online', up)
      window.removeEventListener('offline', down)
    }
  }, [])
  return online
}

export default function Facility() {
  const { data, error, loading, reload } = useData('/api/facility/inbound',
                                                   { interval: 15000 })
  const online = useOnline()
  const [, tick] = useState(0)
  useEffect(() => {
    // Re-render once a minute so the clocks move without refetching.
    const t = setInterval(() => tick(n => n + 1), 60000)
    return () => clearInterval(t)
  }, [])

  const rows = data?.inbound || []
  const coming = rows.filter(r => r.status !== 'arrived')
  const arrived = rows.filter(r => r.status === 'arrived')

  return (
    <>
      <BackLink to="/visits" label="Back to Visits" />
      <h1>Facility board</h1>
      <p className="sub">Who is coming, why, and how long it has been.</p>

      {!online && (
        <div className="notice warn with-icon mb-3" role="status">
          <I.Info size={18} />
          <span>
            You are offline. An arrival cannot be recorded without a connection
            and is not saved for later. Record it when you have signal.
          </span>
        </div>
      )}

      {data && error && <Stale onRetry={reload} />}

      {!data ? (
        loading ? <Skeleton rows={3} /> : <Failed error={error} onRetry={() => reload()} />
      ) : (
        <>
          <span className="sr-only" role="status">
            {coming.length} coming in, {arrived.length} arrived
          </span>

          <h2 className="band-head">Coming in{coming.length > 0 && ` · ${coming.length}`}</h2>
          {coming.length === 0 ? (
            <div className="card">
              <Empty title="Nobody is coming in">
                A confirmed emergency appears here before she arrives.
              </Empty>
            </div>
          ) : (
            <div className="grid g2">
              {coming.map(r => <Case key={r.id} row={r} online={online} onDone={() => reload({ quiet: true })} />)}
            </div>
          )}

          {arrived.length > 0 && (
            <>
              <h2 className="band-head">Arrived in the last day · {arrived.length}</h2>
              <div className="grid g2">
                {arrived.map(r => <Case key={r.id} row={r} online={online} onDone={() => reload({ quiet: true })} />)}
              </div>
            </>
          )}
        </>
      )}
    </>
  )
}

function Case({ row, online, onDone }) {
  const arrived = row.status === 'arrived'
  const name = row.patient?.name || 'Name not recorded'

  // The clock starts when a driver accepted, which is when the facility was
  // told. Before that there is no journey, only an emergency that is waiting.
  const waited = minutesBetween(row.notified_at || row.created_at)
  const late = !arrived && waited != null && waited >= 60
  const journey = arrived && row.notified_at && row.arrived_at
    ? minutesBetween(row.notified_at, row.arrived_at) : null

  return (
    <article className="card case" data-edge={arrived ? 'green' : late ? 'red' : 'amber'}>
      <div className="row top">
        <div className="grow">
          <h3 className="t-headline">{name}</h3>
          {row.patient?.community && <div className="meta">{row.patient.community}</div>}
        </div>
        {arrived ? (
          <span className="badge green">
            <I.Check size={13} /> Arrived {arrivedAt(row.arrived_at)}
          </span>
        ) : waited != null && (
          <span className={`badge ${late ? 'red' : 'amber'}`}>
            <I.Clock size={13} />
            {row.notified_at ? `${span(waited)} on the way` : `Raised ${span(waited)} ago`}
          </span>
        )}
      </div>

      <p className="case-why">
        {(row.reasons || []).map(reasonLabel).join(' · ') || 'Reason not recorded'}
      </p>

      <ul className="case-facts">
        <li>
          <I.Car />
          {row.driver ? (
            <span>
              {[row.driver.name, row.driver.vehicle && inWords(row.driver.vehicle)]
                .filter(Boolean).join(' · ')}
              {row.driver.phone && (
                <> · <a className="callnum" href={`tel:${row.driver.phone}`}>
                  {phone(row.driver.phone)}</a></>
              )}
              {!arrived && row.driver.location && (
                <small>Last reported near {row.driver.location}</small>
              )}
            </span>
          ) : (
            <span className="muted">
              {row.status === 'no_transport'
                ? 'No driver could come. Her health worker is arranging a vehicle.'
                : arrived ? 'No driver was recorded.' : 'No driver has accepted yet.'}
            </span>
          )}
        </li>
        {row.patient?.phone && (
          <li>
            <I.Phone />
            <span>
              Her phone ·{' '}
              <a className="callnum" href={`tel:${row.patient.phone}`}>{phone(row.patient.phone)}</a>
            </span>
          </li>
        )}
        {journey != null && (
          <li><I.Clock /><span>The journey took {span(journey)}.</span></li>
        )}
      </ul>

      {arrived ? (
        <p className="meta">
          Stays open until a health worker records the care she received.
        </p>
      ) : (
        <CriticalAction
          path={`/api/facility/${row.id}/arrived`}
          label={row.patient?.name ? `Record ${row.patient.name}’s arrival` : 'Record her arrival'}
          busyLabel="Recording…"
          doneLabel="Arrival recorded"
          className="primary wide"
          disabled={!online}
          onDone={onDone}
        />
      )}
    </article>
  )
}
