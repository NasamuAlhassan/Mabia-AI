import { useId } from 'react'

// A feature phone, drawn rather than photographed.
//
// The women this service calls do not own smartphones, and neither do most of
// the drivers. So the demo stands on the handset they do own: a keypad, two
// soft keys, a call key, an end key and a small monochrome screen. Everything
// is sized in em, so one font-size on the root scales the whole object and
// four of them fit side by side on a laptop.

const KEYS = [
  ['1', ''], ['2', 'ABC'], ['3', 'DEF'],
  ['4', 'GHI'], ['5', 'JKL'], ['6', 'MNO'],
  ['7', 'PQRS'], ['8', 'TUV'], ['9', 'WXYZ'],
  ['*', ''], ['0', '+'], ['#', ''],
]

/** The four-bar waveform shown on the screen while the far end is speaking. */
export function WaveBars() {
  return (
    <span className="lcd-wave" aria-hidden="true">
      <i /><i /><i /><i />
    </span>
  )
}

function SignalBars() {
  return (
    <span className="lcd-signal" aria-hidden="true">
      <i /><i /><i /><i />
    </span>
  )
}

function SoftKey({ soft, side }) {
  if (!soft) return <span className={`hs-soft hs-soft-${side} hs-blank`} aria-hidden="true" />
  return (
    <button type="button" className={`hs-soft hs-soft-${side}`}
            disabled={soft.disabled} onClick={soft.onClick}>
      {soft.label}
    </button>
  )
}

/**
 * Props:
 *   finish      'graphite' | 'slate' | 'bronze' | 'stone': the colour of the shell
 *   name        whose phone this is, for screen readers ("Hawa's phone")
 *   ringing     the shell shivers and the backlight surges
 *   lit         the screen is awake (dimmer when false)
 *   active      this is the phone the keyboard is talking to
 *   clock       text at the right of the status bar
 *   unread      number of unread messages, shown as a small envelope count
 *   softLeft, softRight   { label, onClick, disabled }
 *   onCall, onEnd, onOk   the green key, the red key, the centre key
 *   callLabel, endLabel   what those keys do right now, for screen readers
 *   onKey       called with the key's character
 *   keysLive    whether the keypad does anything right now
 *   onSelect    called when the phone is clicked or focused
 */
export default function Handset({
  finish = 'graphite', name, ringing = false, lit = true, active = false,
  clock, unread = 0, softLeft, softRight,
  onCall, onEnd, onOk, callLabel = 'Call', endLabel = 'End',
  onKey, keysLive = false, onSelect, children,
}) {
  const hintId = useId()
  return (
    <div className={`handset ${ringing ? 'is-ringing' : ''} ${active ? 'is-active' : ''}`}
         data-finish={finish} role="group" aria-label={name}
         onPointerDown={onSelect} onFocusCapture={onSelect}>
      <div className="hs-shell">
        <div className="hs-ear" aria-hidden="true" />

        <div className="hs-bezel">
          <div className={`lcd ${lit ? '' : 'is-dim'}`}>
            <div className="lcd-status">
              <span className="lcd-net"><SignalBars /> GH 2G</span>
              <span className="lcd-right">
                {unread > 0 && <span className="lcd-unread" aria-label={`${unread} unread`}>{unread}</span>}
                {clock}
              </span>
            </div>
            <div className="lcd-body" role="region" aria-label={`${name}, screen`}>
              <div aria-live="polite" aria-atomic="true">{children}</div>
            </div>
          </div>
        </div>

        <div className="hs-softs">
          <SoftKey soft={softLeft} side="left" />
          <SoftKey soft={softRight} side="right" />
        </div>

        <div className="hs-callrow">
          <button type="button" className="hs-call" disabled={!onCall} onClick={onCall}
                  aria-label={callLabel}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h3l1.6 4-2 1.4a12 12 0 0 0 5 5l1.4-2 4 1.6v3a2 2 0 0 1-2.2 2A16 16 0 0 1 3 6.2 2 2 0 0 1 5 4z" /></svg>
          </button>
          <button type="button" className="hs-ok" disabled={!onOk} onClick={onOk}
                  aria-label="OK">
            <span aria-hidden="true">OK</span>
          </button>
          <button type="button" className="hs-end" disabled={!onEnd} onClick={onEnd}
                  aria-label={endLabel}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 13.5c5-4.6 13-4.6 18 0l-1.8 2.6-3.6-1.3-.4-2.3a9 9 0 0 0-6.4 0l-.4 2.3-3.6 1.3z" /></svg>
          </button>
        </div>

        <span id={hintId} className="sr-only">Keypad</span>
        <div className="hs-keys" role="group" aria-labelledby={hintId}>
          {KEYS.map(([digit, letters]) => (
            <button key={digit} type="button" className="hs-key"
                    disabled={!keysLive || !onKey}
                    aria-label={letters ? `${digit} ${letters}` : digit}
                    onClick={() => onKey?.(digit)}>
              <b data-key={digit}>{digit}</b>
              {letters && <small aria-hidden="true">{letters}</small>}
            </button>
          ))}
        </div>

        <div className="hs-mic" aria-hidden="true" />
      </div>
    </div>
  )
}
