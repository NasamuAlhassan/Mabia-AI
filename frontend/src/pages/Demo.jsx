import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { isOffline, post } from '../api'
import Handset, { WaveBars } from '../components/Handset'
import * as I from '../components/Icons'
import { toast } from '../components/Toast'
import { Failed, Skeleton } from '../lib/data'
import {
  endTone, isMuted, keyTone, messageTone, playClip, sayAloud, setMuted,
  startRinging, stopSound, unlockSound,
} from '../lib/sound'
import { clip, stage } from '../lib/stage'
import { serverTime } from '../lib/time.js'

// The demo phones.
//
// Four handsets on one page: the mother's, the health worker's, a driver's and
// a family member's. They are not a mock. Starting a call rings her phone
// through the same call flow a real network would reach, each key goes to the
// same handler, and what happens next (the alert, the texts, the driver being
// rung) is the service doing what it does. Only the network is pretended, so
// showing the whole thing costs nothing.

const ORDER = ['mother', 'worker', 'driver', 'family']
const SLOTS = {
  mother: { role: 'Mother', finish: 'graphite', hears: 'She hears' },
  worker: { role: 'Health worker', finish: 'slate', hears: 'She hears' },
  driver: { role: 'Driver', finish: 'bronze', hears: 'The driver hears' },
  family: { role: 'Family', finish: 'stone', hears: 'They hear' },
}
const PURPOSE = {
  outreach: 'Health check-in',
  hotline: 'Calling you back',
  driver: 'Emergency transport',
  nurse: 'Nurse line',
}
const VOICE = {
  live: 'An approved clip: a real call plays this same recording.',
  waiting: 'A machine voice, waiting for a worker to approve it. Until then a real call reads this line in English.',
  browser: 'No clip in this language yet, so your browser is reading the English.',
}
const SERVICE = { tekyerema: 'Tekyerema', khaya: 'Khaya', mms: 'MMS' }
const PICK = 'mabia.demo.patient'
const RING_OUT_MS = 45000
// Pressing a key returns its own answer, so the page only polls to notice the
// other phones: often while something is happening, seldom when nothing is.
const POLL_BUSY_MS = 1200
const POLL_IDLE_MS = 3500

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const two = (n) => String(n).padStart(2, '0')
const mmss = (seconds) => `${two(Math.floor(seconds / 60))}:${two(seconds % 60)}`
const hhmm = (value) => {
  const at = value ? new Date(serverTime(value)) : new Date()
  return Number.isNaN(at.getTime()) ? '' : `${two(at.getHours())}:${two(at.getMinutes())}`
}
// Two ways of writing one number: the last nine digits are what identify it.
const sameNumber = (a, b) => {
  const tail = (n) => String(n || '').replace(/\D/g, '').slice(-9)
  return Boolean(tail(a)) && tail(a) === tail(b)
}
const say = (error) => (isOffline(error) ? 'No connection to the server.' : error?.message || 'That did not work.')

function useClock() {
  const [now, setNow] = useState(() => hhmm())
  useEffect(() => {
    const timer = setInterval(() => setNow(hhmm()), 15000)
    return () => clearInterval(timer)
  }, [])
  return now
}

/* ── One phone ─────────────────────────────────────────────────────────── */

