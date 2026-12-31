import { useCallback, useEffect, useRef, useState } from 'react'
import { apiUrl, blob, get, isOffline, post, put, upload } from '../api'
import { Empty, Failed, Skeleton } from '../lib/data'
import { LANGUAGES, VOICE_LANGUAGES } from '../lib/languages'
import { blobToWav } from '../lib/wav'
import { toast } from '../components/Toast'
import * as I from '../components/Icons'

// The language workbench.
//
// At the top, the language service: whether it answers, and a bench to try it
// with a sentence or a voice. Below, every line a call says in each language:
// its English, its wording, its voice, and whether that voice is live.
//
// Two rules decide what is on screen. A recorded human take always beats a
// generated one. And a clip a model made is held back from real calls until
// somebody has listened to it and approved it; until then the call says that
// line in English.

const LABEL = Object.fromEntries(LANGUAGES.map(l => [l.key, l.label]))
const nameOf = (key) => LABEL[key] || (key ? key[0].toUpperCase() + key.slice(1) : '')

// The services the server can name, as they are written on this screen. "none"
// is no service at all; "source" and "manual" are English left as it is and
// wording a person typed.
const SERVICE = {
  tekyerema: 'Tekyerema',
  khaya: 'Khaya',
  mms: 'the voice on this server',
}
const NOT_A_SERVICE = ['none', 'source', 'manual']
const serviceName = (key) => SERVICE[key]
  || (key && !NOT_A_SERVICE.includes(key) ? nameOf(key) : null)
const cap = (text) => text[0].toUpperCase() + text.slice(1)

// Where a clip came from. Anything a model made ends in _tts.
const VOICE = {
  recorded: 'Recorded voice',
  shipped: 'Voice supplied with the app',
  tekyerema_tts: 'Machine voice, Tekyerema',
  khaya_tts: 'Machine voice, Khaya',
  mms_tts: 'Machine voice, made on this server',
}

const CATEGORIES = [
  { key: '', label: 'All lines' },
  { key: 'script', label: 'Call script' },
  { key: 'diet', label: 'Diet questions' },
  { key: 'food', label: 'Nutrition advice' },
  { key: 'nutrition', label: 'Anaemia tips' },
]

const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
const count = (n, one, many) => `${n} ${n === 1 ? one : many}`

function listOf(names) {
  try {
    return new Intl.ListFormat('en', { type: 'conjunction' }).format(names)
  } catch {
    return names.join(', ')
  }
}

// What went wrong, as a sentence. The server's reasons on this screen are
// written for the person holding the microphone, so they are shown as they
// are; a bare status code is not.
function reason(e, fallback) {
  if (isOffline(e)) return 'No connection. This needs the server. Try again when you have signal.'
  const said = typeof e?.message === 'string' ? e.message : ''
  const readable = said && ((e?.status >= 400 && e.status < 500) || e?.status === 503)
    && !/failed \(\d+\)|\[object/.test(said)
  return readable ? said : fallback
}

// The one service that would do each job for a language today. Older servers
// send only the lists, so the first entry stands in.
const translatorOf = (l) => l.translator ?? l.translate_routes?.[0] ?? 'none'
const speakerOf = (l) => l.speaker ?? l.routes?.[0] ?? 'none'
const usesTekyerema = (l) => translatorOf(l) === 'tekyerema' || speakerOf(l) === 'tekyerema'
  || (l.routes || []).includes('tekyerema')

// Read without a cache. A saved copy of "the service is reachable" from
// yesterday would be a claim about today.
function useLoad(path) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const seq = useRef(0)

  const reload = useCallback(async ({ quiet = false } = {}) => {
    const mine = ++seq.current
    setState(s => (quiet ? { ...s, loading: true } : { data: null, error: null, loading: true }))
    try {
      const data = await get(path)
      if (mine === seq.current) setState({ data, error: null, loading: false })
    } catch (error) {
      if (mine === seq.current) {
        setState(s => ({ data: quiet ? s.data : null, error, loading: false }))
      }
    }
  }, [path])

  useEffect(() => {
    reload()
    return () => { seq.current += 1 }
  }, [reload])

  return { ...state, reload }
}

