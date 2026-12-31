import { useId, useState } from 'react'
import { isOffline, put } from '../api'
import { useData, Skeleton } from '../lib/data'
import { LoadFailed } from '../lib/care'
import { display as phone } from '../phone'
import * as I from './Icons'

// Who else has to be reached for her to leave the compound.
//
// Four named roles rather than a contact list, each with what the person is
// for, so a missing one reads as a gap in the plan and not as an empty field.
// It has no card or heading of its own: it is rendered inside one.

const ROLE = {
  decision_maker: { Icon: I.People, purpose: 'Decides whether she goes' },
  driver: { Icon: I.Car, purpose: 'Takes her there' },
  payer: { Icon: I.Card, purpose: 'Pays' },
  emergency: { Icon: I.Phone, purpose: 'Called if her phone does not answer' },
}

// The third field means something different for each role. For a driver the
// server reads the vehicle out of it.
const DETAIL = {
  driver: { label: 'Vehicle', hint: 'Motorking, car, motorbike' },
  payer: { label: 'Health insurance (NHIS) number', hint: '' },
}

const BLANK = { name: '', phone: '', detail: '', confirmed: false }

export default function CareCircle({ patientId }) {
  const { data, error, loading, reload } = useData(`/api/circle/${patientId}`)
  const [saved, setSaved] = useState(null)
  const [editing, setEditing] = useState(null)
  const [draft, setDraft] = useState(BLANK)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const formId = useId()

  const circle = saved || data
  if (!circle) {
    return loading
      ? <Skeleton rows={1} />
      : <LoadFailed what="her care circle" error={error} onRetry={reload} />
  }

  function edit(member) {
    setProblem('')
    setDraft(member.name
      ? { name: member.name, phone: member.phone || '', detail: member.detail || '',
          confirmed: !!member.confirmed }
      : BLANK)
    setEditing(member.role)
  }

  async function save(role) {
    setBusy(true); setProblem('')
    try {
      setSaved(await put(`/api/circle/${patientId}`, { role, ...draft }))
      setEditing(null)
      setDraft(BLANK)
      // So the copy saved on this phone matches what was just written.
      reload({ quiet: true })
    } catch (e) {
      setProblem(isOffline(e)
        ? 'No connection, so this was not saved. Try again when you have signal.'
        : e.message)
    } finally { setBusy(false) }
  }

  const set = (key) => (e) => setDraft({
    ...draft, [key]: key === 'confirmed' ? e.target.checked : e.target.value })

  return (
    <>
      <div className="circle-grid">
        {circle.members.map(m => {
          const { Icon, purpose } = ROLE[m.role] || { Icon: I.People, purpose: m.why }
          const detail = DETAIL[m.role] || { label: 'Relationship', hint: '' }
          const id = `${formId}-${m.role}`

          return (
            <div className={`circle-member ${m.name ? '' : 'missing'}`} key={m.role}>
              <div className="role"><Icon size={15} /> {m.label}</div>
              <div className="delay">{purpose}</div>

              {editing === m.role ? (
                <form className="circle-form"
                      onSubmit={e => { e.preventDefault(); save(m.role) }}>
                  <div className="field">
                    <label htmlFor={`${id}-name`}>Name</label>
                    <input id={`${id}-name`} value={draft.name} autoFocus
                           autoComplete="off" onChange={set('name')} />
                  </div>
                  <div className="field">
                    <label htmlFor={`${id}-phone`}>Phone</label>
                    <input id={`${id}-phone`} inputMode="tel" value={draft.phone}
                           autoComplete="off" onChange={set('phone')} />
                  </div>
                  <div className="field">
                    <label htmlFor={`${id}-detail`}>{detail.label}</label>
                    <input id={`${id}-detail`} value={draft.detail}
                           placeholder={detail.hint} onChange={set('detail')} />
                  </div>
                  <label className="check">
                    <input type="checkbox" checked={draft.confirmed}
                           onChange={set('confirmed')} />
                    Has agreed to do this
                  </label>
                  {problem && <div className="notice bad" role="alert">{problem}</div>}
                  <div className="row">
                    <button type="submit" className="primary"
                            disabled={busy || !draft.name.trim()}
                            aria-label={`Save ${m.label}`}>
                      {busy ? <span className="spin" /> : 'Save'}
                    </button>
                    <button type="button" disabled={busy}
                            onClick={() => { setEditing(null); setProblem('') }}>
                      Cancel
                    </button>
                  </div>
                </form>
              ) : m.name ? (
                <>
                  <div className="who">
                    {m.name}
                    {m.confirmed && (
                      <>
                        <I.Check size={15} />
                        <span className="sr-only">has agreed</span>
                      </>
                    )}
                  </div>
                  {m.detail && <div className="muted tiny">{m.detail}</div>}
                  {m.phone ? (
                    <a className="callnum num" href={`tel:${m.phone}`}>{phone(m.phone)}</a>
                  ) : (circle.unreachable || []).includes(m.label) && (
                    <div className="gap">No phone number</div>
                  )}
                  {!m.confirmed && <div className="muted tiny">Has not agreed yet</div>}
                  <button type="button" className="small quiet circle-edit"
                          aria-label={`Change ${m.label}`} onClick={() => edit(m)}>
                    Change
                  </button>
                </>
              ) : (
                <>
                  <div className="who">Not recorded</div>
                  <button type="button" className="circle-edit"
                          aria-label={`Add ${m.label}`} onClick={() => edit(m)}>
                    <I.Plus size={15} /> Add
                  </button>
                </>
              )}
            </div>
          )
        })}
      </div>

      <p className="muted tiny circle-note">
        When an emergency is confirmed, the decision-maker and the emergency
        contact are sent a text, and the driver named here is called first.
      </p>
    </>
  )
}