function DemoPhone({
  slot, phone, active, onSelect, refresh, answered, onAnswered, register, clock,
  onFlash, openedAt, patch, bridge, onBridge, children,
}) {
  const meta = SLOTS[slot]

  // What this phone is showing. A slot can change hands (a second driver is
  // rung when the first declines), but never in the middle of a call.
  const [shown, setShown] = useState(phone)
  const [phase, setPhase] = useState('idle')        // idle | connecting | incall | ended
  const [live, setLive] = useState(null)            // { sessionId, turn, startedAt, caller, purpose }
  const [speaking, setSpeaking] = useState(-1)
  const [voice, setVoice] = useState(null)
  const [elapsed, setElapsed] = useState(0)
  const [view, setView] = useState('home')          // home | inbox | ussd
  const [seen, setSeen] = useState(null)
  const [msgAt, setMsgAt] = useState(0)
  const [ussd, setUssd] = useState(null)
  const finished = useRef(new Set())
  const refused = useRef(new Set())
  const pressing = useRef(false)

  useEffect(() => {
    if (phone.phone === shown.phone || phase === 'idle') setShown(phone)
  }, [phone, phase, shown.phone])

  useEffect(() => {
    setSeen(null); setView('home'); setMsgAt(0); setUssd(null)
  }, [shown.phone])

  const call = shown.call
  const messages = shown.messages || []
  const ringing = Boolean(call?.ringing) && phase === 'idle'
    && !answered.has(call.session_id) && !finished.current.has(call.session_id)

  // Put through: her call has dialled this phone. `patch` says so; once this
  // phone answers, `bridge` (kept by the stage) says the two are talking.
  const talking = Boolean(patch && bridge && bridge.slot === slot && bridge.sessionId === patch.sessionId)
  const patchRinging = Boolean(patch) && !bridge && phase === 'idle' && !call
    && !refused.current.has(patch.sessionId)
  // And from her side: the call this phone is on has been answered by them.
  const through = Boolean(live && bridge && bridge.sessionId === live.sessionId)

  const finish = useCallback((sessionId) => {
    if (sessionId) finished.current.add(sessionId)
    stopSound()
    endTone()
    setSpeaking(-1)
    setPhase('ended')
    setTimeout(() => { setPhase('idle'); setLive(null); setVoice(null) }, 1800)
    refresh()
  }, [refresh])

  // A call that was already under way when the page opened: pick it up where
  // it is. And a call the server has ended that this phone still thinks is
  // live (the far end hung up): put the phone down.
  useEffect(() => {
    if (pressing.current) return
    if (call && !call.ringing && !live && phase === 'idle' && !finished.current.has(call.session_id)) {
      setLive({
        sessionId: call.session_id, caller: call.caller, purpose: call.purpose,
        startedAt: serverTime(call.started_at) || Date.now(),
        turn: call.turn ? { ...call.turn, quiet: true } : null,
      })
      setPhase('incall')
    } else if (!call && live && phase === 'incall' && !live.turn?.ended) {
      finish(live.sessionId)
    }
  }, [call, live, phase, finish])

  // Speak the turn: each part in order, in her language where there is a clip.
  const turn = live?.turn
  useEffect(() => {
    if (!turn || turn.quiet) return undefined
    let cancelled = false
    const parts = turn.parts || []
    parts.forEach((part) => { if (part.audio_url) clip(part.audio_url) })
    ;(async () => {
      for (let i = 0; i < parts.length; i += 1) {
        if (cancelled) return
        const part = parts[i]
        setSpeaking(i)
        const url = await clip(part.audio_url)
        if (cancelled) return
        let how = 'failed'
        if (url) {
          setVoice(part.held_back ? 'waiting' : 'live')
          how = await playClip(url)
        }
        if (how === 'failed' || how === 'refused') {
          setVoice('browser')
          how = await sayAloud(part.english || part.text)
        }
        if (how === 'stopped') return
        // With the sound off the lines would flash past: hold each one long
        // enough to be read.
        if (isMuted()) await pause(Math.min(6000, 1200 + (part.english || part.text || '').length * 45))
      }
      if (cancelled) return
      setSpeaking(-1)
      if (turn.ended) finish(live.sessionId)
    })()
    return () => { cancelled = true }
  }, [turn]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (phase !== 'incall' || !live) return undefined
    const tick = () => setElapsed(Math.max(0, Math.round((Date.now() - live.startedAt) / 1000)))
    tick()
    const timer = setInterval(tick, 1000)
    return () => clearInterval(timer)
  }, [phase, live])

  useEffect(() => {
    if (!talking) return undefined
    const started = Date.now()
    setElapsed(0)
    const timer = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [talking])

  // Nobody answers: after a while the network gives up, as a real one does,
  // and the service does whatever it does next (rings the next driver, or
  // counts a missed check-in).
  useEffect(() => {
    if (!ringing) return undefined
    const sessionId = call.session_id
    const timer = setTimeout(() => {
      finished.current.add(sessionId)
      stage.hangup(sessionId, 'no_answer').catch(() => {}).finally(refresh)
    }, RING_OUT_MS)
    return () => clearTimeout(timer)
  }, [ringing, call?.session_id, refresh])

  // Text messages: the ones already here when the page opened are old news; a
  // new one sounds the tone and comes up on the screen.
  const ids = messages.map((m) => m.id).join(',')
  useEffect(() => {
    const now = ids ? ids.split(',') : []
    if (seen === null) {
      // Anything sent before this page opened has been read already.
      const old = messages.filter((m) => !(serverTime(m.at) > openedAt)).map((m) => String(m.id))
      setSeen(new Set(old))
      if (old.length < now.length) messageTone()
      return
    }
    if (now.some((id) => !seen.has(id))) messageTone()
  }, [ids]) // eslint-disable-line react-hooks/exhaustive-deps
  const unread = seen ? messages.filter((m) => !seen.has(String(m.id))).length : 0

  // An unread text comes up on the screen by itself, as it does on a real
  // handset, but never over a call: it waits until the phone is free.
  useEffect(() => {
    if (!unread || phase !== 'idle' || view !== 'home' || ringing) return undefined
    const timer = setTimeout(() => {
      setMsgAt(0); setView('inbox'); setSeen(new Set(messages.map((m) => String(m.id))))
    }, 500)
    return () => clearTimeout(timer)
  }, [unread, phase, view, ringing]) // eslint-disable-line react-hooks/exhaustive-deps

  async function answer() {
    if (!ringing) return
    unlockSound()
    const sessionId = call.session_id
    onAnswered(sessionId)
    pressing.current = true
    setPhase('connecting'); setView('home')
    try {
      const out = await stage.press(sessionId, null)
      setLive({ sessionId, turn: out.turn, startedAt: Date.now(), caller: call.caller, purpose: call.purpose })
      setPhase('incall')
    } catch (e) {
      setPhase('idle')
      toast(say(e), 'bad')
    } finally {
      pressing.current = false
      refresh()
    }
  }

  async function press(digit) {
    if (phase !== 'incall' || !live || pressing.current) return
    keyTone(digit)
    stopSound()
    pressing.current = true
    try {
      const out = await stage.press(live.sessionId, digit)
      setLive((was) => (was ? { ...was, turn: out.turn } : was))
    } catch (e) {
      toast(say(e), 'bad')
    } finally {
      pressing.current = false
      refresh()
    }
  }

  function patchAnswer() {
    unlockSound()
    setView('home')
    onBridge({ sessionId: patch.sessionId, slot, name: shown.name })
  }

  // The put-through call ends from this phone: either it was never picked up,
  // or the two have finished talking. Either way her call is over, and the
  // service is told which, because what it does next depends on it.
  async function patchEnd(pickedUp) {
    const sessionId = patch.sessionId
    refused.current.add(sessionId)
    endTone()
    onBridge(null)
    await stage.hangup(sessionId, pickedUp ? 'hung_up' : 'no_answer', pickedUp)
      .catch((e) => toast(say(e), 'bad'))
    refresh()
  }

  async function hangUp() {
    if (patchRinging) {
      await patchEnd(false)
    } else if (talking) {
      await patchEnd(true)
    } else if (ringing) {
      const sessionId = call.session_id
      finished.current.add(sessionId)
      onAnswered(sessionId)
      endTone()
      await stage.hangup(sessionId, 'declined').catch((e) => toast(say(e), 'bad'))
      refresh()
    } else if ((phase === 'incall' || phase === 'connecting') && live) {
      const sessionId = live.sessionId
      const dialled = (live.turn?.connecting || []).length > 0
      onBridge(null)
      await stage.hangup(sessionId, 'hung_up', dialled ? through : undefined).catch(() => {})
      finish(sessionId)
    } else {
      setView('home'); setUssd(null)
    }
  }

  function openInbox() {
    setMsgAt(0); setView('inbox'); setSeen(new Set(messages.map((m) => String(m.id))))
  }
  const nextMessage = () => setMsgAt((i) => (i + 1) % Math.max(1, messages.length))

  async function ussdSend(input) {
    const state = ussd || { session: crypto.randomUUID(), sent: null }
    const text = state.sent === null ? '' : state.sent ? `${state.sent}*${input}` : input
    setUssd({ ...state, busy: true, input: '' })
    try {
      const out = await stage.ussd(state.session, text)
      const screen = String(out.text || '').replace(/^(CON|END)\s*/, '')
      setUssd({ session: state.session, sent: text, screen, ended: Boolean(out.ended), input: '', busy: false })
    } catch (e) {
      setUssd({ ...state, screen: say(e), ended: true, input: '', busy: false })
    }
  }
  function openUssd() {
    setView('ussd'); setUssd(null)
    ussdSend('')
  }

  function key(digit) {
    if (phase === 'incall') { press(digit); return }
    if (view === 'ussd' && ussd && !ussd.ended && !ussd.busy) {
      keyTone(digit)
      setUssd((was) => ({ ...was, input: `${was.input || ''}${digit}`.slice(0, 16) }))
    }
  }
  function green() {
    if (patchRinging) patchAnswer()
    else if (ringing) answer()
    else if (view === 'ussd' && ussd && !ussd.ended && ussd.input) ussdSend(ussd.input)
    else if (view === 'inbox') nextMessage()
  }

  register(slot, { key, green, red: hangUp })

  /* What the screen shows, and what the keys under it mean. */
  let screen
  let softLeft
  let softRight
  let note = null
  const part = turn?.parts?.[speaking >= 0 ? speaking : (turn?.parts?.length || 1) - 1]

  if (patchRinging) {
    screen = (
      <div className="lcd-center">
        <div className="lcd-soft lcd-small">Incoming call</div>
        <div className="lcd-title">{patch.from}</div>
        <div className="lcd-small">Put through by Mabia</div>
      </div>
    )
    softLeft = { label: 'Answer', onClick: patchAnswer }
    softRight = { label: 'Reject', onClick: () => patchEnd(false) }
    note = { label: 'Put through', text: `Mabia has put ${patch.from} straight through to this phone. Press the green key to answer.` }
  } else if (talking) {
    screen = (
      <div className="lcd-center">
        <div className="lcd-soft lcd-small">Talking with</div>
        <div className="lcd-title">{patch.from}</div>
        <div className="lcd-small">{mmss(elapsed)}</div>
      </div>
    )
    softRight = { label: 'End', onClick: () => patchEnd(true) }
    note = { label: 'Talking', text: 'On a real line the two of them are now speaking to each other. Press End to hang up.' }
  } else if (ringing) {
    screen = (
      <div className="lcd-center">
        <div className="lcd-soft lcd-small">Incoming call</div>
        <div className="lcd-clock">{call.caller || 'Mabia'}</div>
        <div className="lcd-small">{PURPOSE[call.purpose] || 'Mabia'}</div>
      </div>
    )
    softLeft = { label: 'Answer', onClick: answer }
    softRight = { label: 'Reject', onClick: hangUp }
    note = { label: 'Ringing', text: 'Press the green key on the phone to answer.' }
  } else if (phase === 'connecting') {
    screen = <div className="lcd-center lcd-soft">Connecting</div>
    softRight = { label: 'End', onClick: hangUp }
  } else if (phase === 'incall') {
    const options = (turn?.options || []).map((o) => `${o.digit} ${o.label}`).join('   ')
    // The call has dialled someone else in (a nurse, a driver). On a real
    // network the two would now be talking; here there is nothing more to press.
    const dialled = speaking < 0 ? (turn?.connecting || []) : []
    screen = (
      <>
        <div className="lcd-row lcd-small">
          <span className="lcd-title">{live.caller || 'Mabia'}</span>
          <span>{speaking >= 0 && <WaveBars />} {mmss(elapsed)}</span>
        </div>
        {dialled.length ? (
          <div className="lcd-text">
            <span className="lcd-soft">{through ? 'Talking with' : 'Connecting'}</span>{'\n'}
            {through ? bridge.name : dialled.map((who) => who.name || who.phone).join('\n')}
          </div>
        ) : <div className="lcd-text">{part?.text || ''}</div>}
        {turn?.expects === 'digit' && options && <div className="lcd-foot"><span>{options}</span></div>}
      </>
    )
    softRight = { label: 'End', onClick: hangUp }
    if (dialled.length) {
      note = through
        ? { label: 'Talking', text: `She is speaking with ${bridge.name}. Either of them can hang up.` }
        : { label: 'Put through', text: `Mabia is ringing ${dialled.map((who) => who.name || who.phone).join(', ')} for her. Answer on that phone, or let it ring out.` }
    } else if (part) note = { label: meta.hears, text: part.english || part.text, voice: VOICE[voice] }
  } else if (phase === 'ended') {
    screen = (
      <div className="lcd-center">
        <div className="lcd-title">Call ended</div>
        <div className="lcd-small lcd-soft">{mmss(elapsed)}</div>
      </div>
    )
  } else if (view === 'inbox') {
    const message = messages[Math.min(msgAt, messages.length - 1)]
    screen = message ? (
      <>
        <div className="lcd-row lcd-small">
          <span className="lcd-title">From Mabia</span>
          <span>{Math.min(msgAt, messages.length - 1) + 1}/{messages.length}</span>
        </div>
        <div className="lcd-text">{message.body}</div>
        <div className="lcd-foot"><span>{hhmm(message.at)}</span></div>
      </>
    ) : <div className="lcd-center lcd-soft">No messages</div>
    if (messages.length > 1) softLeft = { label: 'Next', onClick: nextMessage }
    softRight = { label: 'Back', onClick: () => setView('home') }
    if (message) note = { label: 'Text message', text: message.body }
  } else if (view === 'ussd') {
    screen = (
      <>
        <div className="lcd-text">{ussd?.busy && !ussd.screen ? 'USSD code running' : ussd?.screen}</div>
        {ussd && !ussd.ended && <div className="lcd-entry">{ussd.input}</div>}
      </>
    )
    if (ussd && !ussd.ended) softLeft = { label: 'Send', onClick: () => ussd.input && ussdSend(ussd.input), disabled: !ussd.input }
    softRight = { label: 'Close', onClick: () => { setView('home'); setUssd(null) } }
    note = { label: 'USSD menu', text: 'Her caseload on any phone, with no data and no app. Type a number, then Send.' }
  } else {
    screen = (
      <div className="lcd-center">
        <div className="lcd-clock">{clock}</div>
        <div className="lcd-small">{unread ? `${unread} new ${unread === 1 ? 'message' : 'messages'}` : shown.name}</div>
      </div>
    )
    softLeft = { label: 'Messages', onClick: openInbox, disabled: !messages.length }
    if (slot === 'mother') softRight = { label: 'Flash', onClick: onFlash }
    if (slot === 'worker') softRight = { label: 'USSD', onClick: openUssd }
  }

  const dialling = view === 'ussd' && ussd && !ussd.ended

  return (
    <div className="phone-slot">
      <Handset finish={meta.finish} name={`${shown.name || meta.role}'s phone`}
               ringing={ringing || patchRinging}
               lit={ringing || patchRinging || talking || phase !== 'idle' || view !== 'home'}
               active={active} onSelect={onSelect} clock={clock} unread={unread}
               softLeft={softLeft} softRight={softRight}
               onCall={ringing || patchRinging || dialling || view === 'inbox' ? green : undefined}
               onEnd={ringing || patchRinging || talking || phase === 'incall' || phase === 'connecting' || view !== 'home' ? hangUp : undefined}
               onOk={dialling || view === 'inbox' ? green : undefined}
               callLabel={ringing || patchRinging ? 'Answer' : 'Send'} endLabel={ringing || patchRinging ? 'Reject' : 'End'}
               onKey={key} keysLive={phase === 'incall' || Boolean(dialling)}>
        {screen}
      </Handset>

      <div className="phone-note pane" aria-live="polite">
        <div className="who">
          <strong>{shown.name || 'Nobody recorded'}</strong>
          <span>{[meta.role, shown.detail].filter(Boolean).join(' · ')}</span>
        </div>
        {note ? (
          <>
            <div className="label">{note.label}</div>
            <p>{note.text}</p>
            {note.voice && <div className="voice">{note.voice}</div>}
          </>
        ) : children}
      </div>
    </div>
  )
}