function useElapsed(active) {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    if (!active) return undefined
    setSeconds(0)
    const started = Date.now()
    const timer = setInterval(
      () => setSeconds(Math.floor((Date.now() - started) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [active])
  return seconds
}

// The microphone. start() answers with a sentence when it cannot record, and
// the finished take goes to onClip as whatever the browser produced.
function useRecorder({ maxSeconds, onClip }) {
  const [recording, setRecording] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const live = useRef(null)
  const handler = useRef(onClip)
  handler.current = onClip

  useEffect(() => () => {
    const now = live.current
    if (!now) return
    live.current = null
    clearInterval(now.timer)
    now.recorder.onstop = null
    try { now.recorder.stop() } catch { /* already stopped */ }
    now.stream.getTracks().forEach(t => t.stop())
  }, [])

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      return 'This browser cannot record. Upload a WAV file instead.'
    }
    let stream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      return 'The microphone is blocked or missing. Allow it in the browser, or upload a WAV file.'
    }
    const recorder = new MediaRecorder(stream)
    const chunks = []
    const started = Date.now()
    const timer = setInterval(() => {
      const s = Math.floor((Date.now() - started) / 1000)
      setSeconds(s)
      if (s >= maxSeconds && recorder.state === 'recording') recorder.stop()
    }, 250)
    recorder.ondataavailable = e => { if (e.data?.size) chunks.push(e.data) }
    recorder.onstop = () => {
      clearInterval(timer)
      stream.getTracks().forEach(t => t.stop())
      live.current = null
      setRecording(false)
      handler.current(new Blob(chunks, { type: recorder.mimeType }))
    }
    live.current = { recorder, stream, timer }
    recorder.start()
    setSeconds(0)
    setRecording(true)
    return null
  }

  function stop() {
    const now = live.current
    if (now && now.recorder.state === 'recording') now.recorder.stop()
  }

  return { recording, seconds, start, stop }
}

// A recording as WAV, or null when it cannot be made into one. A browser
// records WebM, which neither a phone line nor the language service can read.
async function asWav(recording) {
  const out = await blobToWav(recording)
  if (out.converted) return out.blob
  // A file that is already WAV goes as it is.
  const head = new Uint8Array(await recording.slice(0, 4).arrayBuffer())
  return String.fromCharCode(...head) === 'RIFF' ? recording : null
}

function wavUrl(base64, type) {
  const binary = atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
  return URL.createObjectURL(new Blob([bytes], { type: type || 'audio/wav' }))
}

// One clip at a time: starting a second stops the first.
let sounding = null
function hush(next) {
  if (sounding && sounding !== next) sounding.pause()
  sounding = next
}

// Where a line stands. A machine-made clip of wording nobody has approved is
// held back from real calls, unless the server has been set to let it through.
function stateOf(phrase, allowUnreviewed) {
  const machine = /_tts$/.test(phrase.audio_source || '')
  const unreviewed = machine && phrase.status !== 'reviewed'
  const held = Boolean(phrase.audio_url)
    && (phrase.held_back ?? (unreviewed && !allowUnreviewed))
  const badge = !phrase.audio_url
    ? { label: phrase.translated ? 'No voice yet' : 'Not translated', tone: '' }
    : held ? { label: 'Awaiting review', tone: 'amber' } : { label: 'Live', tone: 'green' }
  return { machine, unreviewed, held, badge, stale: phrase.status === 'stale' }
}

