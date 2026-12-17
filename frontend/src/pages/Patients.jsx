import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useData, Failed, Skeleton } from '../lib/data'
import { reasonLabel } from './Dashboard'
import PatientCard from '../components/PatientCard'
import * as I from '../components/Icons'

// Everyone on this worker's list, sorted by who needs her most.
//
// Sorted by risk and not alphabetically on purpose: a list of names in
// alphabetical order is a filing cabinet, and the point of this screen is that
// the person at the top is the person to open.

const RISK_PILL = { red: 'high', amber: 'medium', green: 'low' }
const RISK_WORD = { red: 'HIGH', amber: 'MEDIUM', green: 'LOW' }
const STATUS = { red: 'critical', amber: 'active', green: 'stable' }
const STATUS_WORD = { red: 'Critical', amber: 'Active', green: 'Stable' }
const ORDER = { red: 0, amber: 1, green: 2 }

const PAGE = { cards: 9, list: 10 }
const VIEW_KEY = 'mabia.patientsView'

export default function Patients() {
  const navigate = useNavigate()
  const list = useData('/api/worklist', { interval: 30000 })
  const [query, setQuery] = useState('')
  const [level, setLevel] = useState('all')
  const [page, setPage] = useState(0)
  const [view, setViewState] = useState(
    () => (localStorage.getItem(VIEW_KEY) === 'list' ? 'list' : 'cards'))
  const setView = (v) => { setViewState(v); localStorage.setItem(VIEW_KEY, v); setPage(0) }

  const rows = useMemo(() => {
    const all = (list.data?.patients || []).slice()
    all.sort((a, b) => (ORDER[a.risk_level] ?? 3) - (ORDER[b.risk_level] ?? 3)
                    || (a.name || '').localeCompare(b.name || ''))
    const needle = query.trim().toLowerCase()
    return all.filter(p =>
      (level === 'all' || p.risk_level === level) &&
      (!needle || (p.name || '').toLowerCase().includes(needle)
               || (p.community || '').toLowerCase().includes(needle)
               || (p.id || '').toLowerCase().includes(needle)))
  }, [list.data, query, level])

  if (list.loading && !list.data) return <Skeleton rows={8} />
  if (!list.data) return <Failed error={list.error} onRetry={list.reload} />

  const all = list.data.patients || []
  const count = (lvl) => all.filter(p => p.risk_level === lvl).length
  const levels = [
    ['all', 'Everyone', all.length], ['red', 'High', count('red')],
    ['amber', 'Medium', count('amber')], ['green', 'Low', count('green')],
  ]

  const size = PAGE[view]
  const pages = Math.max(1, Math.ceil(rows.length / size))
  const here = Math.min(page, pages - 1)
  const shown = rows.slice(here * size, here * size + size)

  return (
    <>
      <h1>Patients</h1>
      <p className="sub">
        {all.length} registered {all.length === 1 ? 'household' : 'households'}.
        {count('red') > 0 && ` ${count('red')} at high risk, listed first.`}
      </p>

      <div className="card">
        <div className="card-body" style={{ borderBottom: '1px solid var(--line)' }}>
          <div className="row" style={{ gap: 12, flexWrap: 'wrap' }}>
            <div className="topsearch" style={{ display: 'block', flex: '1 1 260px' }}>
              <I.Search />
              <input value={query} aria-label="Search patients"
                     placeholder="Search by name, village or ID…"
                     onChange={e => { setQuery(e.target.value); setPage(0) }} />
            </div>
            <button className="primary" onClick={() => navigate('/visits/enrol')}>
              <I.AddPerson size={16} /> Add patient
            </button>
          </div>
          <div className="filterbar">
          <div className="chips filters" role="group" aria-label="Filter by risk level">
            {levels.map(([key, label, n]) => (
              <button key={key} type="button" className={`chip risk-${key}`}
                      aria-pressed={level === key}
                      onClick={() => { setLevel(key); setPage(0) }}>
                {label} <span className="chip-n">{n}</span>
              </button>
            ))}
          </div>
          <div className="viewtoggle" role="group" aria-label="How to show patients">
            <button type="button" aria-pressed={view === 'cards'} onClick={() => setView('cards')}
                    aria-label="Cards" title="Cards"><I.Grid size={16} /></button>
            <button type="button" aria-pressed={view === 'list'} onClick={() => setView('list')}
                    aria-label="List" title="List"><I.List size={16} /></button>
          </div>
          </div>
        </div>
      </div>

      {view === 'cards' ? (
        <>
          {shown.length > 0 ? (
            <div className="cards" aria-live="polite">
              {shown.map(p => <PatientCard key={p.id} p={p} />)}
            </div>
          ) : (
            <div className="card"><NoMatch query={query} onClear={() => { setQuery(''); setLevel('all'); setPage(0) }} /></div>
          )}
          <Pager rows={rows.length} here={here} size={size} shown={shown.length}
                 pages={pages} setPage={setPage} />
        </>
      ) : (
      <div className="card">
        <div className="tablewrap">
          <table className="table">
            <thead>
              <tr>
                <th>Patient name</th>
                <th>Risk level</th>
                <th>Location</th>
                <th>Weeks pregnant</th>
                <th>Last contact</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {shown.map(p => (
                <tr key={p.id} className="clickable"
                    onClick={() => navigate(`/patients/${p.id}`)}>
                  <td data-label="Patient name">
                    <Link className="rowlink who" to={`/patients/${p.id}`}
                          onClick={e => e.stopPropagation()}>{p.name}</Link>
                    <div className="sub">
                      {(p.reason_codes || []).slice(0, 1).map(reasonLabel)[0]
                       || 'No concerns recorded'}
                    </div>
                  </td>
                  <td data-label="Risk level">
                    <span className={`pill ${RISK_PILL[p.risk_level] || 'stable'}`}>
                      {RISK_WORD[p.risk_level] || '—'}
                    </span>
                  </td>
                  <td data-label="Location">
                    <div>{p.community || '—'}</div>
                    <div className="sub">
                      {p.minutes_to_facility != null
                        ? `${p.minutes_to_facility} min from care`
                        : 'Distance not recorded'}
                    </div>
                  </td>
                  <td data-label="Weeks pregnant">{p.weeks_pregnant != null ? `${p.weeks_pregnant} weeks` : '—'}</td>
                  <td data-label="Last contact">{p.last_contact_at
                        ? new Date(p.last_contact_at).toLocaleDateString()
                        : <span className="muted">Never</span>}</td>
                  <td data-label="Status">
                    <span className={`pill ${STATUS[p.risk_level] || 'stable'}`}>
                      {STATUS_WORD[p.risk_level] || '—'}
                    </span>
                  </td>
                  <td className="chev"><I.Chevron /></td>
                </tr>
              ))}
              {shown.length === 0 && (
                <tr className="empty-row"><td colSpan={7}>
                  <NoMatch query={query} onClear={() => { setQuery(''); setLevel('all'); setPage(0) }} />
                </td></tr>
              )}
            </tbody>
          </table>
        </div>

        <Pager inside rows={rows.length} here={here} size={size} shown={shown.length}
               pages={pages} setPage={setPage} />
      </div>
      )}
    </>
  )
}

function NoMatch({ query, onClear }) {
  return (
    <div className="empty" style={{ padding: '28px 12px' }}>
      <span className="empty-ic"><I.Search size={18} /></span>
      <div className="big">Nobody matches that</div>
      <div className="muted">
        {query ? `Nothing for “${query.trim()}”.` : 'Nobody is at that risk level.'}
      </div>
      <button className="small" style={{ marginTop: 12 }} onClick={onClear}>
        Clear search and filters
      </button>
    </div>
  )
}

function Pager({ rows, here, size, shown, pages, setPage, inside = false }) {
  if (rows === 0) return null
  return (
    <div className={inside ? 'card-foot pager' : 'pager outside'}>
      <span className="muted tiny">
        Showing {here * size + 1} to {here * size + shown} of {rows}
      </span>
      <span className="row" style={{ gap: 6 }}>
        <button className="small" disabled={here === 0}
                onClick={() => setPage(here - 1)} aria-label="Previous page">‹</button>
        <span className="tiny muted">{here + 1} / {pages}</span>
        <button className="small" disabled={here + 1 >= pages}
                onClick={() => setPage(here + 1)} aria-label="Next page">›</button>
      </span>
    </div>
  )
}