/* ── The story ─────────────────────────────────────────────────────────── */

const STEPS = [
  'Mabia calls her', 'She answers', 'Worker alerted', 'Worker confirms',
  'Driver accepts', 'Facility ready', 'Outcome',
]

function storyOf(data, closed, answered) {
  const slots = Object.fromEntries((data.phones || []).map((p) => [p.slot, p]))
  const mother = slots.mother || {}
  const driver = slots.driver || {}
  const worker = slots.worker || {}
  const em = data.emergency || closed
  const first = (mother.name || 'her').split(' ')[0]
  const accepted = Boolean(em && (em.dispatches || []).some((d) => d.status === 'accepted'))
  const arrived = Boolean(em && ['arrived', 'closed'].includes(em.status))
  // The page may have been reloaded since the case closed, so what is on the
  // record decides whether the story is over: an outcome written after the
  // last time her phone was rung.
  const newest = (test) => serverTime((data.timeline || []).find(test)?.at) || 0
  const outcomeAt = newest((t) => t.kind === 'outcome')
  const rangAt = newest((t) => t.kind === 'call' && t.slot === 'mother')
  const finished = !data.emergency && !mother.call && Boolean(closed || (outcomeAt && outcomeAt >= rangAt))
  const callDone = Boolean(em || (mother.last_call && !mother.call))
  const done = finished ? STEPS.map(() => true) : [
    Boolean(em || mother.call || mother.last_call),
    callDone,
    Boolean(em),
    Boolean(em && em.validated_at),
    accepted,
    Boolean(em && em.facility_notified_at),
    false,
  ]
  const now = done.findIndex((d) => !d)
  const ringingFor = (p) => p.call?.ringing && !answered.has(p.call.session_id)

  let next
  if (finished) {
    next = { text: 'That is the whole path: a danger sign on a phone call, to a woman in care.', act: 'reset' }
  } else if (ringingFor(mother)) {
    next = { text: `${first}'s phone is ringing. Press its green key to answer.` }
  } else if (mother.call && (mother.call.turn?.connecting || []).length) {
    const names = mother.call.turn.connecting.map((who) => who.name || who.phone).join(', ')
    next = { text: `Mabia is putting her through to ${names}. Answer on the ringing phone, or reject it to see what happens when nobody picks up.` }
  } else if (mother.call && mother.call.purpose === 'hotline') {
    next = { text: 'She flashed the hotline and Mabia rang her back. 1 reports an emergency, 2 asks for transport, 9 reaches a nurse.' }
  } else if (mother.call) {
    next = { text: 'Answer for her on the keypad: 1 is yes, 2 is no. Say yes to a danger sign to see an emergency.' }
  } else if (!em && mother.last_call) {
    next = {
      text: mother.last_call.outcome === 'completed'
        ? 'No danger sign was reported, so nothing was raised and her next visit was texted to her. Call again and answer yes to see an emergency.'
        : 'That call did not finish. Mabia tries again later; you can call her again now.',
      act: 'call',
    }
  } else if (!em) {
    next = { text: `Start with ${first}'s check-in call.`, act: 'call' }
  } else if (em.status === 'pending_validation') {
    next = { text: `${(worker.name || 'The worker').split(' ')[0]} has the alert. Confirm it to text the family and ring a driver.`, act: 'confirm' }
  } else if (em.status === 'no_transport') {
    next = { text: 'No driver could take her. The worker is told, and arranges transport by hand.', act: 'outcome' }
  } else if (ringingFor(driver)) {
    next = { text: `${(driver.name || 'The driver').split(' ')[0]}'s phone is ringing. Answer it: 1 accepts the trip, 2 declines and the next driver is rung.` }
  } else if (driver.call) {
    next = { text: 'On the driver\'s phone, press 1 to accept or 2 to decline.' }
  } else if (!accepted) {
    next = { text: 'Ringing the nearest driver.' }
  } else if (!arrived) {
    next = { text: 'A driver is on the way and the facility has been told. Record her arrival when she gets there.', act: 'arrived' }
  } else {
    next = { text: 'She has arrived. Record how it ended.', act: 'outcome' }
  }
  return { done, now, next }
}

