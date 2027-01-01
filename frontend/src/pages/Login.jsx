import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { api, isOffline, login } from '../api'
import { roleName } from '../lib/roles.js'
import * as I from '../components/Icons'

function Brand({ className = '' }) {
  return (
    <span className={`brand ${className}`}>
      <span className="rail-mark"><I.Logo size={38} /></span>
      <span className="rail-name">
        Mabia AI
        <span>Care Network</span>
      </span>
    </span>
  )
}

const initials = (name) => (name || '').split(/\s+/).filter(Boolean)
  .slice(0, 2).map(word => word[0]).join('').toUpperCase()

// What each demo worker is for, in a line. A visitor choosing between four
// names needs to know what she will see, not the job title alone.
const SEES = {
  cho: 'Her caseload and the emergencies waiting for her',
  nutrition_officer: 'How households are eating, and who needs a visit',
  nurse: 'Who is on the way to the facility, and why',
}

// Where each one lands: the screen that role is for.
const LANDS = { nurse: '/visits/facility' }

// One of each role is enough to look around with. Two nurses on the list
// made a visitor choose between two doors into the same room.
function oneOfEach(workers) {
  const seen = new Set()
  return workers.filter(worker => !seen.has(worker.role) && seen.add(worker.role))
}

// A server that is still waking answers nothing, or a gateway error. It is
// asked again after each of these waits before the page gives up on it.
const ASK_AGAIN_AFTER = [2000, 4000, 8000, 12000]

// Whether this site was the public demo the last time it answered. It lets a
// returning visitor see "Try the demo" at once while the server wakes.
const DEMO_SITE = 'mabia.demoSite'
function wasDemo() {
  try { return localStorage.getItem(DEMO_SITE) === '1' } catch { return false }
}
function rememberDemo(open) {
  try {
    if (open) localStorage.setItem(DEMO_SITE, '1')
    else localStorage.removeItem(DEMO_SITE)
  } catch { /* private mode: nothing to remember with */ }
}

