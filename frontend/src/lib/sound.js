/**
 * Sound for the demo phones: one audio element for every spoken clip, the
 * browser's own voice for lines that have no recording, and the tones a
 * handset makes by itself (ringing, key presses, a message arriving).
 *
 * Browsers only let a page make sound that a tap started. A call plays its
 * clips seconds after the tap that answered it, so unlockSound() runs inside
 * that tap and everything later goes through the element and audio context it
 * woke.
 */

/** A few samples of silence, enough for the browser to count the element as played. */
const SILENCE =
  'data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA=='

let player = null
let context = null
let unlocked = false
let muted = false
/** Ends whatever is being spoken now; null when nothing is. */
let cut = null

function audioContext() {
  const Ctor = window.AudioContext || window.webkitAudioContext
  if (!Ctor) return null
  if (!context) context = new Ctor()
  if (context.state === 'suspended') context.resume().catch(() => {})
  return context
}

/** Call from a tap or key press, before anything is awaited. */
export function unlockSound() {
  audioContext()
  if (unlocked) return
  unlocked = true
  if (!player) player = new Audio()
  player.src = SILENCE
  player.play().catch((err) => {
    // Not a real tap after all: try again on the next one.
    if (err && err.name === 'NotAllowedError') unlocked = false
  })
  if ('speechSynthesis' in window) {
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(''))
  }
}

export function setMuted(on) {
  muted = Boolean(on)
  if (muted) stopSound()
}

export function isMuted() {
  return muted
}

export function stopSound() {
  if (cut) cut()
  // Leave the unlocking silence to run: stopping it can undo the unlock.
  if (player && !player.src.startsWith('data:')) player.pause()
  if ('speechSynthesis' in window) window.speechSynthesis.cancel()
}

/**
 * One clip, to its end. Resolves 'done', 'stopped' (something else cut in),
 * 'refused' (the browser wants a tap first) or 'failed' (the clip would not load).
 */
export function playClip(url) {
  stopSound()
  if (muted) return Promise.resolve('done')
  if (!player) player = new Audio()
  const audio = player
  return new Promise((resolve) => {
    const finish = (how) => {
      if (cut !== stop) return
      cut = null
      audio.onended = audio.onerror = null
      resolve(how)
    }
    const stop = () => finish('stopped')
    cut = stop
    audio.onended = () => finish('done')
    audio.onerror = () => finish('failed')
    audio.src = url
    audio.play().catch((err) => {
      finish(err && err.name === 'NotAllowedError' ? 'refused' : 'failed')
    })
  })
}

/**
 * Reads a line in the browser's own voice. This is only honest for English:
 * no browser ships a Dagbani or Kusaal voice, so callers use it as the last
 * resort and say so on screen.
 */
export function sayAloud(text, lang = 'en-GB') {
  stopSound()
  if (muted || !('speechSynthesis' in window)) return Promise.resolve('done')
  // Sentence by sentence: some browsers cut a long utterance off part-way.
  const sentences = String(text || '').split(/(?<=[.!?])\s+/).filter(Boolean)
  return new Promise((resolve) => {
    let timer = 0
    const finish = (how) => {
      if (cut !== stop) return
      cut = null
      window.clearTimeout(timer)
      resolve(how)
    }
    const stop = () => finish('stopped')
    cut = stop
    const next = (i) => {
      if (cut !== stop) return
      const line = sentences[i]
      if (!line) return finish('done')
      const words = new SpeechSynthesisUtterance(line)
      words.lang = lang
      let moved = false
      const go = () => {
        if (moved) return
        moved = true
        window.clearTimeout(timer)
        next(i + 1)
      }
      words.onend = words.onerror = go
      // A browser with no voice installed never says it finished.
      timer = window.setTimeout(go, 2000 + line.length * 100)
      window.speechSynthesis.speak(words)
    }
    next(0)
  })
}

/* ── Tones ─────────────────────────────────────────────────────────────── */

function tone(freqs, seconds, { gain = 0.05, type = 'sine', delay = 0 } = {}) {
  const ctx = audioContext()
  if (!ctx || muted) return
  const at = ctx.currentTime + delay
  const level = ctx.createGain()
  // A short fade at each end, so the tone does not click.
  level.gain.setValueAtTime(0, at)
  level.gain.linearRampToValueAtTime(gain, at + 0.012)
  level.gain.setValueAtTime(gain, at + Math.max(0.02, seconds - 0.02))
  level.gain.linearRampToValueAtTime(0, at + seconds)
  level.connect(ctx.destination)
  for (const f of freqs) {
    const osc = ctx.createOscillator()
    osc.type = type
    osc.frequency.value = f
    osc.connect(level)
    osc.start(at)
    osc.stop(at + seconds + 0.02)
  }
}

