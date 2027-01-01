import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { isOffline, post } from '../api'
import { useData, Empty, Failed, Skeleton } from '../lib/data'
import { REGIONS } from '../lib/regions'
import Tabs from '../components/Tabs'
import * as I from '../components/Icons'

// The nutrition officer's screen.
//
// Direction of travel is the whole clinical question: a child at 12.2 cm on
// the way up and one at 12.2 cm on the way down are different children, and a
// single number cannot say which. So this is a list of trajectories, sorted by
// who is falling fastest rather than alphabetically.

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
                'August', 'September', 'October', 'November', 'December']

export default function Nutrition() {
  const caseload = useData('/api/worklist/nutrition', { interval: 30000 })
  const [tab, setTab] = useState('caseload')

  return (
    <>
      <Tabs quiet label="Nutrition" value={tab} onChange={setTab} items={[
        { key: 'caseload', label: 'Who needs attention' },
        { key: 'bench', label: 'What we would advise' },
      ]} />

      {tab === 'caseload' ? <Caseload state={caseload} /> : <Bench />}
    </>
  )
}

function Caseload({ state }) {
  if (state.loading && !state.data) return <Skeleton rows={4} />
  if (!state.data) return <Failed error={state.error} onRetry={state.reload} />

  const rows = state.data.patients || []
  const concerns = rows.filter(r => r.concern)
  const rest = rows.filter(r => !r.concern)

  return (
    <>
      <p className="muted">
        Arm measurement (MUAC) over time, and how varied the diet is: the food
        groups eaten the day before, out of ten for a woman and eight for a
        child.
      </p>

      <h2 className="band-head">
        Needs attention{concerns.length > 0 && ` · ${concerns.length}`}
      </h2>
      {concerns.length === 0 ? (
        <div className="card">
          <Empty title="Nobody is falling behind">
            Every measured mother and child is above the line.
          </Empty>
        </div>
      ) : concerns.map(r => <Trajectory key={r.id} row={r} />)}

      {rest.length > 0 && (
        <details className="fold stable">
          <summary><I.Chevron size={14} /> {rest.length} stable</summary>
          {rest.map(r => <Trajectory key={r.id} row={r} />)}
        </details>
      )}
    </>
  )
}

// The food groups of the two diet scores, in words a worker would say. The
// codes are the backend's (data/foods.py); a code not listed here is shown
// with its underscores taken out, never as a raw code.
const FOOD_GROUP = {
  grains: 'grains and tubers',
  pulses: 'beans and peas',
  nuts_seeds: 'nuts and seeds',
  pulses_nuts_seeds: 'beans, nuts and seeds',
  dairy: 'milk',
  flesh: 'meat and fish',
  eggs: 'eggs',
  dark_leafy: 'dark green leaves',
  vita_fruit_veg: 'vitamin A fruits and vegetables',
  other_veg: 'other vegetables',
  other_fruit: 'other fruits',
  other_fruit_veg: 'other fruits and vegetables',
  breastmilk: 'breast milk',
}
const foodGroup = (code) => FOOD_GROUP[code] || String(code).replace(/_/g, ' ')

function Trajectory({ row }) {
  const child = row.child_series || []
  const mother = row.mother_series || []
  const forWoman = row.mdd_instrument === 'mdd_w'
  const missing = row.mdd_missing || []

  return (
    <article className="person" data-edge={row.concern ? 'amber' : undefined}>
      <div className="row">
        <Link className="name" to={`/patients/${row.id}`}>{row.name}</Link>
        <span className="spacer" />
        {row.mdd_score != null && (
          <span className={`badge ${row.mdd_score >= 5 ? 'green' : 'amber'}`}>
            {forWoman ? 'Diet' : 'Child’s diet'} {row.mdd_score} of {forWoman ? 10 : 8}
          </span>
        )}
      </div>
      <div className="meta">{row.community}</div>

      {child.length > 0 && (
        <Series label="Child’s arm" values={child} trend={row.child_trend}
                thresholds={[11.5, 12.5]}
                caption="Lines at 11.5 and 12.5 cm. Below 12.5 is a concern, below 11.5 is severe." />
      )}
      {mother.length > 0 && (
        <Series label="Mother’s arm" values={mother} trend={row.mother_trend}
                thresholds={[23]}
                caption="Line at 23 cm. Below it is a concern." />
      )}

      {row.ifa_adherent === false && (
        <div className="why">Not taking her iron and folic acid tablets.</div>
      )}
      {missing.length > 0 && (
        <div className="why muted tiny">
          Not eaten: {missing.slice(0, 4).map(foodGroup).join(', ')}
          {missing.length > 4 && ` and ${missing.length - 4} more`}
        </div>
      )}
    </article>
  )
}

// The readings along a line, oldest at the top, with the line where concern
// starts drawn across it. Plain elements: no chart library on a phone that
// loads over 2G.
function Series({ label, values, trend, thresholds, caption }) {
  const low = Math.min(...thresholds, ...values) - 1
  const high = Math.max(...thresholds, ...values) + 1
  const at = (v) => `${((v - low) / (high - low)) * 100}%`
  const latest = values[values.length - 1]
  const concern = latest < Math.max(...thresholds)
  const falling = trend != null && trend < 0

  return (
    <div className="spark">
      <div className="spark-head">
        <strong>{label}</strong>
        <span>{latest} cm</span>
        {trend != null && trend !== 0 && (
          <span className={`spark-trend ${falling ? 'down' : 'up'}`}>
            {falling ? <I.TrendDown size={14} /> : <I.TrendUp size={14} />}
            <span className="sr-only">{falling ? 'down' : 'up'}</span>
            {Math.abs(trend)} cm
          </span>
        )}
      </div>
      <div className="spark-line" role="img"
           aria-label={`${label}: ${values.join(' then ')} centimetres`}>
        {thresholds.map(t => (
          <i key={t} className="spark-mark" style={{ '--at': at(t) }} />
        ))}
        {values.map((v, i) => (
          <i key={i} style={{ '--at': at(v), '--i': i }}
             className={`spark-dot ${i === values.length - 1
               ? (concern ? 'last low' : 'last') : ''}`} />
        ))}
      </div>
      <div className="tiny muted">{caption}</div>
    </div>
  )
}

