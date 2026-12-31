import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { get, isOffline, post, put } from '../api'
import { Failed, Skeleton } from '../lib/data'
import { LANGUAGES } from '../lib/languages'
import { display as phone } from '../phone'
import { toast } from '../components/Toast'
import * as I from '../components/Icons'

// How calls and messages are sent.
//
// The built-in simulator is the normal way to run this: it needs no account,
// and every flow works on the demo phones. Africa's Talking is for when a real
// line is wanted, so everything it needs sits in a section that stays closed
// until then.

const AT = 'africastalking'

// What each setting is called on this screen, and the one line of help under
// it. Anything the server adds later falls back to the server's own wording.
const COPY = {
  default_language: {
    label: 'Default language',
    help: 'Spoken to a household with no language on record.',
  },
  telephony_provider: { label: 'Calls and messages are sent by' },
  at_environment: {
    label: 'Mode',
    help: 'Sandbox is Africa’s Talking’s own test mode. Live reaches real handsets and costs airtime.',
  },
  at_username: {
    label: 'Username',
    help: 'The word sandbox in sandbox mode. Your app’s username when live.',
  },
  at_api_key: {
    label: 'API key',
    help: 'From the Africa’s Talking dashboard. Hidden once saved. To change it, type a new one.',
  },
  at_voice_number: {
    label: 'Voice number',
    help: 'The number Africa’s Talking issued for calling out, such as +233 30 000 0000. Not your own phone.',
  },
  hotline_number: {
    label: 'Hotline number',
    help: 'Caregivers ring this and hang up. The service calls them back, so they spend no airtime.',
  },
  at_sender_id: {
    label: 'Message sender name',
    help: 'Leave blank until Africa’s Talking has approved one. Blank sends from their shared number.',
  },
  at_ussd_code: {
    label: 'Menu code',
    help: 'What a worker dials for the text menu (USSD), such as *384*1234#. Only needed for that menu.',
  },
  public_base_url: {
    label: 'Public address of this server',
    help: 'Africa’s Talking asks this address what to play, over HTTPS. Without it a call connects and goes silent.',
  },
  test_phone: {
    label: 'Your test phone',
    help: 'The handset that rings when you test, such as +233 24 000 0000.',
  },
}

const OPTIONS = {
  default_language: LANGUAGES.map(l => [l.key, l.label]),
  telephony_provider: [
    ['simulator', 'The built-in simulator'],
    [AT, 'Africa’s Talking, to real handsets'],
  ],
  at_environment: [['sandbox', 'Sandbox, for testing'], ['live', 'Live, to real handsets']],
}

// The real line, in the order someone fills it in.
const LINE = [
  { keys: ['telephony_provider', 'at_environment'] },
  { title: 'Account', keys: ['at_username', 'at_api_key'] },
  { title: 'Numbers', keys: ['at_voice_number', 'hotline_number', 'at_sender_id', 'at_ussd_code'] },
  { title: 'Reaching this server', keys: ['public_base_url'] },
]

// What the server uses when nothing is set. A saved value equal to one of
// these loses nothing when the server is redeployed, so it is not warned about.
const BUILT_IN = {
  telephony_provider: 'simulator', at_environment: 'sandbox',
  at_username: 'sandbox', default_language: 'dagbani',
}

function reason(e, fallback) {
  if (isOffline(e)) return 'No connection. Nothing was changed. Try again when you have signal.'
  const said = typeof e?.message === 'string' ? e.message : ''
  const readable = said && e?.status >= 400 && e.status < 500
    && !/failed \(\d+\)|\[object/.test(said)
  return readable ? said : fallback
}

const valuesOf = (fields) => Object.fromEntries(fields.map(f => [f.key, f.value ?? '']))

export default function Setup() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)

  async function load() {
    setError(null)
    try {
      setData(await get('/api/setup'))
    } catch (e) {
      setError(e)
    }
  }

  useEffect(() => { load() }, [])

  if (!data) {
    return error ? <Failed error={error} onRetry={load} /> : <Skeleton rows={3} />
  }
  return <Service data={data} onSaved={setData} />
}

