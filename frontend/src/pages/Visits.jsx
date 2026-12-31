import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useData, Empty, Failed, Skeleton } from '../lib/data'
import { Stale, todayISO } from '../lib/care'
import * as I from '../components/Icons'

// The contacts that are due, and the two things a worker starts from here.
//
// The server sends only contacts that are due today or already late, oldest
// first, so that is all this screen claims to show. Enrolment and the facility
// board stay reachable even when that list cannot be loaded.

const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']

export default function Visits() {
  const navigate = useNavigate()
  const due = useData('/api/contacts/due', { interval: 60000 })
  const [tab, setTab] = useState('due')

  const today = todayISO()
  const rows = (due.data?.due || []).map(c => ({ ...c, overdue: !!c.due_date && c.due_date < today }))
  const overdue = rows.filter(c => c.overdue)
  const shown = tab === 'overdue' ? overdue : rows

  return (
    <>
      <h1>Visits</h1>
      <p className="sub">
        Each woman has eight antenatal contacts on the WHO schedule, and is
        called on each due date. These are due and not yet completed.
      </p>

      {due.data && due.error && <Stale onRetry={due.reload} />}

      <div className="grid g2">
        <button type="button" className="quickrow card" onClick={() => navigate('/visits/enrol')}>
          <span className="ic green"><I.AddPerson size={18} /></span>
          <span>
            <span className="t">Enrol a household</span>
            <span className="s">Works without signal</span>
          </span>
          <span className="chev"><I.Chevron /></span>
        </button>
        <button type="button" className="quickrow card" onClick={() => navigate('/visits/facility')}>
          <span className="ic green"><I.Clinic size={18} /></span>
          <span>
            <span className="t">Facility board</span>
            <span className="s">Who is on the way, and who has arrived</span>
          </span>
          <span className="chev"><I.Chevron /></span>
        </button>
      </div>

      <div className="duebar">
        <h2 className="band-head">Contacts due</h2>
        {due.data && rows.length > 0 && (
          <div className="chips" role="group" aria-label="Which contacts to show">
            <button type="button" className="chip" aria-pressed={tab === 'due'}
                    onClick={() => setTab('due')}>
              All due <span className="chip-n">{rows.length}</span>
            </button>
            <button type="button" className="chip" aria-pressed={tab === 'overdue'}
                    onClick={() => setTab('overdue')}>
              Overdue <span className="chip-n">{overdue.length}</span>
            </button>
          </div>
        )}
      </div>

      {!due.data ? (
        due.loading
          ? <Skeleton rows={3} />
          : <Failed error={due.error} onRetry={() => due.reload()} />
      ) : shown.length === 0 ? (
        <div className="card">
          <Empty title={tab === 'overdue' && rows.length ? 'Nothing is overdue' : 'Nothing is due'}>
            A contact appears here on the day it falls due.
          </Empty>
        </div>
      ) : (
        <div className="cards compact">
          {shown.map(c => <ContactCard key={c.contact_id} c={c} />)}
        </div>
      )}
    </>
  )
}

// "Overdue by 12 days" says more than a date she has to subtract from today's.
function dueText(iso) {
  if (!iso) return 'No date set'
  const days = Math.round(
    (new Date().setHours(0, 0, 0, 0) - new Date(`${iso}T00:00:00`)) / 86400000)
  if (days <= 0) return 'Due today'
  if (days >= 60) return `Overdue by ${Math.round(days / 30)} months`
  return `Overdue by ${days} ${days === 1 ? 'day' : 'days'}`
}

function ContactCard({ c }) {
  const date = c.due_date ? new Date(`${c.due_date}T00:00:00`) : null

  return (
    <article className={`tile row-tile ${c.patient_id ? 'linked' : ''} ${c.overdue ? 'risk-amber' : ''}`}>
      <div className={`datechip ${c.overdue ? 'late' : ''}`} aria-hidden="true">
        <b>{date ? date.getDate() : '?'}</b>
        <span>{date ? MONTHS[date.getMonth()] : ''}</span>
      </div>
      <div className="tile-title">
        <h3>
          {c.patient_id
            ? <Link className="stretch" to={`/patients/${c.patient_id}`}>{c.name}</Link>
            : c.name}
        </h3>
        <div className="meta">
          Week {c.week} contact{c.community ? ` · ${c.community}` : ''}
        </div>
        <div className={`due ${c.overdue ? 'late' : ''}`}>
          {dueText(c.due_date)}
          {c.attempts > 0 && (
            <span className="muted"> · {c.attempts} of 3 calls tried</span>
          )}
        </div>
      </div>
      {c.patient_id && <I.Chevron className="tile-chev" />}
    </article>
  )
}
