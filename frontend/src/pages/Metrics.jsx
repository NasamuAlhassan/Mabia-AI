import { useData, Failed, Skeleton } from '../lib/data'

// One number, then the funnel.
//
// The funnel is the Three Delays: deciding to seek care, reaching it, and
// receiving it. Each step is how many emergencies got that far, so the place
// where women are lost is the place where the bar shortens.

const DELAY = {
  1: 'Deciding to seek care',
  2: 'Reaching a facility',
  3: 'Care at the facility',
}

export default function Metrics() {
  const { data, error, loading, reload } = useData('/api/metrics')

  if (loading && !data) return <Skeleton rows={3} />
  if (!data) return <Failed error={error} onRetry={reload} />

  // The last figure the server sends is not a step on the way to care: a case
  // that never arrived still has its outcome written down, so drawn as a bar
  // it is longer than the one above it and the funnel appears to widen. It is
  // said in words under the bars instead.
  const steps = data.funnel || []
  const funnel = steps.filter(f => f.stage !== 'Outcome recorded')
  const recorded = steps.find(f => f.stage === 'Outcome recorded')
  const confirmed = steps.find(f => f.stage === 'Confirmed by a health worker')?.count ?? 0
  const counts = data.counts || {}
  const top = Math.max(1, ...funnel.map(f => f.count))
  const reached = data.reached_care ?? 0
  const detected = funnel[0]?.count ?? 0
  const closed = counts.gaps_closed ?? 0
  const measured = counts.gaps_measured ?? 0

  return (
    <>
      <section className="metric-hero">
        <div className="n">{reached}</div>
        <div className="k">
          {reached === 1 ? 'woman' : 'women'} reached care, confirmed by a
          health worker, out of {detected} danger{' '}
          {detected === 1 ? 'sign' : 'signs'} found.
        </div>
      </section>

      <div className="card">
        <h2>How far emergencies got</h2>
        <p className="muted tiny">
          Each bar is the number of emergencies that reached that step.
        </p>
        <div className="funnel" role="list">
          {funnel.map((step, i) => (
            <div className="funnel-step" key={step.stage} role="listitem">
              <div className="funnel-top">
                <span className="funnel-label">
                  {step.stage}
                  {/* Named once, on the first step of each delay. */}
                  {step.delay !== funnel[i - 1]?.delay && DELAY[step.delay] && (
                    <span className="funnel-delay">{DELAY[step.delay]}</span>
                  )}
                </span>
                <span className="funnel-count">
                  <span className="sr-only">cases reached: </span>{step.count}
                </span>
              </div>
              <div className="funnel-track" aria-hidden="true">
                <div className="funnel-bar scaled"
                     style={{ '--at': `${step.count ? Math.max(3, (step.count / top) * 100) : 0}%` }} />
              </div>
              {step.lost > 0 && i > 0 && (
                <div className="funnel-lost">{step.lost} did not get this far</div>
              )}
            </div>
          ))}
        </div>
        {recorded && confirmed > 0 && (
          <p className="funnel-closed">
            <strong>{recorded.count} of {confirmed}</strong> confirmed{' '}
            {confirmed === 1 ? 'emergency has' : 'emergencies have'} an outcome written down by a
            health worker. A case stays open until someone records how it ended, whether or
            not she reached care.
          </p>
        )}
      </div>

      <div className="card">
        <h2>Diet gaps closed</h2>
        <p className="bignum">
          {closed}<span> of {measured}</span>
        </p>
        <div className="funnel-track mb-2" aria-hidden="true">
          <div className="funnel-bar scaled"
               style={{ '--at': `${measured ? (closed / measured) * 100 : 0}%` }} />
        </div>
        <p className="muted tiny">
          Food groups that were missing at one contact and eaten by the next.
        </p>
      </div>

      <div className="card">
        <h2>Reach</h2>
        <table className="table facts">
          <tbody>
            <Row label="Women enrolled" value={data.enrolled} />
            <Row label="Contacted on schedule" value={pct(data.reach_rate)} />
            <Row label="Antenatal contacts completed" value={pct(data.contact_completion)} />
            {data.contacts_not_permitted > 0 && (
              <Row label="Calls waiting for her consent"
                   value={data.contacts_not_permitted} />
            )}
            <Row label="Taking iron and folic acid tablets" value={pct(data.ifa_adherence)} />
            <Row label={`Women eating a varied diet (of ${data.mdd_women_n ?? 0})`}
                 value={pct(data.mdd_women)} />
            <Row label={`Children 6 to 23 months eating a varied diet (of ${data.mdd_children_n ?? 0})`}
                 value={pct(data.mdd_children)} />
          </tbody>
        </table>
        <p className="muted tiny">
          A varied diet is at least five of ten food groups for a woman (the
          MDD-W measure), or five of eight for a child.
          {data.contacts_not_permitted > 0 && (
            <> Calls waiting for consent are to women who have not yet agreed
            to be called. They are not counted as missed.</>
          )}
        </p>
      </div>
    </>
  )
}

const pct = (v) => (v == null ? <span className="muted">Not measured</span> : `${v}%`)

function Row({ label, value }) {
  return (
    <tr>
      <td>{label}</td>
      <td>{value}</td>
    </tr>
  )
}