export default function Voice() {
  const [language, setLanguage] = useState(VOICE_LANGUAGES[0].key)
  const [category, setCategory] = useState('script')
  const [onlyHeld, setOnlyHeld] = useState(false)

  const status = useLoad('/api/language/status')
  const phrases = useLoad(`/api/language/phrases?language=${language}`
    + (category ? `&category=${category}` : ''))

  // The server says which languages exist. They keep the order they are
  // offered in everywhere else; anything new goes on the end. Until the
  // server has answered, the list the enrolment form uses stands in.
  const reported = status.data?.languages || []
  // On the public demo the sign-in is published, so nothing here may be changed.
  const locked = Boolean(status.data?.public_demo)
  const offered = VOICE_LANGUAGES.map(l => l.key)
  const keys = reported.length
    ? [...offered.filter(k => reported.some(l => l.language === k)),
       ...reported.map(l => l.language).filter(k => !offered.includes(k))]
    : offered

  useEffect(() => {
    if (reported.length && !keys.includes(language)) setLanguage(keys[0])
  }, [status.data])

  const here = reported.find(l => l.language === language)
  const allow = Boolean(here?.allow_unreviewed_audio)
  const refresh = () => {
    phrases.reload({ quiet: true })
    status.reload({ quiet: true })
  }

  const rows = phrases.data?.phrases || []
  const held = rows.filter(p => stateOf(p, allow).held)
  const shown = onlyHeld ? held : rows

  return (
    <>
      <p className="muted">
        The language service, and every line a call says in each language.
      </p>

      {status.data ? (
        <Service status={status.data} checking={status.loading}
                 onCheck={() => status.reload({ quiet: true })} />
      ) : status.error ? (
        <Failed error={status.error} onRetry={() => status.reload()} />
      ) : <Skeleton rows={2} />}

      {locked && (
        <div className="notice with-icon mt-3" role="note">
          <I.Info size={18} />
          <span>
            This is the public demo, so changing the wording or the voice is switched off here:
            one visitor could change it for the next. You can still listen to every clip and try
            the service above. Run Mabia on your own computer to approve, re-word or record.
          </span>
        </div>
      )}

      <h2 className="band-head">What a call says</h2>
      <div className="chips mb-3" role="group" aria-label="Language">
        {keys.map(k => (
          <button key={k} type="button" className="chip"
                  aria-pressed={language === k}
                  onClick={() => setLanguage(k)}>{nameOf(k)}</button>
        ))}
      </div>

      {here && (
        <LanguagePane key={language} here={here} name={nameOf(language)}
                      onDone={refresh} locked={locked} />
      )}

      <div className="chips voice-filter" role="group" aria-label="Lines to show">
        {CATEGORIES.map(c => (
          <button key={c.key} type="button" className="chip"
                  aria-pressed={category === c.key}
                  onClick={() => setCategory(c.key)}>{c.label}</button>
        ))}
        <span className="spacer" />
        <button type="button" className="chip" aria-pressed={onlyHeld}
                onClick={() => setOnlyHeld(v => !v)}>
          Awaiting review<span className="chip-n">{held.length}</span>
        </button>
      </div>

      {phrases.loading && !phrases.data ? <Skeleton rows={4} />
        : !phrases.data ? <Failed error={phrases.error} onRetry={() => phrases.reload()} />
        : (
          <div className="card">
            {shown.length === 0 ? (
              onlyHeld
                ? <Empty title="Nothing is awaiting review">
                    Every clip in this group is live, or still to be made.
                  </Empty>
                : <Empty title="No lines here">This group has no lines yet.</Empty>
            ) : (
              <div className="list">
                {shown.map(p => (
                  <PhraseRow key={p.id} phrase={p} allow={allow} locked={locked}
                             language={nameOf(language)} onChange={refresh} />
                ))}
              </div>
            )}
          </div>
        )}
    </>
  )
}

/* ------------------------------------------------------ the language service */

function Service({ status, checking, onCheck }) {
  const service = status.tekyerema || {}
  const languages = status.languages || []
  const covers = languages.filter(usesTekyerema).map(l => nameOf(l.language))
  const state = !service.configured ? { label: 'Not connected', tone: '' }
    : service.reachable ? { label: 'Reachable', tone: 'green' }
    : { label: 'Not answering', tone: 'amber' }

  return (
    <section className="card" aria-label="Language service">
      <div className="card-head">
        <I.Globe size={17} />
        <h2>Tekyerema</h2>
        <span className="spacer" />
        <span className={`badge ${state.tone}`} role="status">{state.label}</span>
      </div>
      <div className="card-body">
        <p className="muted measure">
          Our own translation and speech service, used ahead of any other.
          {covers.length > 0 && ` It covers ${listOf([...covers, 'English'])}.`}
        </p>

        {!service.configured && (
          <div className="notice info with-icon">
            <I.Info size={18} />
            <div>
              This server is not connected to it. Set <code>TEKYEREMA_URL</code> on
              the host to switch it on.
            </div>
          </div>
        )}

        {service.configured && !service.reachable && (
          <div className="notice warn with-icon">
            <I.Info size={18} />
            <div>
              It did not answer just now. It sleeps when unused and can take
              up to 40 seconds to wake.
              {service.error && <div className="tiny mt-1">{String(service.error)}</div>}
              <div>
                <button className="small mt-2" onClick={onCheck} disabled={checking}>
                  {checking ? <span className="spin" /> : <I.Refresh size={15} />}
                  Check again
                </button>
              </div>
            </div>
          </div>
        )}

        {service.configured && <Bench status={status} />}
      </div>
    </section>
  )
}