export default function Login() {
  const navigate = useNavigate()
  const location = useLocation()
  const [phone, setPhone] = useState(
    () => localStorage.getItem('mabia.lastPhone') || '')
  const [pin, setPin] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')          // '', 'form', or a demo phone
  const [showPin, setShowPin] = useState(false)
  const [roster, setRoster] = useState(null)    // the public demo's workers
  const [asking, setAsking] = useState(true)    // until the server has said which site this is
  const [known] = useState(wasDemo)
  const [waking, setWaking] = useState(false)
  const [ownNumber, setOwnNumber] = useState(false)
  const expired = Boolean(location.state?.expired)

  useEffect(() => { document.title = 'Sign in · Mabia AI' }, [])

  // The hosted demo sleeps when nobody is using it, and the first request
  // after that takes most of a minute. Said out loud, that is a short wait;
  // unsaid, it is a sign-in button that appears to do nothing.
  //
  // Until the server has answered, the page does not know whether this is
  // the public demo. It must not guess "sign in": a judge who opens the link
  // while the server sleeps would be asked for a number and a PIN she was
  // never given. So it waits, says it is waiting, and keeps the sign-in form
  // one tap away for a worker who has one.
  useEffect(() => {
    let alive = true
    const slow = setTimeout(() => { if (alive) setWaking(true) }, 2500)
    async function ask() {
      for (let attempt = 0; ; attempt += 1) {
        try {
          const found = await api('/api/demo/roster', { auth: false })
          if (!alive) return
          const open = Boolean(found?.workers?.length)
          if (open) setRoster(found)
          rememberDemo(open)
          break
        } catch (err) {
          if (!alive) return
          // A 404 is an answer: this is not the public demo.
          if (err?.status >= 400 && err?.status < 500) { rememberDemo(false); break }
          if (attempt >= ASK_AGAIN_AFTER.length || navigator.onLine === false) break
          await new Promise(resolve => setTimeout(resolve, ASK_AGAIN_AFTER[attempt]))
          if (!alive) return
        }
      }
      clearTimeout(slow)
      setWaking(false)
      setAsking(false)
    }
    ask()
    return () => { alive = false; clearTimeout(slow) }
  }, [])

  function explain(err) {
    setError(isOffline(err)
      ? 'No connection. Signing in needs a network the first time.'
      : err.message)
  }

  async function submit(e) {
    e.preventDefault()
    setBusy('form'); setError('')
    try {
      await login(phone.trim(), pin.trim())
      localStorage.setItem('mabia.lastPhone', phone.trim())
      navigate('/dashboard', { replace: true })
    } catch (err) { explain(err) } finally { setBusy('') }
  }

  async function enter(worker, to, mark = worker.phone) {
    setBusy(mark); setError('')
    try {
      await login(worker.phone, roster.pin)
      navigate(to, { replace: true })
    } catch (err) { explain(err) } finally { setBusy('') }
  }

  const demo = Boolean(roster)
  const lead = roster?.workers?.[0]
  // A worker who has signed in here with her own number is shown the form at
  // once: this is her programme's site, and the answer will say so.
  const returning = Boolean(localStorage.getItem('mabia.lastPhone')) && !known
  const pending = asking && !demo && !returning
  const inviting = demo || (pending && known)

  return (
    <main className="auth on-wall">
      <section className="auth-story">
        <Brand />
        <div>
          <div className="eyebrow">For community health workers</div>
          <h1>Silence is never mistaken for safety.</h1>
          <p>
            Mabia calls pregnant women in their own language on any phone, and
            puts every danger sign in front of a person who decides.
          </p>
        </div>
        <ol className="auth-steps">
          <li><b>Deciding</b> A danger sign reported by phone reaches you at once.</li>
          <li><b>Reaching</b> Drivers nearby are rung in turn until one accepts.</li>
          <li><b>Receiving</b> The facility knows she is coming before she arrives.</li>
        </ol>
      </section>

      <section className="auth-form">
        <div className="auth-box pane">
          <Brand className="brand-m" />

          {inviting ? (
            <>
              <h2>Try the demo</h2>
              <p className="muted mb-3">
                No account needed. This is a practice caseload, and everything
                on it is made up.
              </p>
            </>
          ) : pending ? (
            <>
              <h2>Opening Mabia</h2>
              <p className="muted mb-3">One moment.</p>
            </>
          ) : (
            <>
              <h2>Sign in</h2>
              <p className="muted mb-3">
                Use the phone number and PIN your supervisor gave you.
              </p>
            </>
          )}

          {expired && !error && (
            <div className="notice mb-3" role="status">
              You were signed out because this session ended. Sign in again to carry on.
            </div>
          )}

          {waking && !demo && (
            <div className="notice info mb-3 with-icon" role="status">
              <span className="spin" />
              <span>
                Waking the server. It sleeps when nobody is using it, and the
                first visit takes up to a minute.
                {pending && ' This page opens by itself when it is ready.'}
              </span>
            </div>
          )}

          {pending && (
            <div className="auth-demo">
              {known && (
                <button type="button" className="primary wide" disabled aria-busy="true">
                  <span className="spin" /> Watch a call happen
                </button>
              )}
              <button type="button" className="quiet small auth-own"
                      aria-expanded={ownNumber}
                      onClick={() => setOwnNumber(v => !v)}>
                {ownNumber ? 'Hide the sign-in form' : 'Sign in with a number and PIN'}
              </button>
            </div>
          )}

          {demo && (
            <div className="auth-demo">
              <button type="button" className="primary wide"
                      disabled={Boolean(busy)} aria-busy={busy === 'stage'}
                      onClick={() => enter(lead, '/demo', 'stage')}>
                {busy === 'stage' ? <span className="spin" /> : <I.Mobile size={18} />}
                Watch a call happen
              </button>
              <p className="tiny muted auth-demo-note">
                Four phones on one screen: a mother, her health worker, a
                driver and her family.
              </p>

              <div className="auth-or"><span>or look around as</span></div>

              <ul className="auth-who">
                {oneOfEach(roster.workers).map(worker => (
                  <li key={worker.phone}>
                    <button type="button" disabled={Boolean(busy)}
                            aria-busy={busy === worker.phone}
                            onClick={() => enter(worker, LANDS[worker.role] || '/dashboard')}>
                      <span className="avatar">{initials(worker.name)}</span>
                      <span className="auth-who-text">
                        <span>
                          <strong>{worker.name}</strong>
                          <span className="tiny muted"> · {roleName(worker.role)}</span>
                        </span>
                        {SEES[worker.role] && (
                          <span className="tiny auth-who-sees">{SEES[worker.role]}</span>
                        )}
                      </span>
                      {busy === worker.phone
                        ? <span className="spin" />
                        : <I.ArrowRight size={18} />}
                    </button>
                  </li>
                ))}
              </ul>

              {error && <div className="notice bad mt-2" role="alert">{error}</div>}

              <button type="button" className="quiet small auth-own"
                      aria-expanded={ownNumber}
                      onClick={() => setOwnNumber(v => !v)}>
                {ownNumber ? 'Hide the sign-in form' : 'Sign in with a number and PIN'}
              </button>
            </div>
          )}

          {((!demo && !pending) || ownNumber) && (
            <form onSubmit={submit} className={demo || pending ? 'auth-own-form' : ''}>
              <div className="field">
                <label htmlFor="phone">Phone number</label>
                <input id="phone" type="tel" inputMode="tel" value={phone}
                       placeholder="020 000 0000" autoComplete="username"
                       onChange={e => setPhone(e.target.value)} />
                <div className="help">
                  Type it however you write it: 020, +233, or with spaces.
                </div>
              </div>

              <div className="field">
                <label htmlFor="pin">PIN</label>
                <div className="pin-wrap">
                  <input id="pin" type={showPin ? 'text' : 'password'} inputMode="numeric"
                         value={pin} autoComplete="current-password"
                         onChange={e => setPin(e.target.value)} />
                  <button type="button" aria-pressed={showPin}
                          aria-label={showPin ? 'Hide PIN' : 'Show PIN'}
                          onClick={() => setShowPin(v => !v)}>
                    {showPin ? 'Hide' : 'Show'}
                  </button>
                </div>
              </div>

              {error && !demo && <div className="notice bad mb-2" role="alert">{error}</div>}

              <button className={`${demo || pending ? '' : 'primary '}wide mt-2`}
                      disabled={Boolean(busy)} aria-busy={busy === 'form'}>
                {busy === 'form' ? <span className="spin" /> : 'Sign in'}
              </button>
            </form>
          )}

          {import.meta.env.DEV && !demo && !pending && (
            <div className="auth-dev tiny muted">
              <strong>This build only.</strong> Every demo worker uses PIN <code>1234</code>.<br />
              <code>020 000 0001</code> Fatima Abdulai, CHPS worker<br />
              <code>020 000 0002</code> Dawuda Mardia, nutrition officer<br />
              <code>020 000 0003</code> Sister Ayisha, on-call nurse
            </div>
          )}
        </div>
      </section>
    </main>
  )
}