function Bench() {
  const instruments = useData('/api/nutrition/instruments')
  const [instrument, setInstrument] = useState('mdd_w')
  const [present, setPresent] = useState([])
  const [month, setMonth] = useState(new Date().getMonth() + 1)
  // Empty means "not specified", which the engine answers with only the foods
  // sold and grown everywhere, not with one region's advice by default.
  const [region, setRegion] = useState('')
  const [afford, setAfford] = useState('low')
  const [anaemia, setAnaemia] = useState(false)
  const [result, setResult] = useState(null)
  const [failed, setFailed] = useState(null)
  const [attempt, setAttempt] = useState(0)

  const ready = Boolean(instruments.data)

  useEffect(() => {
    if (!ready) return undefined
    let cancelled = false
    const timer = setTimeout(() => {
      post('/api/nutrition/assess', {
        instrument, present, month, region: region || null, affordability: afford,
        anaemia_focus: anaemia,
      })
        .then(r => { if (!cancelled) { setResult(r); setFailed(null) } })
        .catch(e => {
          if (cancelled) return
          // Never leave advice for different answers on screen looking current.
          setResult(null)
          setFailed(isOffline(e)
            ? 'No connection. The advice will show again when you have signal.'
            : 'The advice could not be worked out just now.')
        })
    }, 350)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [ready, instrument, present, month, region, afford, anaemia, attempt])

  if (instruments.loading && !ready) return <Skeleton rows={3} />
  if (!ready) return <Failed error={instruments.error} onRetry={instruments.reload} />

  const groups = instruments.data[instrument]?.groups || []
  const child = instrument === 'mdd_child'
  const advice = result?.recommendation

  return (
    <>
      <p className="muted">
        Tick what was eaten yesterday to see the advice a call would give. A
        woman is scored on ten food groups (the MDD-W measure), a child on
        eight.
      </p>

      <div className="card">
        <div className="field">
          <label htmlFor="bench-who">Who is this about?</label>
          <select id="bench-who" value={instrument}
                  onChange={e => { setInstrument(e.target.value); setPresent([]) }}>
            <option value="mdd_w">A pregnant or breastfeeding woman</option>
            <option value="mdd_child">A child aged 6 to 23 months</option>
          </select>
        </div>

        <fieldset className="choices">
          <legend>What did {child ? 'the child' : 'she'} eat yesterday?</legend>
          <div className="chips">
            {groups.map(g => (
              <button type="button" key={g.key} className="chip"
                      aria-pressed={present.includes(g.key)}
                      onClick={() => setPresent(p => p.includes(g.key)
                        ? p.filter(x => x !== g.key) : [...p, g.key])}>
                {g.label}
              </button>
            ))}
          </div>
        </fieldset>

        <div className="grid g3 bench-when">
          <div className="field">
            <label htmlFor="bench-month">Month</label>
            <select id="bench-month" value={month} onChange={e => setMonth(+e.target.value)}>
              {MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor="bench-region">Region</label>
            <select id="bench-region" value={region} onChange={e => setRegion(e.target.value)}>
              <option value="">Not specified</option>
              {REGIONS.map(r => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor="bench-afford">What the household can afford</label>
            <select id="bench-afford" value={afford} onChange={e => setAfford(e.target.value)}>
              <option value="low">Little to spare</option>
              <option value="medium">Can sometimes buy</option>
            </select>
          </div>
        </div>

        <div className="field">
          <label className="check">
            <input type="checkbox" checked={anaemia}
                   onChange={e => setAnaemia(e.target.checked)} />
            She may be anaemic (low in iron)
          </label>
        </div>
      </div>

      {failed && (
        <div className="notice bad" role="alert">
          {failed}
          <div>
            <button className="small mt-2" onClick={() => setAttempt(n => n + 1)}>
              Try again
            </button>
          </div>
        </div>
      )}

      {result && (
        <div className="card" role="status"
             data-edge={result.recall.meets_minimum ? 'green' : 'amber'}>
          <div className="row">
            <h2>{result.recall.score} of {result.recall.total} food groups</h2>
            <span className="spacer" />
            <span className={`badge ${result.recall.meets_minimum ? 'green' : 'amber'}`}>
              {result.recall.meets_minimum ? 'Varied enough' : 'Not varied enough'}
            </span>
          </div>

          {advice && (
            <>
              <p className="t-body">{advice.message}</p>
              {advice.why && <p className="muted">{advice.why}</p>}
              {advice.anaemia_tip && (
                <div className="notice warn">{advice.anaemia_tip}</div>
              )}
              {advice.hydration && <p className="muted tiny">{advice.hydration}</p>}

              {advice.food_name && (
                <p className="muted tiny">
                  <strong>{advice.food_name}</strong>
                  {advice.local_names?.dagbani && ` (${advice.local_names.dagbani})`}
                  {advice.reason && ` · ${advice.reason}`}
                  {advice.alternatives?.length > 0 &&
                    ` · or ${advice.alternatives.join(', ')}`}
                </p>
              )}
            </>
          )}
        </div>
      )}

      <p className="muted tiny caveat">A screening measure, not a diagnosis.</p>
    </>
  )
}
