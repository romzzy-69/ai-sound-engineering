import { useEffect, useRef, useState } from 'react'
import { AiSettings } from './AiSettings'
import type { AiState, AiSuggestion, OpenProject } from './types'
import { ProgressBar } from './Working'
import { countdown } from './words'

interface Trouble { kind: string; message: string; until?: number }

/** Shows the exact text before the first request. Nothing has been sent when this opens. */
function Consent({ provider, text, onAnswer }: { provider: string; text: string; onAnswer(yes: boolean): void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const yes = useRef(false)
  useEffect(() => dialog.current?.showModal(), [])
  return (
    <dialog ref={dialog} className="consent" onClose={() => onAnswer(yes.current)} aria-labelledby="consent-title">
      <h2 id="consent-title">This is what {provider} will get</h2>
      <p>Your recordings stay here. Nothing has been sent yet. Besides this text, {provider} gets an empty form to fill in its answer.</p>
      <pre tabIndex={0} aria-label="Text that will be sent">{text}</pre>
      <p>With a free key, Google says it uses what you send to improve its products. You will not be asked again for later requests.</p>
      <div className="buttons">
        <button onClick={() => dialog.current?.close()}>Do not send</button>
        <button className="primary" onClick={() => { yes.current = true; dialog.current?.close() }}>Send to {provider}</button>
      </div>
    </dialog>
  )
}

interface Props {
  project: OpenProject; version: number; next: number; first?: string
  onBusy(busy: boolean): void; onMade(project: OpenProject): void; onAutomatic(): void
}

export function Assisted({ project, version, next, first, onBusy, onMade, onAutomatic }: Props) {
  const [state, setState] = useState<AiState | null>(null)
  const [request, setRequest] = useState(first ?? '')
  const [doing, setDoing] = useState<'' | 'asking' | 'mixing'>('')
  const [suggestion, setSuggestion] = useState<AiSuggestion | null>(null)
  const [trouble, setTrouble] = useState<Trouble | null>(null)
  const [consent, setConsent] = useState('')
  const [settings, setSettings] = useState(false)
  const [now, setNow] = useState(Date.now())
  const asked = useRef(false)

  const begin = (what: 'asking' | 'mixing') => { setDoing(what); setTrouble(null); onBusy(true) }
  const end = () => { setDoing(''); onBusy(false) }

  const ask = async () => {
    begin('asking'); setSuggestion(null)
    const answer = await window.api.aiPropose(project.folder, version, request)
    end()
    if (answer.ok) setSuggestion(answer.value)
    else if (answer.kind === 'consent') setConsent(answer.message)
    else if (answer.kind === 'nokey') setSettings(true)
    else { setNow(Date.now()); setTrouble(answer) }
  }
  const use = async () => {
    begin('mixing')
    const made = await window.api.aiApply(suggestion!.id)
    end()
    if (!made.ok) return setTrouble(made.kind === 'cancelled' ? { ...made, message: 'Stopped. Nothing was saved.' } : made)
    setSuggestion(null); setRequest('')
    onMade(made.value)
  }

  useEffect(() => {
    void window.api.aiState().then(setState)
    if (first && !asked.current) { asked.current = true; void ask() } // the user already pressed "Mix, then ask"
  }, [])
  useEffect(() => { setSuggestion(null) }, [version])
  const waiting = trouble?.kind === 'minute' && trouble.until ? trouble.until - now : 0
  useEffect(() => {
    if (waiting <= 0) return
    const timer = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(timer)
  }, [waiting > 0])

  const name = state?.provider ?? 'Gemini'
  const limited = trouble && ['minute', 'day', 'key', 'model', 'long', 'busy'].includes(trouble.kind)
  if (doing === 'asking') return <ProgressBar key="asking" label={`Asking ${name}`} />
  if (doing === 'mixing') return <ProgressBar key="mixing" label={`Making version ${next}`} />
  return (
    <>
      <form onSubmit={e => { e.preventDefault(); void ask() }}>
        <textarea id="request" rows={3} maxLength={2000} value={request} onChange={e => { setRequest(e.target.value); setSuggestion(null) }}
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && request.trim() && waiting <= 0) { e.preventDefault(); void ask() } }}
          placeholder="For example: warm and punchy, with the vocals up front but not harsh" />
        {trouble && (
          <div className="problem" role="alert">
            <p>{trouble.message}</p>
            {limited && <p className="keyways">
              {trouble.kind !== 'minute' && <button type="button" onClick={() => setSettings(true)}>{trouble.kind === 'key' ? 'Open AI settings' : 'Choose another model'}</button>}
              <button type="button" onClick={onAutomatic}>Use Automatic</button></p>}
          </div>
        )}
        {!suggestion?.changes.length && <button className="primary" disabled={!request.trim() || waiting > 0}>{waiting > 0 ? `Ask again in ${countdown(waiting)}` : `Ask ${name}`}</button>}
      </form>

      {suggestion && (
        <div className="suggestion" role="status">
          {suggestion.instead && <p className="quiet">{suggestion.instead.wanted} was overloaded, so {suggestion.instead.used} answered this time.</p>}
          {suggestion.questions.length > 0 ? <>
            <h3>{name} needs to know</h3>
            <ul className="questions">{suggestion.questions.map(q => <li key={q}>{q}</li>)}</ul>
            <p>Add the answer to your request above, then ask again.</p>
          </> : suggestion.changes.length > 0 ? <>
            <h3>{name} suggests</h3>
            <ul>{suggestion.changes.map(c => <li key={c}>{c}</li>)}</ul>
          </> : <p>{name} would not change anything. Try describing what you hear.</p>}
          {suggestion.cannot.length > 0 && <>
            <h3>This app cannot do</h3>
            <ul className="warnings">{suggestion.cannot.map(c => <li key={c}>{c}</li>)}</ul>
          </>}
          <p className="keyways">
            {suggestion.changes.length > 0 && <button className="primary" onClick={() => void use()}>Make version {next}</button>}
            <button onClick={() => setSuggestion(null)}>{suggestion.changes.length > 0 ? 'Do not use this' : 'Close'}</button>
          </p>
        </div>
      )}
      <p className="quiet">{name} cannot hear your song. It works from measurements, and nothing changes until you agree. <button onClick={() => setSettings(true)}>AI settings</button></p>

      {consent && <Consent provider={name} text={consent} onAnswer={yes => {
        setConsent('')
        if (yes) void window.api.aiAgree().then(ask)
      }} />}
      {settings && <AiSettings onClose={changed => { setSettings(false); if (changed) setState(changed); setTrouble(null) }} />}
    </>
  )
}
