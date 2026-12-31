import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { isOffline, login } from '../api'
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

export default function Login() {
  const navigate = useNavigate()
  const location = useLocation()
  const [phone, setPhone] = useState(
    () => localStorage.getItem('mabia.lastPhone') || '')
  const [pin, setPin] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [showPin, setShowPin] = useState(false)
  const expired = Boolean(location.state?.expired)

  useEffect(() => { document.title = 'Sign in · Mabia AI' }, [])

  async function submit(e) {
    e.preventDefault()
    setBusy(true); setError('')
    try {
      await login(phone.trim(), pin.trim())
      localStorage.setItem('mabia.lastPhone', phone.trim())
      navigate('/dashboard', { replace: true })
    } catch (err) {
      setError(isOffline(err)
        ? 'No connection. Signing in needs a network the first time.'
        : err.message)
    } finally { setBusy(false) }
  }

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
        <form className="auth-box pane" onSubmit={submit}>
          <Brand className="brand-m" />

          <h2>Sign in</h2>
          <p className="muted mb-3">
            Use the phone number and PIN your supervisor gave you.
          </p>

          {expired && !error && (
            <div className="notice mb-3" role="status">
              You were signed out because this session ended. Sign in again to carry on.
            </div>
          )}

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

          {error && <div className="notice bad mb-2" role="alert">{error}</div>}

          <button className="primary wide mt-2" disabled={busy} aria-busy={busy}>
            {busy ? <span className="spin" /> : 'Sign in'}
          </button>

          {import.meta.env.DEV && (
            <div className="auth-dev tiny muted">
              <strong>This build only.</strong> Every demo worker uses PIN <code>1234</code>.<br />
              <code>020 000 0001</code> Fatima Abdulai, CHPS worker<br />
              <code>020 000 0002</code> Dawuda Mardia, nutrition officer<br />
              <code>020 000 0003</code> Sister Ayisha, on-call nurse
            </div>
          )}
        </form>
      </section>
    </main>
  )
}
