// The demo stage's line to the server.
//
// The phones on the demo page are not a mock: every key press goes through the
// same call flow a real handset would reach. Only the network is pretended,
// and these are the routes that pretend it.

import { blob, get, post, upload } from '../api'

const query = (patientId) => (patientId ? `?patient_id=${encodeURIComponent(patientId)}` : '')

export const stage = {
  /** Everything the page shows: the people, their phones, the emergency, what happened. */
  load: (patientId) => get(`/api/simulator/stage${query(patientId)}`),
  /** Get her voice clips ready in the background, so the call does not wait for them. */
  warm: (patientId) => post('/api/simulator/warm', { patient_id: patientId }),
  /** Ring one woman now with her check-in call. */
  call: (patientId) => post('/api/simulator/call', {
    patient_id: patientId, purpose: 'outreach', include_diet: false,
  }),
  /** She flashes the hotline; Mabia rings her straight back. */
  flash: (patientId) => post('/api/simulator/flash', { patient_id: patientId }),
  /** Answer (digit null) or press a key. */
  press: (sessionId, digit) => post('/api/simulator/press', { session_id: sessionId, digit }),
  /**
   * reason: 'declined' | 'hung_up' | 'no_answer'. `answered` says whether
   * somebody the call was put through to picked up; leave it out otherwise.
   */
  hangup: (sessionId, reason, answered) => post('/api/simulator/hangup', {
    session_id: sessionId, reason, ...(answered === undefined ? {} : { answered }),
  }),
  /** The worker's own USSD menu. `text` is everything typed so far, joined by *. */
  ussd: (sessionId, text) => post('/api/simulator/ussd', { session_id: sessionId, text }),
  /**
   * Her answer, spoken instead of pressed. The service recognises it, decides
   * whether it was a yes or a no, and the call carries on as if she had pressed
   * that key. Comes back with the next turn and what was heard.
   */
  say: (sessionId, wav) => upload('/api/simulator/say', wav, 'answer.wav', { session_id: sessionId }),
  /**
   * The same, for a room with no usable microphone: the server speaks the word
   * in her language and puts that clip through the very same recogniser.
   */
  saySample: (sessionId, word) => upload('/api/simulator/say', null, '', { session_id: sessionId, sample: word }),
  /** A message in her own words: written down, translated, and read for danger signs. */
  voiceReport: (patientId, wav) => upload('/api/simulator/voice-report', wav, 'message.wav', { patient_id: patientId }),
  voiceReportSample: (patientId, key) => upload('/api/simulator/voice-report', null, '', { patient_id: patientId, sample: key }),
  /** The sample messages on offer: [{ key, english }]. */
  // Given her language, the list is empty where no voice can read a sample in it.
  voiceSamples: (language) => get('/api/simulator/voice-samples'
    + (language ? `?language=${encodeURIComponent(language)}` : '')),
  /** Put the demo data back to its starting state. */
  reset: () => post('/api/simulator/reset', {}),
}

// Voice clips, fetched once each. The server only gives them to someone signed
// in, which an <audio> element cannot prove, so each is fetched here and kept
// as an object URL. A clip that fails is not remembered: the language service
// may simply have been asleep, and the next call should try again.
const clips = new Map()

// A clip that is not ready yet is made on the first request, which can take a
// while. The call does not wait past this: it reads the line aloud instead.
const CLIP_WAIT_MS = 12000

export function clip(url) {
  if (!url) return Promise.resolve(null)
  if (!clips.has(url)) {
    clips.set(url, blob(url, { timeoutMs: CLIP_WAIT_MS })
      .then((b) => URL.createObjectURL(b))
      .catch(() => { clips.delete(url); return null }))
  }
  return clips.get(url)
}

/** Forget every clip: after a reset the same line may be spoken by a new voice. */
export function forgetClips() {
  for (const pending of clips.values()) {
    pending.then((url) => { if (url) URL.revokeObjectURL(url) })
  }
  clips.clear()
}
