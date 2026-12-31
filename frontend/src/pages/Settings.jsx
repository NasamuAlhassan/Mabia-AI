import { useSearchParams } from 'react-router-dom'
import Setup from './Setup'
import Voice from './Voice'
import Tabs from '../components/Tabs'
import * as I from '../components/Icons'

// How the service runs, and nothing clinical: how calls are placed, and the
// languages they are spoken in.
//
// The Language tab keeps the address ?view=voice, which older links and the
// /voice redirect already point at.

export default function Settings() {
  const [params, setParams] = useSearchParams()
  const view = params.get('view') === 'voice' ? 'voice' : 'service'
  const set = (v) => setParams(v === 'service' ? {} : { view: v })

  return (
    <>
      <h1>Settings</h1>
      <p className="sub">
        How calls are placed, and the languages they are spoken in.
      </p>

      <Tabs label="Settings" value={view} onChange={set} items={[
        { key: 'service', label: 'Service', Icon: I.Gear },
        { key: 'voice', label: 'Language', Icon: I.Globe },
      ]} />

      <div className="view">
        {view === 'service' ? <Setup /> : <Voice />}
      </div>
    </>
  )
}