function Service({ data, onSaved }) {
  // On the public demo the sign-in is published, so nothing here may be changed.
  const locked = Boolean(data.public_demo)
  const fields = data.fields || []
  const readiness = data.readiness || {}
  const [values, setValues] = useState(() => valuesOf(fields))
  const [open, setOpen] = useState(readiness.provider === AT)
  const [busy, setBusy] = useState('')
  const [saveError, setSaveError] = useState(null)
  const [tested, setTested] = useState(null)

  const byKey = Object.fromEntries(fields.map(f => [f.key, f]))
  const change = (key) => (e) => setValues(v => ({ ...v, [key]: e.target.value }))
  const changed = fields.filter(f => (values[f.key] ?? '') !== (f.value ?? ''))
  const dirty = changed.length > 0
  const real = readiness.provider === AT

  // Saved on this server only, and worth keeping: these go when the server is
  // redeployed, and nothing on screen changes when they do.
  const typed = fields.filter(f => f.source === 'saved' && f.configured
    && BUILT_IN[f.key] !== f.value)

  async function save() {
    setBusy('save'); setSaveError(null); setTested(null)
    try {
      // Only what was changed. Sending every field would store the built-in
      // values as if somebody had typed them.
      const next = await put('/api/setup', {
        values: Object.fromEntries(changed.map(f => [f.key, values[f.key] ?? ''])),
      })
      onSaved(next)
      setValues(valuesOf(next.fields || []))
      toast('Settings saved.')
    } catch (e) {
      setSaveError(reason(e, 'The settings were not saved. Try again.'))
    } finally { setBusy('') }
  }

  async function runTest(kind) {
    setBusy(kind); setTested(null)
    const call = kind === 'call'
    try {
      const out = await post(`/api/setup/test-${kind}`)
      if (!out.ok) {
        setTested({ bad: true, text: /no test phone/i.test(out.error || '')
          ? 'Add your test phone above and save, then try again.'
          : `${call ? 'The call was not placed.' : 'The message was not sent.'} ${out.error || ''}`.trim() })
      } else if (!call) {
        setTested({ text: 'Message sent.' })
      } else if (out.provider !== AT) {
        setTested({ text: 'The call is ringing on the demo phones.' })
      } else if (!byKey.public_base_url?.configured) {
        setTested({ warn: true, text: 'Call placed, but this server has no public address, so it will connect and then go silent.' })
      } else {
        setTested({ text: 'Call placed. The handset should ring within a few seconds.' })
      }
    } catch (e) {
      setTested({ bad: true, text: reason(e, call ? 'The call was not placed. Try again.' : 'The message was not sent. Try again.') })
    } finally { setBusy('') }
  }

  const field = (key) => byKey[key] && (
    <Field key={key} field={byKey[key]} value={values[key] ?? ''}
           options={OPTIONS[key]} onChange={change(key)} />
  )

  return (
    <>
      <p className="muted">
        {real
          ? 'Calls and messages go out through Africa’s Talking, to real handsets.'
          : 'Calls and messages run on the built-in simulator. It needs no account, and every flow works on the demo phones.'}
      </p>

      <div className="card">
        <Link className="quickrow demo-row" to="/demo">
          <span className="ic green"><I.Mobile size={18} /></span>
          <span>
            <span className="t">Open the demo phones</span>
            <span className="s">Place a call, answer it and press the keys.</span>
          </span>
          <span className="chev"><I.Chevron /></span>
        </Link>
      </div>

      {locked && (
        <div className="notice with-icon mt-3" role="note">
          <I.Info size={18} />
          <span>
            This is the public demo, so its settings are fixed: calls and messages stay on the
            simulator, and nothing here can be changed by one visitor for the next. Run Mabia on
            your own computer to choose a language or connect a real phone line.
          </span>
        </div>
      )}

      {!locked && (
      <>
      {byKey.default_language && <div className="card">{field('default_language')}</div>}

      <details className="card fold line" open={open}
               onToggle={e => setOpen(e.currentTarget.open)}>
        <summary>
          <span className="grow">
            <span className="t">Use a real phone line</span>
            <span className="s">
              Africa’s Talking is a paid service that calls and messages real
              handsets.
            </span>
          </span>
          {real
            ? <span className={`badge ${readiness.can_call ? 'green' : 'amber'}`}>
                {readiness.can_call ? 'Ready' : 'Not ready'}
              </span>
            : <span className="pill">Off</span>}
          <I.Chevron />
        </summary>

        {real && (
          <>
            {readiness.live && (
              <div className="notice warn with-icon">
                <I.Warning size={18} />
                <div>Live mode. Calls and messages reach real handsets and cost airtime.</div>
              </div>
            )}
            <ul className="checks" aria-label="What is set up">
              {(readiness.checks || []).map(c => (
                <li key={c.name}>
                  <span className={`check-ic ${c.ok ? 'ok' : 'bad'}`} aria-hidden="true">
                    {c.ok ? <I.Check size={14} /> : <I.Warning size={13} />}
                  </span>
                  <span>
                    <span className="sr-only">{c.ok ? 'Ready: ' : 'Missing: '}</span>
                    <strong>{c.name}</strong>
                    <span className="muted">{c.detail}</span>
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}

        {LINE.map(group => (
          <section key={group.keys[0]} aria-label={group.title || 'Provider'}>
            {group.title && <h3>{group.title}</h3>}
            {group.keys.map(field)}
            {group.keys.includes('public_base_url') && (
              <p className="help">
                Testing on your own computer? Run <code>ngrok http 8000</code> to
                give it a public address, and paste the https address above.
                Then set the same address as the callback for your voice
                number in the Africa’s Talking dashboard.
              </p>
            )}
          </section>
        ))}

        <section aria-label="Test the line">
          <h3>Test the line</h3>
          {field('test_phone')}
          {real ? (
            <>
              <div className="row wrap">
                <button onClick={() => runTest('call')} disabled={!!busy || dirty}>
                  {busy === 'call' ? <span className="spin" /> : <I.Phone size={16} />}
                  Call {values.test_phone ? phone(values.test_phone) : 'the test phone'}
                </button>
                <button onClick={() => runTest('sms')} disabled={!!busy || dirty}>
                  {busy === 'sms' ? <span className="spin" /> : <I.Message size={16} />}
                  Send a test message
                </button>
              </div>
              {dirty && <p className="help">Save your changes first. A test uses what is saved.</p>}
            </>
          ) : (
            <p className="help">
              Choose Africa’s Talking above and save to test a real handset.
            </p>
          )}
          {tested && (
            <div className={`notice ${tested.bad ? 'bad' : tested.warn ? 'warn' : 'ok'}`}
                 role="status">{tested.text}</div>
          )}
        </section>
      </details>

      {typed.length > 0 && (
        <div className="notice warn with-icon mt-3">
          <I.Info size={18} />
          <div>
            {typed.length === 1 ? 'One setting is' : `${typed.length} settings are`} saved
            on this server only and will be lost when it is next deployed. To
            keep {typed.length === 1 ? 'it' : 'them'}, set{' '}
            {typed.map((f, i) => (
              <span key={f.key}>{i > 0 && ', '}<code>{f.key.toUpperCase()}</code></span>
            ))}{' '}
            in the hosting service’s environment variables.
          </div>
        </div>
      )}

      {saveError && <div className="notice bad mt-3" role="alert">{saveError}</div>}

      <div className="row save-row">
        <button className="primary" onClick={save} disabled={!!busy || !dirty}>
          {busy === 'save' && <span className="spin" />}
          Save changes
        </button>
      </div>
      </>
      )}
    </>
  )
}

function Field({ field, value, options, onChange }) {
  const copy = COPY[field.key] || {}
  const help = copy.help ?? (copy.label ? null : field.help)
  const id = `set-${field.key}`
  // A value the list does not know is still shown, never silently replaced.
  const choices = options && !options.some(([v]) => v === value)
    ? [...options, [value, value || 'Not set']] : options

  return (
    <div className="field">
      <label htmlFor={id}>
        {copy.label || field.label}
        {field.source === 'environment' && <span className="badge">Set on the host</span>}
      </label>
      {choices ? (
        <select id={id} value={value} onChange={onChange}
                aria-describedby={help ? `${id}-help` : undefined}>
          {choices.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      ) : (
        <input id={id} value={value} onChange={onChange}
               type={field.secret ? 'password' : 'text'}
               autoComplete={field.secret ? 'new-password' : 'off'}
               inputMode={/phone|number/.test(field.key) ? 'tel'
                 : field.key === 'public_base_url' ? 'url' : 'text'}
               aria-describedby={help ? `${id}-help` : undefined} />
      )}
      {help && <div className="help" id={`${id}-help`}>{help}</div>}
    </div>
  )
}
