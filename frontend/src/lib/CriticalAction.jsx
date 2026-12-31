import { useEffect, useId, useRef, useState } from 'react'
import { isOffline, post } from '../api'

// An action that must never fail silently.
//
//   1. It always says what happened: done, or not done and why.
//   2. It cannot be fired twice: it disables itself while in flight.
//   3. An irreversible action asks for a deliberate hold rather than a tap,
//      because the button sits under a scrolling thumb. The hold is visible (a
//      fill crosses the button), it works from the keyboard (hold Space or
//      Enter), and a press that is too short is answered, not ignored.
//
// Nothing here is queued for later. Offline, it says the action was not sent
// and leaves the button ready to try again.

const TAP_MS = 250       // shorter than this is a tap, not a hold attempt

export default function CriticalAction({
  path, body, label, busyLabel = 'Sending…', doneLabel = 'Done',
  className = 'primary wide', onDone, holdMs = 0, disabled = false,
}) {
  const [state, setState] = useState('idle')   // idle | busy | done | failed
  const [message, setMessage] = useState('')
  const [progress, setProgress] = useState(0)
  const [tooShort, setTooShort] = useState(false)
  const frame = useRef(0)
  const started = useRef(0)
  const hintId = useId()

  useEffect(() => () => cancelAnimationFrame(frame.current), [])

  async function fire() {
    if (disabled || state === 'busy' || state === 'done') return
    setState('busy'); setMessage('')
    try {
      const out = await post(path, body)
      setState('done')
      setMessage(`${doneLabel} at ${new Date().toLocaleTimeString([], {
        hour: '2-digit', minute: '2-digit' })}`)
      navigator.vibrate?.(60)
      onDone?.(out)
    } catch (e) {
      setState('failed')
      setMessage(isOffline(e)
        ? 'No connection, so this was not sent. Try again when you have signal.'
        : e.message)
    }
  }

  function step(now) {
    const p = Math.min(1, (now - started.current) / holdMs)
    setProgress(p)
    if (p >= 1) { frame.current = 0; fire(); setProgress(0); return }
    frame.current = requestAnimationFrame(step)
  }

  function startHold() {
    if (frame.current || disabled || state === 'busy' || state === 'done') return
    setTooShort(false)
    started.current = performance.now()
    frame.current = requestAnimationFrame(step)
  }

  function stopHold() {
    if (!frame.current) return
    cancelAnimationFrame(frame.current)
    frame.current = 0
    const held = performance.now() - started.current
    setProgress(0)
    // Let go early: say so, rather than leaving a button that seems dead.
    if (held >= 0 && held < holdMs) setTooShort(true)
    if (held < TAP_MS) navigator.vibrate?.(20)
  }

  const holding = holdMs > 0
  const busy = state === 'busy'
  const done = state === 'done'
  const pct = Math.round(progress * 100)

  const holdProps = holding ? {
    onPointerDown: (e) => { if (e.button === 0 || e.pointerType !== 'mouse') startHold() },
    onPointerUp: stopHold,
    onPointerLeave: stopHold,
    onPointerCancel: stopHold,
    onContextMenu: (e) => e.preventDefault(),
    onKeyDown: (e) => {
      if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) { e.preventDefault(); startHold() }
    },
    onKeyUp: (e) => { if (e.key === ' ' || e.key === 'Enter') stopHold() },
    'aria-describedby': hintId,
  } : { onClick: fire }

  return (
    <div className="critical">
      <button
        type="button"
        className={`${className} ${holding ? 'holdable' : ''}`}
        disabled={disabled || busy || done}
        aria-busy={busy || undefined}
        {...holdProps}
      >
        {holding && (
          <span className="hold-fill" aria-hidden="true" style={{ '--hold': progress }} />
        )}
        <span className="hold-label">
          {busy && <span className="spin" />}
          {busy ? busyLabel : done ? doneLabel : label}
        </span>
      </button>

      {holding && !done && !busy && (
        <div id={hintId} className={`hold-hint ${tooShort ? 'nudge' : ''}`}
             role={tooShort ? 'status' : undefined}>
          {progress > 0 ? `Keep holding… ${pct}%`
            : tooShort ? 'Hold until it fills'
            : 'Press and hold'}
        </div>
      )}

      {message && (
        <div className={`notice critical-result ${state === 'failed' ? 'bad' : 'ok'}`}
             role="status">
          {message}
        </div>
      )}
    </div>
  )
}

// Confirming an emergency texts her family and rings a driver. It is worded
// the same wherever it appears, so the button never promises less than it does.
export function ConfirmEmergency({ id, onDone }) {
  return (
    <CriticalAction
      path={`/api/emergencies/${id}/validate`}
      label="Confirm and call a driver"
      busyLabel="Calling a driver…"
      doneLabel="Confirmed"
      className="danger wide"
      holdMs={700}
      onDone={onDone} />
  )
}
