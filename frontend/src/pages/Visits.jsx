import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useData, Failed, Skeleton } from '../lib/data'
import * as I from '../components/Icons'

// The schedule, and the two things a worker starts from it.
//
// The WHO eight-contact model is the spine: every enrolled woman has eight
// dated contacts from her due date, and this is the list of them. Overdue sits
// at the top because a contact that has slipped is the one that needs a person,
// not the one due next week.

const STATUS_PILL = {
  done: 'low', pending: 'plain', missed: 'medium',
  no_consent: 'medium', not_due: 'plain',
}
const STATUS_WORD = {
  done: 'Completed', pending: 'Scheduled', missed: 'Missed',
  no_consent: 'Not consented', not_due: 'Not due',
}

export default function Visits() {
  const navigate = useNavigate()
  const due = useData('/api/contacts/due', { interval: 60000 })
  const [tab, setTab] = useState('due')

  if (due.loading && !due.data) return <Skeleton rows={6} />
  if (!due.data) return <Failed error={due.error} onRetry={due.reload} />

  const today = new Date().toISOString().slice(0, 10)
  const rows = (due.data.due || []).map(c => ({ ...c, overdue: c.due_date < today }))
  const overdue = rows.filter(c => c.overdue)
  const shown = tab === 'overdue' ? overdue : rows

  return (
    <>
      <h1>Visits</h1>
      <p className="sub">
        The eight antenatal contacts, and where each household stands in them.
      </p>

      <div className="grid g2" style={{ marginBottom: 16 }}>
        <button className="quickrow card" style={{ padding: 16 }}
                onClick={() => navigate('/visits/enrol')}>
          <span className="ic green"><I.AddPerson size={18} /></span>
          <span>
            <span className="t" style={{ display: 'block' }}>Enrol a household</span>
            <span className="s">
              Works with no signal. It saves here and syncs by itself.
            </span>
          </span>
          <span className="chev"><I.Chevron /></span>
        </button>
        <button className="quickrow card" style={{ padding: 16 }}
                onClick={() => navigate('/visits/facility')}>
          <span className="ic red"><I.Warning size={18} /></span>
          <span>
            <span className="t" style={{ display: 'block' }}>Facility board</span>
            <span className="s">Who is on the way, and confirming they arrived</span>
          </span>
          <span className="chev"><I.Chevron /></span>
        </button>
      </div>

      <div className="card">
        <div className="card-head">
          <I.Calendar size={16} /> Antenatal schedule
          <span className="spacer" />
          <span className="row" style={{ gap: 6 }}>
            <button className={`small ${tab === 'due' ? 'primary' : ''}`}
                    aria-pressed={tab === 'due'} onClick={() => setTab('due')}>All due ({rows.length})</button>
            <button className={`small ${tab === 'overdue' ? 'primary' : ''}`}
                    aria-pressed={tab === 'overdue'} onClick={() => setTab('overdue')}>Overdue ({overdue.length})</button>
          </span>
        </div>
        <div className="card-body">
          {shown.length === 0 ? (
            <div className="empty" style={{ padding: '16px 8px' }}>
              <span className="empty-ic"><I.Check size={20} /></span>
              <div className="big">Nothing due</div>
              <div className="muted">
                The scheduler places these calls itself, whether or not anyone has signal.
              </div>
            </div>
          ) : (
            <div className="cards compact">
              {shown.map(c => <ContactCard key={c.contact_id} c={c} />)}
            </div>
          )}
        </div>
      </div>
    </>
  )
}

const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']

// "Overdue by 168 days" says more than a date a worker has to subtract from
// today's in her head.
function dueText(iso, overdue) {
  if (!iso) return 'No date set'
  const days = Math.round((new Date(iso + 'T00:00:00') - new Date().setHours(0, 0, 0, 0)) / 86400000)
  if (days === 0) return 'Due today'
  if (days < 0) {
    const n = -days
    return n >= 60 ? `Overdue by ${Math.round(n / 30)} months` : `Overdue by ${n} ${n === 1 ? 'day' : 'days'}`
  }
  return days === 1 ? 'Due tomorrow' : `Due in ${days} days`
}

function ContactCard({ c }) {
  const date = c.due_date ? new Date(c.due_date + 'T00:00:00') : null
  const body = (
    <>
      <div className={`datechip ${c.overdue ? 'late' : ''}`} aria-hidden="true">
        <b>{date ? date.getDate() : '—'}</b>
        <span>{date ? MONTHS[date.getMonth()] : ''}</span>
      </div>
      <div className="tile-title">
        <h3>
          {c.patient_id
            ? <Link className="stretch" to={`/patients/${c.patient_id}`}>{c.name}</Link>
            : c.name}
        </h3>
        <div className="meta">Week {c.week} contact · {c.community}</div>
        <div className={`due ${c.overdue ? 'late' : ''}`}>
          {dueText(c.due_date, c.overdue)}
          {c.due_date && <span className="muted"> · {date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}</span>}
        </div>
      </div>
      <div className="tile-side">
        <span className={`pill ${c.overdue ? 'medium' : 'plain'}`}>
          {c.overdue ? 'Overdue' : 'Scheduled'}
        </span>
        {c.attempts > 0 && (
          <span className="pips" role="img" aria-label={`${c.attempts} of 3 call attempts made`}>
            {[0, 1, 2].map(i => <i key={i} className={i < c.attempts ? 'on' : ''} />)}
          </span>
        )}
      </div>
    </>
  )
  return (
    <article className={`tile row-tile ${c.patient_id ? 'linked' : ''} ${c.overdue ? 'risk-amber' : ''}`}>
      {body}
    </article>
  )
}
