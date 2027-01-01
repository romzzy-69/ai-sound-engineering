import { useState } from 'react'
import { AiSettings } from './AiSettings'
import { LookButton } from './Look'
import { recordingsOf, toParts, type Draft } from './song'
import type { EngineInfo, Suggestion } from './types'
import { DELIVERY, plural, title } from './words'

interface Props {
  engine: EngineInfo; suggestion: Suggestion; draft: Draft; problem?: string
  onDraft(draft: Draft): void; onMix(): void
}

/** The second and last step: how the finished song should sound. */
export function Sound({ engine, suggestion, draft, problem, onDraft, onMix }: Props) {
  const { style, delivery, request, ai, history } = draft
  const [settings, setSettings] = useState(false)
  const change = (edit: Partial<Draft>) => onDraft({ ...draft, ...edit })
  const filled = history.tracks.filter(t => t.pieces.length), empty = history.tracks.length - filled.length

  /** Choosing the AI without a key opens the place to add one. */
  const chooseAi = async () => {
    if ((await window.api.aiState()).ready) change({ ai: true })
    else setSettings(true)
  }
  const mistake = ai && !request.trim() ? 'Type what you want Gemini to do, or choose Automatic.' : ''

  return (
    <main className="setup">
      <nav><button onClick={() => change({ step: 'timeline' })}>Back to the timeline</button><h1>{draft.name}</h1><LookButton /></nav>
      <p>{plural(toParts(history.tracks).length, 'instrument')} from {plural(recordingsOf(filled).length, 'recording')}, ready to mix.
        {empty > 0 && ` ${plural(empty, 'empty track')} will be left out.`}</p>
      {suggestion.warnings.length > 0 && (
        <details open={suggestion.warnings.length < 3}>
          <summary>{plural(suggestion.warnings.length, 'thing')} to know about these recordings</summary>
          <ul className="warnings">{suggestion.warnings.map(w => <li key={w}>{w}</li>)}</ul>
        </details>
      )}

      <section className="choices">
        <fieldset>
          <legend>Style</legend>
          {engine.styles.map(s => (
            <label key={s.id}><input type="radio" name="style" checked={style === s.id} onChange={() => change({ style: s.id })} />
              <strong>{title(s.id)}</strong><span>{s.description}</span></label>
          ))}
        </fieldset>
        <fieldset>
          <legend>Finished loudness</legend>
          {engine.deliveries.map(d => (
            <label key={d.id}><input type="radio" name="delivery" checked={delivery === d.id} onChange={() => change({ delivery: d.id })} />
              <strong>{DELIVERY[d.id]?.[0] ?? title(d.id)}</strong><span>{DELIVERY[d.id]?.[1] ?? d.description}</span></label>
          ))}
        </fieldset>
      </section>

      <section className="ask">
        <label htmlFor="wish">Anything you want from the start? {!ai && <span className="quiet">Optional</span>}</label>
        <div className="modes" role="radiogroup" aria-label="Who works it out">
          <span className="check"><input id="mode-auto" type="radio" name="mode" checked={!ai} onChange={() => change({ ai: false })} /><label htmlFor="mode-auto">Automatic, on this computer</label></span>
          <span className="check"><input id="mode-ai" type="radio" name="mode" checked={ai} onChange={() => void chooseAi()} /><label htmlFor="mode-ai">Gemini, with your own key</label></span>
        </div>
        <textarea id="wish" rows={2} maxLength={2000} value={request} onChange={e => change({ request: e.target.value })}
          placeholder={`For example: ${filled[0]?.part.toLowerCase() ?? 'guitar'} a little louder, less reverb`} />
        {ai && <p className="quiet">The app makes an automatic mix first, because Gemini needs its measurements. Then it shows you what Gemini suggests.</p>}
      </section>

      <div className="go">
        {(problem || mistake) && <p className="problem" role="alert">{mistake || problem}</p>}
        <button className="primary" disabled={Boolean(mistake)} onClick={onMix}>{ai ? 'Mix, then ask Gemini' : 'Mix and master'}</button>
      </div>
      {settings && <AiSettings onClose={state => { setSettings(false); if (state?.ready) change({ ai: true }) }} />}
    </main>
  )
}
