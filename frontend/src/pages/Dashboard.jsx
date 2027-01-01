import { Link, useNavigate } from 'react-router-dom'
import { useData, Empty, Failed, Skeleton, ago } from '../lib/data'
import { ConfirmEmergency } from '../lib/CriticalAction'
import { display as phone } from '../phone'
import { user as storedUser } from '../api'
import * as I from '../components/Icons'
import VoiceNote from '../components/VoiceNote'
import { reasonLabel, emergencyState, todayISO, LoadFailed, Stale } from '../lib/care'

// The day, in the order it should be worked: an open emergency first, then
// the women at high risk, then what is due.
//
// Urgency is carried by position and weight before colour, so the order still
// reads in greyscale and in direct sun.

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

export default function Dashboard() {
  const navigate = useNavigate()
  const list = useData('/api/worklist', { interval: 20000 })
  const emergencies = useData('/api/emergencies', { interval: 20000 })
  const contacts = useData('/api/contacts/due', { interval: 60000 })
  const metrics = useData('/api/metrics', { interval: 120000 })

  const hour = new Date().getHours()
  const first = (storedUser.get()?.name || '').split(' ')[0]
  const greeting = `Good ${hour < 12 ? 'morning' : hour < 17 ? 'afternoon' : 'evening'}${first ? `, ${first}` : ''}`

  if (!list.data) {
    return (
      <>
        <h1 className="title">{greeting}</h1>
        {list.loading
          ? <Skeleton rows={5} />
          : <Failed error={list.error} onRetry={() => list.reload()} />}
      </>
    )
  }

  const loads = [list, emergencies, contacts, metrics]
  const stale = loads.some(l => l.error && l.data)

  const patients = list.data.patients || []
  const high = patients.filter(p => p.risk_level === 'red')

  // Every emergency that is not closed: the one list this screen counts from.
  const open = emergencies.data || []
  const toConfirm = open.filter(e => e.status === 'pending_validation')
  const noDriver = open.filter(e => e.status === 'no_transport')

  const today = todayISO()
  const due = contacts.data?.due || []
  const overdue = due.filter(c => c.due_date && c.due_date < today)

  // One sentence on what matters most. It says nothing about emergencies
  // until they have loaded: the card below reports a load that failed.
  const atRisk = high.length
    ? `${plural(high.length, 'woman is', 'women are')} at high risk.`
    : 'Nobody is at high risk.'
  const lead = !emergencies.data ? atRisk
    : toConfirm.length
      ? `${plural(toConfirm.length, 'emergency is', 'emergencies are')} waiting for you to confirm.`
      : noDriver.length
        ? `${plural(noDriver.length, 'emergency has', 'emergencies have')} no driver. Arrange transport now.`
        : open.length
          ? `${plural(open.length, 'emergency is', 'emergencies are')} still open.`
          : high.length
            ? `${atRisk} No emergency is open.`
            : 'No emergency is open and nobody is at high risk.'

  const reloadEmergencies = () => { emergencies.reload(); list.reload() }

  return (
    <>
      <h1 className="title">{greeting}</h1>
      <p className="sub">{lead}</p>

      {stale && <Stale onRetry={() => loads.forEach(l => l.reload())} />}

      <div className="plate" role="group" aria-label="Today at a glance">
        <div>
          <div className="k">Emergencies open</div>
          <div className={`n ${open.length ? 'alarm' : ''}`}>
            {emergencies.data ? open.length : '—'}
          </div>
          <div className="s">
            {!emergencies.data ? (emergencies.error ? 'Not loaded' : 'Loading')
              : toConfirm.length ? `${toConfirm.length} to confirm`
              : noDriver.length ? `${noDriver.length} without a driver`
              : open.length ? 'All confirmed' : 'None'}
          </div>
        </div>
        <div>
          <div className="k">High risk</div>
          <div className="n">{high.length}</div>
          <div className="s">of {plural(patients.length, 'woman', 'women')}</div>
        </div>
        <div>
          <div className="k">Contacts overdue</div>
          <div className="n">{contacts.data ? overdue.length : '—'}</div>
          <div className="s">
            {contacts.data ? `of ${due.length} due` : contacts.error ? 'Not loaded' : 'Loading'}
          </div>
        </div>
      </div>

      {!emergencies.data && emergencies.error && (
        <section className="card">
          <div className="card-body">
            <LoadFailed what="the emergencies" error={emergencies.error}
                        onRetry={emergencies.reload} />
          </div>
        </section>
      )}

      {open.length > 0 && (
        <section className="card" aria-labelledby="dash-emergencies">
          <div className="card-head alarm">
            <I.Warning size={16} />
            <h2 id="dash-emergencies">Open emergencies</h2>
          </div>
          <div className="card-body emgrid">
            {open.map(em => (
              <EmergencyCard key={em.id} em={em} onDone={reloadEmergencies} />
            ))}
          </div>
        </section>
      )}

      <section className="card" aria-labelledby="dash-high">
        <div className="card-head">
          <I.People size={16} />
          <h2 id="dash-high">High risk</h2>
        </div>
        {high.length === 0 ? (
          <div className="card-body">
            <Empty title="Nobody is at high risk">
              Everyone else is listed under Patients.
            </Empty>
          </div>
        ) : (
          <div className="tablewrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th><th>Why</th><th>Pregnancy</th><th>From care</th>
                  <th><span className="sr-only">Open</span></th>
                </tr>
              </thead>
              <tbody>
                {high.map(p => (
                  <tr key={p.id} className="clickable"
                      onClick={() => navigate(`/patients/${p.id}`)}>
                    <td data-label="Name">
                      <Link className="rowlink who" to={`/patients/${p.id}`}
                            onClick={e => e.stopPropagation()}>{p.name}</Link>
                      <div className="sub">{p.community || 'No village recorded'}</div>
                    </td>
                    <td data-label="Why">
                      {(p.reason_codes || []).map(reasonLabel).join(' · ')
                        || 'Danger signs reported'}
                    </td>
                    <td data-label="Pregnancy" className="nowrap">
                      {p.weeks_pregnant != null
                        ? `${p.weeks_pregnant} weeks`
                        : <span className="muted">Not recorded</span>}
                    </td>
                    <td data-label="From care" className="nowrap">
                      {p.minutes_to_facility != null
                        ? `${p.minutes_to_facility} min`
                        : <span className="muted">Not recorded</span>}
                    </td>
                    <td className="chev"><I.Chevron /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="grid g3 dash-row">
        <section className="card" aria-labelledby="dash-due">
          <div className="card-head">
            <I.Calendar size={16} />
            <h2 id="dash-due">Antenatal contacts due</h2>
          </div>
          <div className="card-body">
            {!contacts.data ? (
              contacts.error
                ? <LoadFailed what="the contacts due" error={contacts.error}
                              onRetry={contacts.reload} />
                : <Skeleton rows={2} />
            ) : due.length === 0 ? (
              <p className="muted mb-0">Nothing is due today.</p>
            ) : (
              <ul className="tasklist">
                {due.slice(0, 6).map(c => (
                  <li className="taskrow" key={c.contact_id}>
                    <span className={`when ${c.due_date && c.due_date < today ? 'late' : ''}`}>
                      {c.due_date
                        ? new Date(`${c.due_date}T00:00:00`).toLocaleDateString(
                            undefined, { day: 'numeric', month: 'short' })
                        : 'No date'}
                    </span>
                    <span className="grow">
                      {c.patient_id
                        ? <Link className="what" to={`/patients/${c.patient_id}`}>{c.name}</Link>
                        : <span className="what">{c.name}</span>}
                      <span className="why">
                        Week {c.week}{c.community ? ` · ${c.community}` : ''}
                      </span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {due.length > 0 && (
            <div className="card-foot">
              <Link className="go" to="/visits">
                {due.length > 6 ? `See all ${due.length}` : 'Open Visits'} <I.Chevron size={14} />
              </Link>
            </div>
          )}
        </section>

        <section className="card" aria-labelledby="dash-start">
          <div className="card-head">
            <I.Bolt size={16} />
            <h2 id="dash-start">Quick actions</h2>
          </div>
          <div className="card-body quicklist">
            <button type="button" className="quickrow" onClick={() => navigate('/patients')}>
              <span className="ic green"><I.Warning size={18} /></span>
              <span>
                <span className="t">Report a danger sign</span>
                <span className="s">Choose a patient, then record a visit</span>
              </span>
              <span className="chev"><I.Chevron /></span>
            </button>
            <button type="button" className="quickrow" onClick={() => navigate('/visits/enrol')}>
              <span className="ic green"><I.AddPerson size={18} /></span>
              <span>
                <span className="t">Enrol a household</span>
                <span className="s">Works without signal</span>
              </span>
              <span className="chev"><I.Chevron /></span>
            </button>
            <button type="button" className="quickrow" onClick={() => navigate('/visits/facility')}>
              <span className="ic green"><I.Clinic size={18} /></span>
              <span>
                <span className="t">Facility board</span>
                <span className="s">Who is on the way, and who has arrived</span>
              </span>
              <span className="chev"><I.Chevron /></span>
            </button>
          </div>
        </section>

        <section className="card" aria-labelledby="dash-programme">
          <div className="card-head">
            <I.Chart size={16} />
            <h2 id="dash-programme">Whole programme</h2>
          </div>
          <div className="card-body">
            {!metrics.data ? (
              metrics.error
                ? <LoadFailed what="the programme figures" error={metrics.error}
                              onRetry={metrics.reload} />
                : <Skeleton rows={1} />
            ) : (
              <div className="counts">
                <div className="count">
                  <div className="k">Women enrolled</div>
                  <div className="n">{metrics.data.enrolled ?? '—'}</div>
                </div>
                <div className="count">
                  <div className="k">Reached at least once</div>
                  <div className="n">
                    {metrics.data.reach_rate != null
                      ? `${Math.round(metrics.data.reach_rate)}%` : '—'}
                  </div>
                </div>
              </div>
            )}
          </div>
          <div className="card-foot">
            <Link className="go" to="/reports">Open Reports <I.Chevron size={14} /></Link>
          </div>
        </section>
      </div>
    </>
  )
}

function EmergencyCard({ em, onDone }) {
  const name = em.patient?.name || 'Unknown patient'
  const pending = em.status === 'pending_validation'
  const urgent = pending || em.status === 'no_transport'
  const where = [em.patient?.community, em.patient?.phone && phone(em.patient.phone)]
    .filter(Boolean).join(' · ')

  return (
    <article className="emcard">
      <div className="top">
        <h3 className="who">{name}</h3>
        <span className="spacer" />
        <span className="at">{ago(em.created_at)}</span>
      </div>
      <div className="what">
        {(em.reasons || []).map(reasonLabel).join(' · ') || 'Danger signs reported'}
      </div>
      {where && <div className="far">{where}</div>}
      {em.voice && <VoiceNote voice={em.voice} />}

      <div className="state">
        <span className={`pill ${urgent ? 'high' : ''}`}>{emergencyState(em.status)}</span>
      </div>

      {pending && (
        <p className="far">
          Nothing has been sent yet. Confirming texts her family and calls a driver.
        </p>
      )}
      {em.status === 'no_transport' && (
        <div className="notice bad">
          Every driver was tried and none can come. Her family was told
          transport is being arranged, so arrange a vehicle yourself now.
        </div>
      )}
      {em.alert_failed && (
        <div className="notice bad">
          A text message about this emergency was not delivered. Open her
          record to see who to phone.
        </div>
      )}

      <div className="acts">
        {pending && <ConfirmEmergency id={em.id} onDone={onDone} />}
        {em.patient?.id && (
          <Link className="btn" to={`/patients/${em.patient.id}`}
                aria-label={`Open the record of ${name}`}>
            Open record
          </Link>
        )}
      </div>
    </article>
  )
}
