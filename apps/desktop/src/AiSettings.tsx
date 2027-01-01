import { useEffect, useRef, useState } from 'react'
import type { AiModel, AiState, Result } from './types'

/** Where the user adds, tests, replaces or deletes their own key. A saved key is never shown again. */
export function AiSettings({ onClose }: { onClose(state: AiState | null): void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [state, setState] = useState<AiState | null>(null)
  const [models, setModels] = useState<AiModel[]>([])
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [good, setGood] = useState('')

  const show = async (found: Result<AiModel[]>, message: string) => {
    if (found.ok) { setModels(found.value); setGood(message) } else if (found.kind !== 'cancelled') setProblem(found.message)
    setState(await window.api.aiState())
    setBusy(false)
  }
  const begin = () => { setBusy(true); setProblem(''); setGood('') }
  const save = async () => {
    begin()
    const found = await window.api.aiSetKey(key)
    if (found.ok) setKey('')
    await show(found, 'Google accepted your key. It is ready to use.')
  }
  const test = async () => { begin(); await show(await window.api.aiModels(), 'This key works.') }

  useEffect(() => {
    dialog.current?.showModal()
    void window.api.aiState().then(async now => {
      setState(now)
      if (now.ready) { const found = await window.api.aiModels(); if (found.ok) setModels(found.value) }
    })
  }, [])

  const name = state?.provider ?? 'AI'
  const list = state?.model && !models.some(m => m.id === state.model) ? [{ id: state.model, name: state.model }, ...models] : models
  return (
    <dialog ref={dialog} className="aisettings" onClose={() => onClose(state)} onCancel={e => { if (busy) e.preventDefault() }} aria-labelledby="ai-title">
      <h2 id="ai-title">AI settings</h2>
      <p>With your own {name} key, you can ask for changes in your own words. A free key works. Automatic mixing never needs one.</p>

      {state?.ready && (
        <div className="saved">
          <p>{state.remembered ? 'Your key is saved on this computer, encrypted by Windows.'
            : 'Windows could not encrypt your key, so it is only kept until you close the app.'}</p>
          <label>Model <select value={state.model} disabled={busy} onChange={e => void window.api.aiSetModel(e.target.value).then(setState)}>
            {list.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}</select></label>
          <p className="quiet">Each model has its own limits, and some need a paid plan. “Flash” models are usually free to try.</p>
          <p className="keyways">
            <button disabled={busy} onClick={() => void test()}>Test key</button>
            <button disabled={busy} onClick={() => { setModels([]); setGood('Your key was deleted from this computer.'); void window.api.aiForget().then(setState) }}>Delete key</button>
          </p>
        </div>
      )}

      <form onSubmit={e => { e.preventDefault(); void save() }}>
        <label htmlFor="ai-key">{state?.ready ? 'Replace it with another key' : `Your ${name} key`}</label>
        <div className="keybox">
          <input id="ai-key" type="password" autoComplete="off" spellCheck={false} value={key} disabled={busy} onChange={e => setKey(e.target.value)} />
          <button className="primary" disabled={busy || !key.trim()}>{busy ? 'Checking' : 'Save key'}</button>
        </div>
      </form>
      <p><button type="button" onClick={() => window.api.openKeyPage()}>Get a key from Google</button> <span className="quiet">Opens in your web browser. Google asks users to be 18 or older.</span></p>
      {problem && <p className="problem" role="alert">{problem}</p>}
      {good && <p className="saved" role="status">{good}</p>}

      <h3>What {name} gets</h3>
      <p>Only your words, the instrument names, the settings and measurements such as loudness. Never your recordings, file names or song name.</p>
      <p>With a free key, Google says it uses what you send to improve its products. With a paid key, it says it does not.</p>
      <p className="quiet">Other programs running under your Windows account could still read a saved key. If one leaks, delete it on Google’s page.</p>
      <div className="buttons"><button disabled={busy} onClick={() => dialog.current?.close()}>Close</button></div>
    </dialog>
  )
}