/** The two frequencies a real keypad sends for each key. */
const DTMF = {
  1: [697, 1209], 2: [697, 1336], 3: [697, 1477],
  4: [770, 1209], 5: [770, 1336], 6: [770, 1477],
  7: [852, 1209], 8: [852, 1336], 9: [852, 1477],
  '*': [941, 1209], 0: [941, 1336], '#': [941, 1477],
}

export function keyTone(key) {
  const pair = DTMF[key]
  if (pair) tone(pair, 0.11, { gain: 0.035 })
}

/** The short tone before a recording starts, as a gateway plays it. */
export function beep() {
  tone([1000], 0.18, { gain: 0.06 })
}

/** Two rising notes: a text message has arrived. */
export function messageTone() {
  tone([880], 0.09, { gain: 0.05 })
  tone([1318], 0.14, { gain: 0.05, delay: 0.11 })
}

/** A call ended or was refused. */
export function endTone() {
  tone([480, 620], 0.22, { gain: 0.03 })
}

/**
 * Rings until the returned function is called. The pattern repeats every
 * 1.4 s, the same period as the handset's shake, so the two stay in step.
 */
export function startRinging() {
  let stopped = false
  const chirp = () => {
    if (stopped) return
    tone([1318], 0.16, { gain: 0.045, type: 'square' })
    tone([1046], 0.16, { gain: 0.045, type: 'square', delay: 0.2 })
    tone([1318], 0.16, { gain: 0.045, type: 'square', delay: 0.4 })
  }
  chirp()
  const timer = window.setInterval(chirp, 1400)
  return () => {
    stopped = true
    window.clearInterval(timer)
  }
}

/* ── Microphone ────────────────────────────────────────────────────────── */

const TICK_MS = 100

/**
 * Records one spoken answer and stops by itself: after `quietMs` of silence
 * once something was said, or with nothing if the speaker has not started
 * within `waitMs`. `done` resolves to a Blob, or null if nothing was said, and
 * rejects if the microphone cannot be used.
 */
export function listen({ quietMs = 1500, waitMs = 8000, maxMs = 20000 } = {}) {
  let ending = null
  let stopNow = null
  const end = (how) => {
    if (!ending) ending = how
    if (stopNow) stopNow()
  }

  const done = (async () => {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    const release = () => stream.getTracks().forEach((track) => track.stop())
    if (ending === 'drop') {
      release()
      return null
    }
    const recorder = new MediaRecorder(stream)
    const chunks = []
    recorder.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data)
    }
    const stopped = new Promise((resolve) => {
      recorder.addEventListener('stop', () => resolve(), { once: true })
    })

    // Loudness, to tell speaking from silence. Without it only a tap or the
    // time limit ends the recording.
    const ctx = audioContext()
    const analyser = ctx ? ctx.createAnalyser() : null
    const source = ctx && analyser ? ctx.createMediaStreamSource(stream) : null
    if (source) source.connect(analyser)
    const samples = new Float32Array(analyser ? analyser.fftSize : 0)
    const started = Date.now()
    let floor = 1
    let loudRun = 0
    let lastLoud = 0

    const timer = window.setInterval(() => {
      const age = Date.now() - started
      if (age > maxMs) return end('keep')
      if (!analyser || ctx.state !== 'running') return
      analyser.getFloatTimeDomainData(samples)
      let sum = 0
      for (const s of samples) sum += s * s
      const level = Math.sqrt(sum / samples.length)
      floor = Math.min(floor, level)
      loudRun = level > Math.max(0.015, Math.min(floor * 3, 0.06)) ? loudRun + 1 : 0
      if (loudRun >= 2) lastLoud = Date.now()
      if (lastLoud && Date.now() - lastLoud > quietMs) end('keep')
      else if (!lastLoud && age > waitMs) end('drop')
    }, TICK_MS)

    stopNow = () => {
      if (recorder.state !== 'inactive') recorder.stop()
    }
    recorder.start()
    if (ending) stopNow()
    await stopped
    window.clearInterval(timer)
    if (source) source.disconnect()
    release()
    if (ending === 'drop' || !chunks.length) return null
    return new Blob(chunks, { type: recorder.mimeType })
  })()

  return { done, finish: () => end('keep'), cancel: () => end('drop') }
}
