// Words and small pieces the care screens share: what a reason code means,
// how a risk level is named, where an emergency has got to, and the two ways
// a screen says it could not load.

import { isOffline } from '../api'
import * as I from '../components/Icons'

const REASONS = {
  'sign.bleeding': 'Severe vaginal bleeding',
  'sign.convulsions': 'Convulsions or fits',
  'sign.severe_headache': 'Severe headache, blurred vision',
  'sign.reduced_fetal_movement': 'Baby moving much less',
  'sign.water_broken': 'Waters broken without labour',
  'sign.severe_abdominal_pain': 'Severe abdominal pain',
  'sign.difficulty_breathing': 'Difficulty breathing',
  'sign.unconscious': 'Loss of consciousness',
  'sign.fever': 'Fever',
  'sign.swelling': 'Swollen face and hands',
  'sign.severe_vomiting': 'Persistent vomiting',
  'sign.painful_urination': 'Painful urination',
  'sign.no_fetal_movement_mild': 'Baby moving a little less',
  'muac.mother_low': 'Her arm measurement is low',
  'muac.child_moderate': 'Child’s arm measurement is low',
  'muac.child_severe': 'Child severely malnourished',
  'diet.persistently_low': 'Poor diet twice running',
  'ifa.not_adherent': 'Not taking iron tablets',
  'contact.unreachable': 'No answer three times',
  'access.remote': 'Far from care on a poor road',
  'access.unknown': 'Distance to care not recorded',
  'access.slow': 'A long way from care',
  'emergency.open': 'Emergency still open',
  'hotline.nurse_unreachable': 'Could not reach a nurse',
  'call.hotline_unfinished': 'Rang the hotline, no answers taken',
  'call.hotline_unfinished_shared_phone':
    'Someone on this shared phone rang the hotline',
}

// A code nobody has written a label for is still shown in words.
export function inWords(code) {
  const words = String(code ?? '').split('.').pop().replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export const reasonLabel = (code) => REASONS[code] || inWords(code)

// Risk, in the words and the pill every screen uses.
export const RISK = {
  red: { pill: 'high', word: 'High risk' },
  amber: { pill: 'medium', word: 'Medium risk' },
  green: { pill: 'low', word: 'Low risk' },
}

// Where an open emergency has got to.
const EMERGENCY_STATE = {
  pending_validation: 'Waiting for you to confirm',
  validated: 'Confirmed',
  dispatching: 'Calling drivers',
  transporting: 'A driver is on the way',
  no_transport: 'No driver could come',
  arrived: 'She has arrived at the facility',
}

export const emergencyState = (status) =>
  EMERGENCY_STATE[status] || inWords(status || 'open')

// Today as the server writes a date, so two dates compare as text.
export function todayISO() {
  const d = new Date()
  const two = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
}

// A part of a screen that did not load: one line, and a way to try again.
export function LoadFailed({ what, error, onRetry }) {
  return (
    <div className="loadfail" role="alert">
      <I.Info size={16} />
      <span>
        Could not load {what}.{isOffline(error) && ' There is no connection.'}
      </span>
      <button type="button" className="small" onClick={() => onRetry()}
              aria-label={`Try loading ${what} again`}>
        Try again
      </button>
    </div>
  )
}

// What is on screen is an older copy: say so, and offer to try again.
export function Stale({ onRetry }) {
  return (
    <div className="notice warn with-icon mb-3" role="status">
      <I.Info size={18} />
      <span className="grow">Could not refresh. This is the last copy saved on this phone.</span>
      <button type="button" className="small" onClick={() => onRetry()}>Refresh</button>
    </div>
  )
}
