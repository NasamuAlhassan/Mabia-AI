import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useData, Empty, Failed, Skeleton } from '../lib/data'
import { reasonLabel, RISK, Stale } from '../lib/care'
import PatientCard, { lastContact, NotRecorded } from '../components/PatientCard'
import * as I from '../components/Icons'

// Everyone on this worker's list, sorted by who needs her most.
//
// By risk and not by name on purpose: the person at the top of the list is the
// person to open.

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

  if (!list.data) {
    return (
      <>
        <h1>Patients</h1>
        {list.loading
          ? <Skeleton rows={8} />
          : <Failed error={list.error} onRetry={() => list.reload()} />}
      </>
    )
  }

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
  const clear = () => { setQuery(''); setLevel('all'); setPage(0) }
  const enrol = () => navigate('/visits/enrol')

  return (
    <>
      <h1>Patients</h1>
      <p className="sub">
        {all.length} registered {all.length === 1 ? 'household' : 'households'}.
        {count('red') > 0 && ` ${count('red')} at high risk, listed first.`}
      </p>

      {list.error && <Stale onRetry={list.reload} />}

      <div className="card">
        <div className="card-body">
          <div className="row wrap">
            <div className="topsearch patient-search">
              <I.Search />
              <label className="sr-only" htmlFor="patient-search">Search patients</label>
              <input id="patient-search" value={query}
                     placeholder="Name, village or ID"
                     onChange={e => { setQuery(e.target.value); setPage(0) }} />
            </div>
            <button className="primary" onClick={enrol}>
              <I.AddPerson size={16} /> Enrol a household
            </button>
          </div>
          <div className="filterbar">
            <div className="chips" role="group" aria-label="Filter by risk">
              {levels.map(([key, label, n]) => (
                <button key={key} type="button" className={`chip risk-${key}`}
                        aria-pressed={level === key}
                        onClick={() => { setLevel(key); setPage(0) }}>
                  {label} <span className="chip-n">{n}</span>
                </button>
              ))}
            </div>
            <div className="viewtoggle" role="group" aria-label="Show patients as">
              <button type="button" aria-pressed={view === 'cards'} onClick={() => setView('cards')}
                      aria-label="Cards" title="Cards"><I.Grid size={16} /></button>
              <button type="button" aria-pressed={view === 'list'} onClick={() => setView('list')}
                      aria-label="List" title="List"><I.List size={16} /></button>
            </div>
          </div>
        </div>
      </div>

      {shown.length === 0 ? (
        <div className="card">
          {all.length === 0 ? (
            <Empty title="No households yet">
              Enrol the first one to start her schedule.
              <div className="mt-2">
                <button className="primary small" onClick={enrol}>Enrol a household</button>
              </div>
            </Empty>
          ) : (
            <NoMatch query={query} onClear={clear} />
          )}
        </div>
      ) : view === 'cards' ? (
        <>
          <div className="cards">
            {shown.map(p => <PatientCard key={p.id} p={p} />)}
          </div>
          <Pager rows={rows.length} here={here} size={size} shown={shown.length}
                 pages={pages} setPage={setPage} />
        </>
      ) : (
        <div className="card">
          <div className="tablewrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Risk</th>
                  <th>Village</th>
                  <th>Pregnancy</th>
                  <th>Last contact</th>
                  <th><span className="sr-only">Open</span></th>
                </tr>
              </thead>
              <tbody>
                {shown.map(p => {
                  const risk = RISK[p.risk_level] || RISK.green
                  return (
                    <tr key={p.id} className="clickable"
                        onClick={() => navigate(`/patients/${p.id}`)}>
                      <td data-label="Name">
                        <Link className="rowlink who" to={`/patients/${p.id}`}
                              onClick={e => e.stopPropagation()}>{p.name}</Link>
                        <div className="sub">
                          {(p.reason_codes || []).slice(0, 1).map(reasonLabel)[0]
                            || 'No concerns recorded'}
                        </div>
                      </td>
                      <td data-label="Risk">
                        <span className={`pill ${risk.pill}`}>{risk.word}</span>
                      </td>
                      <td data-label="Village">
                        <div>{p.community || <NotRecorded />}</div>
                        <div className="sub">
                          {p.minutes_to_facility != null
                            ? `${p.minutes_to_facility} min from care`
                            : 'Distance not recorded'}
                        </div>
                      </td>
                      <td data-label="Pregnancy" className="nowrap">
                        {p.weeks_pregnant != null ? `${p.weeks_pregnant} weeks` : <NotRecorded />}
                      </td>
                      <td data-label="Last contact" className="nowrap">
                        {lastContact(p.last_contact_at)}
                      </td>
                      <td className="chev"><I.Chevron /></td>
                    </tr>
                  )
                })}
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
    <div className="empty">
      <span className="empty-ic"><I.Search size={18} /></span>
      <div className="big">Nobody matches</div>
      <div className="muted">
        {query.trim() ? `Nothing for “${query.trim()}”.` : 'Nobody is at that risk level.'}
      </div>
      <button type="button" className="small mt-2" onClick={onClear}>
        Clear search and filters
      </button>
    </div>
  )
}

function Pager({ rows, here, size, shown, pages, setPage, inside = false }) {
  return (
    <nav className={inside ? 'card-foot pager' : 'pager outside'} aria-label="Pages">
      <span className="muted tiny" role="status">
        Showing {here * size + 1} to {here * size + shown} of {rows}
      </span>
      {pages > 1 && (
        <span className="row">
          <button type="button" className="icon" disabled={here === 0}
                  onClick={() => setPage(here - 1)} aria-label="Previous page">
            <I.ChevronLeft />
          </button>
          <span className="tiny muted nowrap">Page {here + 1} of {pages}</span>
          <button type="button" className="icon" disabled={here + 1 >= pages}
                  onClick={() => setPage(here + 1)} aria-label="Next page">
            <I.Chevron />
          </button>
        </span>
      )}
    </nav>
  )
}
