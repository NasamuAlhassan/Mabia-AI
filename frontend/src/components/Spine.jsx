import { useData, Skeleton } from '../lib/data'
import { LoadFailed } from '../lib/care'

/* Her antenatal contacts, as a ruler rather than a progress bar.
 *
 * The WHO schedule is 12, 20, 26, 30, 34, 36, 38 and 40 weeks, and it is not
 * evenly spaced: it tightens toward term. The marks sit on the real week axis
 * so that shape is visible, and her own week sits on the same axis, because
 * the question a worker brings here is whether anything behind her was missed.
 */

const WORD = {
  done: 'made',
  pending: 'not yet made',
  missed: 'missed after three calls',
  no_consent: 'she declined calls',
  not_due: 'not due',
  before_enrolment: 'before she joined',
}

// A contact that fell due before she was enrolled was never this programme's
// to make. It stays on the ruler, because the gap is part of her history, but
// it is not counted as made or as missed.
const joinedAfter = (c) => c.status === 'before_enrolment'

export default function Spine({ patientId, weeks }) {
  const { data, error, loading, reload } = useData(`/api/contacts/schedule/${patientId}`)

  if (!data) {
    return loading
      ? <Skeleton rows={1} />
      : <LoadFailed what="her antenatal schedule" error={error} onRetry={reload} />
  }

  const contacts = data.contacts || []
  if (!contacts.length) {
    return (
      <p className="muted mb-0">
        No schedule yet. It is built from her expected delivery date.
      </p>
    )
  }

  const first = contacts[0].week
  const last = contacts[contacts.length - 1].week
  const span = Math.max(1, last - first)
  const at = (week) => `${((week - first) / span) * 100}%`

  const ours = contacts.filter(c => !joinedAfter(c))
  const late = (c) => !joinedAfter(c) && c.status !== 'done' && (c.overdue || c.status === 'missed')
  const done = contacts.filter(c => c.status === 'done').length
  // Behind her, not made, and not going to be made unless someone acts.
  const behind = contacts.filter(late).length
  const state = (c) => (late(c) && c.overdue ? 'overdue' : WORD[c.status] || c.status)

  return (
    <div className="spine">
      <div className="spine__head">
        <strong>{done} of {ours.length} contacts made</strong>
        {ours.length < contacts.length && (
          <span className="tiny muted">{contacts.length - ours.length} before she joined</span>
        )}
        {behind > 0 && <span className="spine__behind">{behind} overdue</span>}
      </div>

      <div className="spine__rule" role="img"
           aria-label={contacts.map(c => `Week ${c.week}: ${state(c)}`).join('. ')}>
        {/* Where she is now, under the marks so it never hides one. */}
        {weeks != null && weeks >= first && weeks <= last && (
          <span className="spine__now" style={{ '--at': at(weeks) }}>
            <span>Now</span>
          </span>
        )}

        {contacts.map(c => (
          <span
            key={c.id}
            className={`spine__mark ${c.status}${late(c) && c.overdue ? ' overdue' : ''}`}
            style={{ '--at': at(c.week) }}
            title={`Week ${c.week}: ${state(c)}`}
          >
            <span className="spine__week">{c.week}</span>
          </span>
        ))}
      </div>

      <p className="tiny muted spine__legend">
        The WHO schedule of eight antenatal contacts, by week of pregnancy.
        Filled is made, ringed is overdue, hollow is still ahead
        {ours.length < contacts.length ? ', and a faint mark fell due before she joined.' : '.'}
      </p>
    </div>
  )
}
