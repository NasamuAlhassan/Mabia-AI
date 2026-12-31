import { Link } from 'react-router-dom'
import { serverTime } from '../lib/time'
import { reasonLabel, RISK } from '../lib/care'
import { display as phone } from '../phone'
import * as I from './Icons'

// One woman, as a tile.
//
// The whole tile opens her record (a stretched link, so it is one tab stop and
// one large target). Calling her is a separate button above that link, because
// it is the other thing a worker does from this list.
//
// Risk is said three ways: the words in the pill, the bar on the left edge,
// and the tile's position in the list. Colour is never the only one.

export const initialsOf = (name = '') =>
  name.split(' ').filter(Boolean).slice(0, 2).map(w => w[0]).join('').toUpperCase()

export function lastContact(iso) {
  const at = serverTime(iso)
  if (Number.isNaN(at)) return 'Never'
  const days = Math.floor((Date.now() - at) / 86400000)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 14) return `${days} days ago`
  return new Date(at).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

// A fact nobody has recorded: a dash to the eye, words to a screen reader.
export function NotRecorded() {
  return (
    <span className="muted">
      <span aria-hidden="true">—</span>
      <span className="sr-only">Not recorded</span>
    </span>
  )
}

export default function PatientCard({ p }) {
  const reasons = (p.reason_codes || []).map(reasonLabel)
  const level = p.risk_level in RISK ? p.risk_level : 'green'

  return (
    <article className={`tile linked risk-${level}`}>
      <div className="tile-top">
        <span className={`avatar tone-${level}`} aria-hidden="true">{initialsOf(p.name)}</span>
        <div className="tile-title">
          <h3>
            <Link className="stretch" to={`/patients/${p.id}`}>{p.name}</Link>
          </h3>
          <div className="meta">{p.community || 'No village recorded'}</div>
        </div>
        <span className={`pill ${RISK[level].pill}`}>{RISK[level].word}</span>
      </div>

      <p className="tile-reason">
        {reasons.length ? reasons.slice(0, 2).join(' · ') : 'No concerns recorded'}
        {reasons.length > 2 && <span className="muted"> and {reasons.length - 2} more</span>}
      </p>

      <dl className="kv">
        <div>
          <dt>Pregnancy</dt>
          <dd>{p.weeks_pregnant != null ? `${p.weeks_pregnant} weeks` : <NotRecorded />}</dd>
        </div>
        <div>
          <dt>From care</dt>
          <dd>{p.minutes_to_facility != null ? `${p.minutes_to_facility} min` : <NotRecorded />}</dd>
        </div>
        <div>
          <dt>Last contact</dt>
          <dd>{lastContact(p.last_contact_at)}</dd>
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
