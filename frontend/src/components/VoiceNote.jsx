import { useEffect, useRef, useState } from 'react'
import { blob } from '../api'
import { LANGUAGES } from '../lib/languages'
import * as I from './Icons'

/* A voice message, as the worker who has to act on it sees it.
 *
 * Three things, in the order she can trust them: the recording itself, what
 * the recogniser wrote down, and what the translator made of that. The last
 * two are machine work on a language the machine is still learning, so the
 * recording is always one tap away and the card says so. Nothing here decides
 * anything: it is what she has in front of her when she confirms or dismisses.
 */
export default function VoiceNote({ voice }) {
  const [state, setState] = useState('idle')        // idle | loading | playing | failed
  const player = useRef(null)
  const made = useRef(null)

  useEffect(() => () => {
    if (player.current) player.current.pause()
    if (made.current) URL.revokeObjectURL(made.current)
  }, [])

  if (!voice) return null

  async function listen() {
    if (state === 'playing') {
      player.current.pause()
      setState('idle')
      return
    }
    setState('loading')
    try {
      // Her recording is only given to someone signed in, which an <audio>
      // element cannot prove, so it is fetched here and played from memory.
      if (!made.current) made.current = URL.createObjectURL(await blob(voice.audio_url))
      const audio = player.current || (player.current = new Audio())
      audio.src = made.current
      audio.onended = () => setState('idle')
      await audio.play()
      setState('playing')
    } catch {
      setState('failed')
    }
  }

  const where = voice.language_label
    || LANGUAGES.find((l) => l.key === voice.language)?.label || voice.language
  // Why an alert was raised, in words a worker can check against the
  // recording: the word that was heard, or the phrase in the translation.
  const found = (voice.signs || []).filter((sign) => sign && sign.label)
  // A danger word heard right after a word read as "not". No alert is
  // raised for it, but the reading rests on one short word, so she is told.
  const denied = (voice.denied_words || [])
    .filter((note) => note && note.word && note.denied_by)
  return (
    <div className="voicenote">
      <div className="voicenote-head">
        <I.Mic size={14} />
        <span>Voice message{where ? `, ${where}` : ''}</span>
        {voice.audio_url && (
          <button type="button" className="quiet small" onClick={listen}
                  disabled={state === 'loading'} aria-pressed={state === 'playing'}>
            {state === 'loading' ? <span className="spin" />
              : state === 'playing' ? <I.Stop size={14} /> : <I.Play size={14} />}
            {state === 'playing' ? 'Stop' : 'Listen'}
          </button>
        )}
      </div>
      <p className="voicenote-said">{voice.heard || 'Nothing could be written down from the recording.'}</p>
      {voice.english && voice.english !== voice.heard && (
        <p className="voicenote-english">In English: {voice.english}</p>
      )}
      {found.length > 0 && (
        <ul className="voicenote-signs">
          {found.map((sign) => (
            <li key={sign.code}>
              <strong>{sign.label}.</strong>{' '}
              {sign.via === 'her_words'
                ? `Heard in her own words: "${sign.word || sign.matched}"${sign.means ? `, which means ${sign.means}` : ''}.`
                : `Found in the English: "${sign.matched}".`}
            </li>
          ))}
        </ul>
      )}
      {denied.length > 0 && (
        <ul className="voicenote-signs">
          {denied.map((note) => (
            <li key={note.code}>
              <strong>No alert for {String(note.label || 'this sign').toLowerCase()}.</strong>{' '}
              {`She said "${note.word}"${note.means ? ` (${note.means})` : ''} after "${note.denied_by}", which can mean "not". Listen to be sure.`}
            </li>
          ))}
        </ul>
      )}
      {state === 'failed' && (
        <p className="voicenote-foot">The recording could not be played just now.</p>
      )}
      {!voice.audio_url && (
        <p className="voicenote-foot">The recording is no longer kept here. Only the words are.</p>
      )}
      <p className="voicenote-foot">
        {voice.audio_url
          ? 'Written down and translated by machine. Listen to her before you decide.'
          : 'Written down and translated by machine. Call her before you decide.'}
      </p>
    </div>
  )
}
