import { Link } from 'react-router-dom'
import { reasonLabel } from '../pages/Dashboard'
import { display as phone } from '../phone'
import * as I from './Icons'

// One woman, as a card.
//
// The whole card opens her record (a stretched link, so it is one tab stop and
// one big target rather than a tiny name). Calling her is a separate button
// sitting above that link, because it is the other thing a worker does from
// this list and it must not need a trip through the record first.
//
// Risk is said three ways: the word in the pill, the stripe on the left edge,
// and the card's position in the list. Colour is the third of those, never the
// only one.

const RISK_PILL = { red: 'high', amber: 'medium', green: 'low' }
const RISK_WORD = { red: 'High risk', amber: 'Medium risk', green: 'Low risk' }

export const initialsOf = (name = '') =>
  name.split(' ').filter(Boolean).slice(0, 2).map(w => w[0]).join('').toUpperCase()

function lastContact(iso) {
  if (!iso) return 'Never'
  const d = new Date(iso)
  const days = Math.floor((Date.now() - d) / 86400000)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 14) return `${days} days ago`
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

export default function PatientCard({ p }) {
  const reasons = (p.reason_codes || []).map(reasonLabel)
  const level = p.risk_level in RISK_PILL ? p.risk_level : 'green'

  return (
    <article className={`tile linked risk-${level}`}>
      <div className="tile-top">
        <span className={`avatar tone-${level}`} aria-hidden="true">{initialsOf(p.name)}</span>
        <div className="tile-title">
          <h3>
            <Link className="stretch" to={`/patients/${p.id}`}>{p.name}</Link>
          </h3>
          <div className="meta">
            {p.community || 'No village recorded'}
            {p.weeks_pregnant != null && ` · ${p.weeks_pregnant} weeks`}
          </div>
        </div>
        <span className={`pill ${RISK_PILL[level]}`}>{RISK_WORD[level]}</span>
      </div>

      <p className="tile-reason">
        {reasons.length ? reasons.slice(0, 2).join(' · ') : 'No concerns recorded'}
        {reasons.length > 2 && <span className="muted"> +{reasons.length - 2} more</span>}
      </p>

      <dl className="kv">
        <div>
          <dt>From care</dt>
          <dd>{p.minutes_to_facility != null ? `${p.minutes_to_facility} min` : '—'}</dd>
        </div>
        <div>
          <dt>Last contact</dt>
          <dd>{lastContact(p.last_contact_at)}</dd>
        </div>
        <div>
          <dt>Weeks</dt>
          <dd>{p.weeks_pregnant ?? '—'}</dd>
        </div>
      </dl>

      <div className="tile-foot">
        {p.phone ? (
          <a className="btn small tile-act" href={`tel:${p.phone}`}
             aria-label={`Call ${p.name} on ${phone(p.phone)}`}>
            <I.Phone size={15} /> Call
          </a>
        ) : <span />}
        <span className="tile-go" aria-hidden="true">Open record <I.Chevron size={14} /></span>
      </div>
    </article>
  )
}