const ACTS = {
  call: { label: 'Start check-in call', Icon: I.Phone, tone: 'primary' },
  confirm: { label: 'Confirm and call a driver', Icon: I.Warning, tone: 'danger' },
  arrived: { label: 'Record that she arrived', Icon: I.Clinic, tone: 'primary' },
  outcome: { label: 'Record: care received', Icon: I.Check, tone: 'primary' },
  reset: { label: 'Start again', Icon: I.Refresh, tone: '' },
}

/* ── The stage ─────────────────────────────────────────────────────────── */

export default function Demo() {
  const [patientId, setPatientId] = useState(() => sessionStorage.getItem(PICK) || '')
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [muted, setMute] = useState(isMuted())
  const [active, setActive] = useState('mother')
  const [answered, setAnswered] = useState(() => new Set())
  const [working, setWorking] = useState('')
  const [closed, setClosed] = useState(null)
  const [asking, setAsking] = useState('')          // where the reset question is showing
  const [bridge, setBridge] = useState(null)        // { sessionId, slot, name }: who picked up a put-through call
  const [openedAt, setOpenedAt] = useState(() => Date.now() - 3000)
  const lastEmergency = useRef(null)
  const handlers = useRef({})
  const inflight = useRef(false)
  const stageRef = useRef(null)
  const [unit, setUnit] = useState(9.4)
  const clock = useClock()

  const load = useCallback(async () => {
    if (inflight.current) return
    inflight.current = true
    try {
      const out = await stage.load(patientId)
      setData(out); setError(null)
      // Pin the woman the server chose, or its default would move to someone
      // else the moment this one has an emergency open.
      if (!patientId && out.patient?.id) setPatientId(out.patient.id)
    } catch (e) {
      setError(e)
    } finally {
      inflight.current = false
    }
  }, [patientId])

  const busy = Boolean(data?.audio?.warming || data?.emergency
    || (data?.phones || []).some((p) => p.call))
  useEffect(() => {
    load()
    const tick = () => { if (!document.hidden) load() }
    const timer = setInterval(tick, busy ? POLL_BUSY_MS : POLL_IDLE_MS)
    document.addEventListener('visibilitychange', tick)
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', tick) }
  }, [load, busy])

  useEffect(() => { if (patientId) sessionStorage.setItem(PICK, patientId) }, [patientId])
  useEffect(() => () => stopSound(), [])

  // Get her voice clips ready before anyone presses Start.
  const chosen = data?.patient?.id
  useEffect(() => {
    if (chosen && data?.enabled !== false) stage.warm(chosen).catch(() => {})
  }, [chosen]) // eslint-disable-line react-hooks/exhaustive-deps

  // Remember an emergency after it closes, so the story can say it finished.
  const emergency = data?.emergency
  useEffect(() => {
    if (emergency) lastEmergency.current = emergency
    else if (lastEmergency.current && data) {
      setClosed({ ...lastEmergency.current, status: 'closed' })
      lastEmergency.current = null
    }
  }, [emergency, data])

  const phones = data?.phones || []

  // Her call can dial someone else in: her own driver from the hotline, or a
  // nurse. Whoever that is has a phone here, or failing that the facility desk.
  const motherPhone = phones.find((p) => p.slot === 'mother')
  const motherCall = motherPhone?.call && !motherPhone.call.ringing ? motherPhone.call : null
  const dialled = motherCall?.turn?.connecting || []
  const patchFor = (phone) => (phone.slot !== 'mother' && dialled.some((who) => sameNumber(who.phone, phone.phone))
    ? { sessionId: motherCall.session_id, from: motherPhone.name } : null)
  // Other drivers rung at the same time have no phone here and need none: the
  // one on the page stands for them. A nurse or the facility line does.
  const offStage = dialled.filter((who) => who.role !== 'driver'
    && !phones.some((p) => p.slot !== 'mother' && sameNumber(who.phone, p.phone)))
  const dialledSlot = phones.find((p) => patchFor(p))?.slot
  useEffect(() => {
    if (bridge && (!motherCall || motherCall.session_id !== bridge.sessionId)) setBridge(null)
  }, [bridge, motherCall])

  const ringingNow = phones.some((p) => p.call?.ringing && !answered.has(p.call.session_id))
    || (dialled.length > 0 && !bridge)
  useEffect(() => {
    if (!ringingNow || muted) return undefined
    return startRinging()
  }, [ringingNow, muted])

  // Bring the phone that is ringing to the keyboard.
  const ringingSlot = phones.find((p) => p.call?.ringing && !answered.has(p.call.session_id))?.slot
  useEffect(() => { if (ringingSlot) setActive(ringingSlot) }, [ringingSlot])
  useEffect(() => { if (dialledSlot) setActive(dialledSlot) }, [dialledSlot])

  // Size the handsets to the room there is: four across, and whole on screen.
  useLayoutEffect(() => {
    const el = stageRef.current
    if (!el) return undefined
    const fit = () => {
      const columns = getComputedStyle(el).gridTemplateColumns.split(' ').length || 1
      const narrow = getComputedStyle(el).display === 'flex'
      const width = narrow ? el.clientWidth * 0.8 : (el.clientWidth - 14 * (columns - 1)) / columns
      const byWidth = (width - 6) / 23.4
      // A handset is about 46 units tall; above it sit the bars, below it its caption.
      const byHeight = columns >= 4 ? (window.innerHeight - 334) / 46 : 12
      setUnit(Math.max(8.4, Math.min(11.5, byWidth, byHeight)))
    }
    fit()
    const watch = new ResizeObserver(fit)
    watch.observe(el)
    window.addEventListener('resize', fit)
    return () => { watch.disconnect(); window.removeEventListener('resize', fit) }
  }, [data?.enabled, phones.length])

  // The keyboard talks to whichever phone was last touched.
  useEffect(() => {
    const onKey = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return
      if (e.target.closest?.('input, select, textarea, [contenteditable]')) return
      const to = handlers.current[active]
      if (!to) return
      if (/^[0-9*#]$/.test(e.key)) { to.key(e.key); e.preventDefault() }
      else if (e.key === 'Enter' && !e.target.closest?.('button, a')) { to.green(); e.preventDefault() }
      else if (e.key === 'Escape') to.red()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active])

  const register = useCallback((slot, fns) => { handlers.current[slot] = fns }, [])
  const onAnswered = useCallback((sessionId) => {
    setAnswered((was) => new Set(was).add(sessionId))
  }, [])

  async function run(name, fn) {
    unlockSound()
    setWorking(name)
    try {
      await fn()
      await load()
    } catch (e) {
      toast(say(e), 'bad')
    } finally {
      setWorking('')
    }
  }
  const acts = {
    call: () => run('call', () => stage.call(chosen)),
    flash: () => run('flash', () => stage.flash(chosen)),
    confirm: () => run('confirm', () => post(`/api/emergencies/${emergency.id}/validate`)),
    arrived: () => run('arrived', () => post(`/api/facility/${emergency.id}/arrived`)),
    outcome: () => run('outcome', () => post(`/api/emergencies/${emergency.id}/outcome`, {
      outcome: 'care_received', note: 'Recorded from the demo phones',
    })),
    reset: () => run('reset', async () => {
      stopSound()
      setAsking('')
      await stage.reset()
      lastEmergency.current = null
      setClosed(null); setAnswered(new Set()); setOpenedAt(Date.now() - 3000)
      toast('The demo is back at the start.')
    }),
  }

  // The nurse line has no handset on this page: its call is answered, or left
  // to ring out, from the facility's card.
  const deskEnd = (pickedUp) => run('desk', async () => {
    const sessionId = motherCall?.session_id
    setBridge(null)
    if (sessionId) await stage.hangup(sessionId, pickedUp ? 'hung_up' : 'no_answer', pickedUp)
  })

  function choose(id) {
    stopSound()
    lastEmergency.current = null
    setClosed(null); setData(null); setPatientId(id)
  }
  function toggleSound() {
    unlockSound()
    setMuted(!muted)
    setMute(!muted)
  }

  const story = useMemo(
    () => (data && data.enabled !== false ? storyOf(data, closed, answered) : null),
    [data, closed, answered])

  if (error && !data) return (
    <>
      <div className="stage-head"><h1>Demo phones</h1></div>
      <Failed error={error} onRetry={load} />
    </>
  )
  if (!data) return (
    <>
      <div className="stage-head"><h1>Demo phones</h1></div>
      <Skeleton rows={3} />
    </>
  )

  if (data.enabled === false) return (
    <>
      <div className="stage-head"><h1>Demo phones</h1></div>
      <div className="card"><div className="card-body">
        <h2>The demo phones are switched off</h2>
        <p className="muted measure">
          They stand in for a telephone network, so they only run while the service is set to
          its built-in simulator. It is currently set to a live provider
          {data.provider ? ` (${data.provider})` : ''}.
        </p>
        <Link className="btn primary" to="/settings">Open Settings</Link>
      </div></div>
    </>
  )

  const audio = data.audio || {}
  const bySlot = Object.fromEntries(phones.map((p) => [p.slot, p]))
  const act = story?.next?.act ? ACTS[story.next.act] : null
  const service = SERVICE[audio.voice] || 'Machine'
  const voiceChip = !audio.voice || audio.voice === 'none'
    ? { tone: 'off', text: `No voice for ${data.patient?.language_label || 'this language'} yet` }
    : audio.error && !(audio.ready >= audio.total) ? { tone: 'off', text: `${service} is not answering` }
      : audio.total && audio.ready >= audio.total ? { tone: '', text: `${service} voice ready` }
        : { tone: 'wait', text: `Preparing ${service} voice, ${audio.ready || 0} of ${audio.total || 0}` }

  return (
    <div className="stage">
      <h1 className="sr-only">Demo phones</h1>

      {story && (
        <div className="story glass">
          <ol className="story-steps">
            {STEPS.map((title, i) => (
              <li key={title} className={story.done[i] ? 'done' : i === story.now ? 'now' : ''}
                  aria-current={i === story.now ? 'step' : undefined}>
                <span className="n">{story.done[i] ? <I.Check size={13} /> : i + 1}</span>
                <span className="t">{title}</span>
              </li>
            ))}
          </ol>
          <div className="story-next" role="status">
            {asking === 'bar' ? (
              <span role="alertdialog" aria-label="Start again">
                <strong>Put the demo data back to how it began?</strong> Anything entered since is removed.
              </span>
            ) : <span><strong>Next.</strong> {story.next.text}</span>}
            <span className="spacer" />
            <span className="stage-chip" title={audio.error || undefined}>
              <span className={`dot ${voiceChip.tone}`} /> {voiceChip.text}
            </span>
            <button type="button" className="icon small" onClick={toggleSound} aria-pressed={muted}
                    aria-label={muted ? 'Turn sound on' : 'Turn sound off'}>
              {muted ? <I.Mute size={17} /> : <I.Speaker size={17} />}
            </button>
            {asking === 'bar' && (
              <>
                <button type="button" className="small danger" onClick={acts.reset}>Put it back</button>
                <button type="button" className="small" autoFocus onClick={() => setAsking('')}>Keep it</button>
              </>
            )}
            {asking !== 'bar' && act && (story.next.act !== 'reset' || data.demo) && (
              <button type="button" className={`small ${act.tone}`}
                      disabled={Boolean(working)}
                      onClick={story.next.act === 'reset' ? () => setAsking('bar') : acts[story.next.act]}>
                {working === story.next.act ? <span className="spin" /> : <act.Icon size={15} />} {act.label}
              </button>
            )}
          </div>
        </div>
      )}

      <div className="phones" ref={stageRef} style={{ '--u': `${unit.toFixed(2)}px` }}>
        {ORDER.filter((slot) => bySlot[slot]).map((slot) => {
          const phone = bySlot[slot]
          return (
            <DemoPhone key={slot} slot={slot} phone={phone} clock={clock} openedAt={openedAt}
                       patch={patchFor(phone)} bridge={bridge} onBridge={setBridge}
                       active={active === slot} onSelect={() => setActive(slot)}
                       refresh={load} answered={answered} onAnswered={onAnswered}
                       register={register} onFlash={acts.flash}>
              {slot === 'mother' && (
                <>
                  <div className="label"><I.Phone size={13} /> Any phone, no data, no app</div>
                  <p>Mabia calls her on the schedule of her pregnancy and asks about danger signs in {data.patient?.language_label || 'her language'}. Flash is a missed call to the hotline: it costs her nothing and Mabia rings back.</p>
                </>
              )}
              {slot === 'worker' && (
                <>
                  <div className="label"><I.Message size={13} /> Alerted by text, decides in the app</div>
                  <p>A danger sign reaches her at once. Nothing is sent to the family or a driver until she confirms. USSD gives her the caseload with no data.</p>
                </>
              )}
              {slot === 'driver' && (
                <>
                  <div className="label"><I.Car size={13} /> Rung in turn until one accepts</div>
                  <p>{phone.phone ? 'Rings when an emergency is confirmed. 1 accepts the trip, 2 declines.' : 'No driver is registered for her village yet.'}</p>
                </>
              )}
              {slot === 'family' && (
                <>
                  <div className="label"><I.People size={13} /> Told what to do, never a diagnosis</div>
                  <p>{phone.phone ? 'The person who decides whether she travels gets a text as soon as the worker confirms.' : 'Nobody is recorded in her care circle yet.'}</p>
                </>
              )}
            </DemoPhone>
          )
        })}
      </div>

      <div className="stage-tools">
        <label htmlFor="demo-woman">Calling</label>
        <select id="demo-woman" value={chosen || ''} onChange={(e) => choose(e.target.value)}>
          {(data.patients || []).map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} · {p.language_label || p.language}{p.has_open_emergency ? ' · emergency open' : ''}
            </option>
          ))}
        </select>
        {data.demo && asking !== 'tools' && (
          <button type="button" onClick={() => setAsking('tools')} disabled={working === 'reset'}>
            {working === 'reset' ? <span className="spin" /> : <I.Refresh size={16} />} Start again
          </button>
        )}
        {data.demo && asking === 'tools' && (
          <span className="stage-ask pane" role="alertdialog" aria-label="Start again">
            Put the demo data back to how it began? Anything entered since is removed.
            <button type="button" className="small danger" onClick={acts.reset}>Put it back</button>
            <button type="button" className="small" autoFocus onClick={() => setAsking('')}>Keep it</button>
          </span>
        )}
        <p className="stage-foot">
          Every key press goes through the real call flow. Only the telephone network is
          pretended, so showing all of this costs nothing.
        </p>
      </div>

      <div className="stage-below">
        <section className="card" aria-label="What happened">
          <div className="card-head"><I.Clock size={17} /> What happened</div>
          <div className="card-body">
            {(data.timeline || []).length ? (
              <ol className="feed">
                {data.timeline.map((item, i) => (
                  <li key={`${item.at}-${i}`}
                      className={/emergency|red|alert/.test(item.kind || '') ? 'alarm'
                        : /accept|facility|outcome|arriv/.test(item.kind || '') ? 'good' : ''}>
                    <time>{hhmm(item.at)}</time>
                    <span>{item.text}</span>
                  </li>
                ))}
              </ol>
            ) : <p className="muted mb-0">Nothing yet. Start her check-in call.</p>}
          </div>
        </section>

        <section className="card" aria-label="Facility desk">
          <div className="card-head"><I.Clinic size={17} /> {data.desk?.name || 'Facility'}</div>
          <div className="card-body">
            {offStage.length > 0 && motherCall && (!bridge || bridge.slot === 'desk') && (
              <div className="desk-call" role="status">
                {bridge ? (
                  <>
                    <span className="grow"><strong>{bridge.name}</strong> is talking with {motherPhone.name}.</span>
                    <button type="button" className="small" onClick={() => deskEnd(true)}>End the call</button>
                  </>
                ) : (
                  <>
                    <span className="grow">
                      Mabia is ringing <strong>{offStage.map((who) => who.name || who.phone).join(', ')}</strong> for {motherPhone.name}.
                    </span>
                    <button type="button" className="small primary"
                            onClick={() => { unlockSound(); setBridge({ sessionId: motherCall.session_id, slot: 'desk', name: offStage[0].name || 'The nurse' }) }}>
                      Answer
                    </button>
                    <button type="button" className="small" onClick={() => deskEnd(false)}>Nobody answers</button>
                  </>
                )}
              </div>
            )}
            {(data.desk?.messages || []).length ? data.desk.messages.map((m) => (
              <div className="desk-msg" key={m.id}>
                {m.body}
                <time>{hhmm(m.at)}</time>
              </div>
            )) : (
              <p className="muted mb-0">
                The facility is texted the moment a driver accepts, so a midwife is ready before she arrives.
              </p>
            )}
          </div>
        </section>
      </div>
    </div>
  )
}