// Try the service: a sentence in, its translation and speech out; then a
// voice in, and what was heard out. Nothing here is stored.
function Bench({ status }) {
  const languages = status.languages || []
  const choices = [
    ...languages.filter(l => translatorOf(l) !== 'none' || speakerOf(l) !== 'none')
      .map(l => l.language),
    'english',
  ]
  const [language, setLanguage] = useState(choices[0])
  const [text, setText] = useState('How are you feeling today?')
  const [saying, setSaying] = useState(false)
  const [said, setSaid] = useState(null)
  const [hearing, setHearing] = useState(false)
  const [heard, setHeard] = useState(null)
  const sayRun = useRef(0)
  const hearRun = useRef(0)
  const file = useRef(null)
  const waitedToSay = useElapsed(saying)
  const waitedToHear = useElapsed(hearing)
  const mic = useRecorder({ maxSeconds: 15, onClip: hear })

  const name = nameOf(language)
  const entry = languages.find(l => l.language === language)
  const canHear = language === 'english' || Boolean(entry && usesTekyerema(entry))

  // The spoken line is held in memory; let it go when it is replaced.
  useEffect(() => () => {
    if (said?.audio?.startsWith('blob:')) URL.revokeObjectURL(said.audio)
  }, [said])

  function choose(next) {
    sayRun.current += 1
    hearRun.current += 1
    setLanguage(next)
    setSaid(null); setHeard(null); setSaying(false); setHearing(false)
  }

  async function say(e) {
    e.preventDefault()
    const line = text.trim()
    if (!line) return
    const mine = ++sayRun.current
    setSaying(true); setSaid(null)
    try {
      const out = await post('/api/language/preview?text=' + encodeURIComponent(line)
        + `&language=${language}&speak=true`)
      if (mine !== sayRun.current) return
      const audio = out.audio_b64 ? wavUrl(out.audio_b64, out.audio_type)
        : out.audio_url ? apiUrl(out.audio_url) : null
      setSaid({
        translated: out.translated || '',
        error: out.translated ? null : (out.error || 'The line could not be translated.'),
        warning: out.warning || null,
        by: serviceName(out.provider),
        audio,
        spokenBy: serviceName(out.audio_provider),
        silent: audio || out.warning ? null : (out.audio_error || 'No speech came back.'),
      })
    } catch (err) {
      if (mine === sayRun.current) {
        setSaid({ error: reason(err, 'The language service did not answer. Try again in a minute.') })
      }
    } finally {
      if (mine === sayRun.current) setSaying(false)
    }
  }

  async function hear(recording) {
    const mine = ++hearRun.current
    setHearing(true); setHeard(null)
    try {
      const wav = await asWav(recording)
      if (mine !== hearRun.current) return
      if (!wav) {
        setHeard({ error: 'That could not be read as a WAV recording. Choose a WAV file, or try another browser.' })
        return
      }
      const out = await upload('/api/language/hear', wav, 'voice.wav', { language })
      if (mine === hearRun.current) setHeard({ text: (out.text || '').trim() })
    } catch (err) {
      if (mine === hearRun.current) {
        setHeard({ error: reason(err, 'The recording could not be heard. Try again in a minute.') })
      }
    } finally {
      if (mine === hearRun.current) setHearing(false)
    }
  }

  async function record() {
    setHeard(null)
    const problem = await mic.start()
    if (problem) setHeard({ error: problem })
  }

  function pick(e) {
    const chosen = e.target.files?.[0]
    e.target.value = ''
    if (chosen) hear(chosen)
  }

  return (
    <div className="bench">
      <h3>Try it</h3>
      <div className="field">
        <label htmlFor="bench-language">Language</label>
        <select id="bench-language" value={language} disabled={mic.recording}
                onChange={e => choose(e.target.value)}>
          {choices.map(k => <option key={k} value={k}>{nameOf(k)}</option>)}
        </select>
      </div>

      <div className="grid g2">
        <form onSubmit={say}>
          <div className="field">
            <label htmlFor="bench-text">A sentence in English</label>
            <textarea id="bench-text" rows={2} maxLength={300} value={text}
                      onChange={e => setText(e.target.value)} />
          </div>
          <button className="primary" disabled={saying || !text.trim()}>
            <I.Speaker size={16} /> Translate and speak
          </button>

          {saying && (
            <Waiting seconds={waitedToSay}
                     onStop={() => { sayRun.current += 1; setSaying(false) }}>
              Translating and speaking.
            </Waiting>
          )}
          {said && (
            <div className="bench-out" role="status">
              {said.translated && <div className="phrase-local">{said.translated}</div>}
              {(said.by || said.spokenBy) && (
                <div className="meta">
                  {[said.by && `Translated by ${said.by}`,
                    said.spokenBy && `${said.by ? 'spoken' : 'Spoken'} by ${said.spokenBy}`]
                    .filter(Boolean).join(' · ')}
                </div>
              )}
              {said.audio && <audio controls autoPlay src={said.audio} />}
              {said.error && <div className="notice bad">{said.error}</div>}
              {said.warning && (
                <div className="notice warn">
                  This translation was turned down and not spoken: {said.warning}
                </div>
              )}
              {said.translated && said.silent && (
                <div className="notice warn">It was not spoken. {said.silent}</div>
              )}
            </div>
          )}
        </form>

        <div>
          <fieldset className="choices">
            <legend>Say something in {name}, and see what it hears</legend>
            <div className="row wrap">
              {mic.recording ? (
                <button type="button" className="primary" onClick={mic.stop}>
                  <I.Stop size={16} /> Stop <span className="num">{clock(mic.seconds)}</span>
                </button>
              ) : (
                <button type="button" onClick={record} disabled={hearing || !canHear}
                        aria-label={`Record your voice in ${name}`}>
                  <I.Record size={16} /> Record
                </button>
              )}
              <button type="button" onClick={() => file.current?.click()}
                      disabled={hearing || mic.recording || !canHear}>
                <I.Upload size={16} /> Choose a WAV file
              </button>
              <input ref={file} type="file" accept=".wav,audio/wav,audio/x-wav"
                     hidden onChange={pick} />
            </div>
            <p className="help">
              {canHear ? 'A few seconds is enough; recording stops by itself after 15. Your clip is sent to the language service to be written down, and Mabia does not keep it.'
                       : `Tekyerema cannot hear ${name}.`}
            </p>
          </fieldset>

          {hearing && (
            <Waiting seconds={waitedToHear}
                     onStop={() => { hearRun.current += 1; setHearing(false) }}>
              Listening.
            </Waiting>
          )}
          {heard && (
            <div className="bench-out" role="status">
              {heard.error ? <div className="notice bad">{heard.error}</div>
                : heard.text ? (
                  <>
                    <div className="meta">It heard</div>
                    <div className="phrase-local">{heard.text}</div>
                  </>
                ) : <div className="notice info">It heard no words. Try again, closer to the microphone.</div>}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

// The service can take several seconds, and up to 40 when it has been
// asleep. The wait is shown, counted, and can be walked away from.
function Waiting({ seconds, onStop, children }) {
  return (
    <div className="waiting" role="status">
      <span className="spin" aria-hidden="true" />
      <span className="grow">
        {children}
        {seconds >= 6 && ' The service can take up to 40 seconds when it has been asleep.'}
        {' '}<span className="num muted" aria-hidden="true">{clock(seconds)}</span>
      </span>
      <button type="button" className="quiet small" onClick={onStop}>Stop waiting</button>
    </div>
  )
}

/* ------------------------------------------------------------- one language */

function LanguagePane({ here, name, onDone, locked }) {
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState(null)
  const seconds = useElapsed(busy === 'translate' || busy === 'speak')

  const translator = serviceName(translatorOf(here))
  const speaker = serviceName(speakerOf(here))
  const heldBack = here.held_back ?? 0
  const live = Math.max(0, (here.with_audio ?? 0) - heldBack)
  const spoken = Math.round(here.core_playable_coverage ?? here.core_coverage ?? 0)
  const tooLong = speakerOf(here) === 'khaya' ? (here.too_long || []).length : 0

  const who = translator && speaker
    ? (translator === speaker ? `${cap(translator)} translates ${name} and speaks it.`
                              : `${cap(translator)} translates ${name}. ${cap(speaker)} speaks it.`)
    : translator ? `${cap(translator)} translates ${name}. No service can speak it, so each line needs a recorded voice.`
    : speaker ? `No service can translate ${name}, so a speaker types the wording. ${cap(speaker)} speaks it.`
    : `No service can translate or speak ${name}. A speaker types the wording and records the voice.`

  async function run(action) {
    setBusy(action); setNote(null)
    try {
      const out = await post(`/api/language/${action}?language=${here.language}`)
      setNote(action === 'translate' ? afterTranslating(out) : afterSpeaking(out))
      onDone()
    } catch (e) {
      setNote({ tone: 'bad', text: reason(e, action === 'translate'
        ? 'The lines were not translated. Try again.'
        : 'The voice clips were not made. Try again.') })
    } finally { setBusy('') }
  }

  // What a speaker takes away to record: each line with no voice, the wording
  // to read, and the file name to save it under.
  async function recordingList() {
    setBusy('list'); setNote(null)
    try {
      const out = await get(`/api/language/recording-pack?language=${here.language}`)
      const items = out.items || []
      if (!items.length) {
        setNote({ tone: 'info', text: 'Every line already has a voice.' })
        return
      }
      const cell = (value) => {
        const text = String(value ?? '')
        // A sheet must show a line as text, never run it as a formula.
        return `"${(/^[=+\-@]/.test(text) ? `'${text}` : text).replace(/"/g, '""')}"`
      }
      const sheet = [
        ['File name', 'English', `Read this in ${name}`],
        ...items.map(i => [i.filename, i.english,
          /^\(needs translation/.test(i.to_read || '') ? 'Not translated yet' : i.to_read]),
      ].map(row => row.map(cell).join(',')).join('\r\n')
      const url = URL.createObjectURL(
        new Blob(['\ufeff' + sheet], { type: 'text/csv;charset=utf-8' }))
      const link = document.createElement('a')
      link.href = url
      link.download = `recording-list-${here.language}.csv`
      document.body.appendChild(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e) {
      setNote({ tone: 'bad', text: reason(e, 'The recording list could not be fetched. Try again.') })
    } finally { setBusy('') }
  }

  return (
    <section className="card" aria-label={name}>
      <div className="row">
        <h2>{name}</h2>
        <span className="spacer" />
        <span className={`badge ${spoken >= 90 ? 'green' : spoken >= 40 ? 'amber' : ''}`}>
          Speaks {spoken}% of a call
        </span>
      </div>
      <p className="muted">{who}</p>

      <div className="counts">
        <div className="count">
          <div className="n">{here.translated ?? 0}</div>
          <div className="l">of {here.total ?? 0} lines translated</div>
        </div>
        <div className="count green">
          <div className="n">{live}</div>
          <div className="l">voice clips live</div>
        </div>
        <div className={`count ${heldBack > 0 ? 'amber' : ''}`}>
          <div className="n">{heldBack}</div>
          <div className="l">awaiting review</div>
        </div>
        <div className="count">
          <div className="n">{here.needs_recording ?? 0}</div>
          <div className="l">with no voice</div>
        </div>
      </div>

      {heldBack > 0 && (
        <div className="notice info with-icon">
          <I.Info size={18} />
          <div>
            {count(heldBack, 'machine-made clip is', 'machine-made clips are')} waiting
            for someone to listen and approve. Until then a real call says{' '}
            {heldBack === 1 ? 'that line' : 'those lines'} in English.
          </div>
        </div>
      )}
      {here.allow_unreviewed_audio && (
        <div className="notice warn">
          This server is set to play machine-made clips on calls before anyone
          has approved them.
        </div>
      )}
      {here.stale > 0 && (
        <div className="notice info">
          {count(here.stale, 'line has', 'lines have')} new English wording and
          {here.stale === 1 ? ' needs' : ' need'} translating again.
        </div>
      )}
      {tooLong > 0 && (
        <div className="notice info">
          {count(tooLong, 'line is', 'lines are')} too long for Khaya to speak
          as one clip. Shorten the English and translate again.
        </div>
      )}

      <div className="row wrap mt-3">
        {!locked && translator && (
          <button onClick={() => run('translate')} disabled={!!busy}>
            {busy === 'translate' ? <span className="spin" /> : <I.Globe size={16} />}
            Translate missing lines
          </button>
        )}
        {!locked && speaker && (
          <button onClick={() => run('speak')} disabled={!!busy}>
            {busy === 'speak' ? <span className="spin" /> : <I.Speaker size={16} />}
            Make voice clips
          </button>
        )}
        {here.needs_recording > 0 && (
          <button className="quiet" onClick={recordingList} disabled={!!busy}>
            {busy === 'list' ? <span className="spin" /> : <I.Download size={16} />}
            Download recording list
          </button>
        )}
      </div>

      {(busy === 'translate' || busy === 'speak') && (
        <div className="waiting" role="status">
          <span className="grow">
            Working through the lines. This can take a few minutes, and the
            rest of the screen stays usable.{' '}
            <span className="num muted" aria-hidden="true">{clock(seconds)}</span>
          </span>
        </div>
      )}
      {note && <div className={`notice ${note.tone}`} role="status">{note.text}</div>}
    </section>
  )
}

function afterTranslating(out) {
  const done = out.translated || 0
  const why = out.errors?.[0] || out.note || ''
  if (done > 0) {
    return {
      tone: out.failed ? 'warn' : 'ok',
      text: `Translated ${count(done, 'line', 'lines')}.`
        + (out.remaining ? ` ${out.remaining} still to do.` : '')
        + (out.failed && why ? ` ${why}` : ''),
    }
  }
  if (out.failed || out.note) {
    return { tone: 'bad', text: `No lines were translated. ${why}`.trim() }
  }
  return { tone: 'info', text: 'Nothing was waiting to be translated.' }
}

function afterSpeaking(out) {
  const made = out.generated || 0
  if (made > 0) {
    return {
      tone: out.failed ? 'warn' : 'ok',
      text: `Made ${count(made, 'voice clip', 'voice clips')}.`
        + (out.failed ? ` ${count(out.failed, 'line', 'lines')} could not be spoken.` : ''),
    }
  }
  if (out.failed || out.note) {
    return { tone: 'bad', text: `No voice clips were made. ${out.note || ''}`.trim() }
  }
  return { tone: 'info', text: 'Every translated line already has a voice.' }
}

/* ----------------------------------------------------------------- one line */

function PhraseRow({ phrase, allow, language, onChange, locked }) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [playing, setPlaying] = useState(false)
  const [fetching, setFetching] = useState(false)
  const player = useRef(null)
  const fetched = useRef(null)
  const alive = useRef(true)
  const file = useRef(null)
  const mic = useRecorder({ maxSeconds: 60, onClip: (take) => send(take, false) })
  const state = stateOf(phrase, allow)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; player.current?.pause() }
  }, [])

  // A clip fetched for this row is let go of when the row shows a different
  // one, and when the row goes.
  const forget = () => {
    if (fetched.current) URL.revokeObjectURL(fetched.current)
    fetched.current = null
  }
  useEffect(() => forget, [phrase.listen_url, phrase.audio_source, phrase.audio_bytes])

  function sound(src) {
    const audio = new Audio(src)
    audio.onpause = () => setPlaying(false)
    audio.onended = () => { setPlaying(false); if (src === fetched.current) forget() }
    audio.onerror = () => {
      setPlaying(false)
      if (src === fetched.current) forget()
      setError('This clip could not be played.')
    }
    hush(audio)
    player.current = audio
    setPlaying(true)
    audio.play().catch(e => {
      setPlaying(false)
      // Stopped before it began: nothing went wrong.
      if (e?.name === 'AbortError') return
      // Some browsers will not start sound after a wait. The clip is kept, so
      // a second press plays it at once.
      setError(e?.name === 'NotAllowedError' && src === fetched.current
        ? 'The clip is ready. Press Play again to hear it.'
        : 'This clip could not be played.')
    })
  }

  async function play() {
    if (playing) { player.current?.pause(); return }
    setError('')

    // A server that gives no address to listen at has every clip in public.
    // The public address stays the same when a clip is replaced, so the size
    // goes on the end to stop the browser playing the take it remembers.
    if (!phrase.listen_url) {
      sound(`${apiUrl(phrase.audio_url)}?v=${phrase.audio_bytes || 0}`)
      return
    }

    // A machine clip awaiting review is kept off its public address, so that
    // no real call can be handed one. It is fetched here with the session.
    if (!fetched.current) {
      setFetching(true)
      try {
        const url = URL.createObjectURL(await blob(phrase.listen_url))
        if (!alive.current) { URL.revokeObjectURL(url); return }
        fetched.current = url
      } catch (e) {
        if (alive.current) setError(reason(e, 'This clip could not be fetched. Try again.'))
        return
      } finally {
        if (alive.current) setFetching(false)
      }
    }
    sound(fetched.current)
  }

  async function approve() {
    setBusy('approve'); setError('')
    try {
      await put(`/api/language/phrases/${phrase.id}`,
                { translated_text: phrase.translated, reviewed: true })
      toast('Approved. This line now plays on calls.')
      onChange()
    } catch (e) {
      setError(reason(e, 'The approval was not saved. Try again.'))
    } finally { setBusy('') }
  }

  async function save() {
    const wording = text.trim()
    if (!wording) return
    setBusy('save'); setError('')
    try {
      await put(`/api/language/phrases/${phrase.id}`,
                { translated_text: wording, reviewed: true })
      // The server retires a machine clip of wording that has changed.
      const retired = state.machine && Boolean(phrase.audio_url)
        && wording !== (phrase.translated || '').trim()
      setEditing(false)
      toast(retired ? 'Wording saved. Its machine clip no longer matches and was retired.'
                    : 'Wording saved.')
      onChange()
    } catch (e) {
      setError(reason(e, 'The wording was not saved. Try again.'))
    } finally { setBusy('') }
  }

  async function send(take, isFile) {
    setBusy('send'); setError('')
    try {
      // A browser records WebM, which a phone line cannot play. A file
      // somebody chose goes as it is, and the server says if it cannot use it.
      const clip = isFile ? take : await asWav(take)
      if (!clip) {
        setError('This browser could not turn the recording into a WAV file. Upload a WAV file instead.')
        return
      }
      await upload(`/api/language/phrases/${phrase.id}/audio`, clip, `${phrase.key}.wav`)
      toast('Recording saved. It is live on calls.')
      onChange()
    } catch (e) {
      setError(reason(e, 'The recording was not saved. Try again.'))
    } finally { setBusy('') }
  }

  async function record() {
    setError('')
    const problem = await mic.start()
    if (problem) setError(problem)
  }

  function pick(e) {
    const chosen = e.target.files?.[0]
    e.target.value = ''
    if (chosen) send(chosen, true)
  }

  return (
    <article className="phrase">
      <div className="phrase-top">
        <code className="phrase-key">{phrase.key}</code>
        <span className="spacer" />
        {state.stale && <span className="badge amber">English changed</span>}
        <span className={`badge ${state.badge.tone}`}>{state.badge.label}</span>
      </div>

      <div className="phrase-english">{phrase.english}</div>

      {editing ? (
        <div className="phrase-edit">
          <label htmlFor={`wording-${phrase.id}`}>Wording in {language}</label>
          <textarea id={`wording-${phrase.id}`} rows={2} value={text} autoFocus
                    onChange={e => setText(e.target.value)} />
          <div className="row">
            <button className="primary small" onClick={save}
                    disabled={busy === 'save' || !text.trim()}>
              {busy === 'save' && <span className="spin" />} Save wording
            </button>
            <button className="small" onClick={() => setEditing(false)}>Cancel</button>
          </div>
        </div>
      ) : phrase.translated && <div className="phrase-local">{phrase.translated}</div>}

      {phrase.error && !phrase.audio_url && (
        <div className="meta">Last attempt: {phrase.error}</div>
      )}
      {error && <div className="error" role="alert">{error}</div>}

      <div className="phrase-acts">
        {phrase.audio_url && (
          <>
            <button className="small" onClick={play} disabled={fetching}
                    aria-label={`${playing ? 'Stop' : 'Play'} ${phrase.key}`}>
              {fetching ? <span className="spin" />
                : playing ? <I.Stop size={15} /> : <I.Play size={15} />}
              {playing ? 'Stop' : 'Play'}
            </button>
            <span className="meta">{VOICE[phrase.audio_source] || 'Voice clip'}</span>
          </>
        )}
        <span className="spacer" />
        {!locked && phrase.audio_url && state.unreviewed && (
          <button className="primary small" onClick={approve} disabled={!!busy}
                  aria-label={`Approve ${phrase.key}`}>
            {busy === 'approve' ? <span className="spin" /> : <I.Check size={15} />}
            Approve
          </button>
        )}
        {!locked && !editing && (
          <button className="quiet small" disabled={!!busy}
                  onClick={() => { setText(phrase.translated || ''); setEditing(true) }}
                  aria-label={`${phrase.translated ? 'Correct the wording of' : 'Add wording for'} ${phrase.key}`}>
            {phrase.translated ? 'Correct wording' : 'Add wording'}
          </button>
        )}
        {locked ? null : mic.recording ? (
          <button className="primary small" onClick={mic.stop}
                  aria-label={`Stop recording ${phrase.key}`}>
            <I.Stop size={15} /> Stop <span className="num">{clock(mic.seconds)}</span>
          </button>
        ) : (
          <button className="quiet small" onClick={record} disabled={!!busy}
                  aria-label={`Record ${phrase.key}`}>
            {busy === 'send' ? <span className="spin" /> : <I.Record size={15} />}
            Record
          </button>
        )}
        {!locked && (
          <button className="quiet small" onClick={() => file.current?.click()}
                  disabled={!!busy || mic.recording}
                  aria-label={`Upload a WAV file for ${phrase.key}`}>
            <I.Upload size={15} /> Upload WAV
          </button>
        )}
        <input ref={file} type="file" accept=".wav,audio/wav,audio/x-wav"
               hidden onChange={pick} />
      </div>
    </article>
  )
}
