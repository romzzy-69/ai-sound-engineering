import { useEffect, useMemo, useRef, useState } from 'react'
import { readShape } from './clips'
import { LookButton } from './Look'
import { allAtStart, mistakeIn, record, waiting, type Draft } from './song'
import { Timeline, type Recording } from './Timeline'
import type { EngineInfo, Suggestion } from './types'
import { clock, plural } from './words'

interface Props {
  engine: EngineInfo; suggestion: Suggestion; draft: Draft; problem?: string; hovering: boolean
  onDraft(draft: Draft): void; onBack(): void; onAdd(from: 'pickAudio' | 'pickFolder'): void
}

const few = (names: string[]) => names.length > 3 ? `${names.slice(0, 3).join(', ')} and ${names.length - 3} more` : names.join(' and ')

/** The first thing after choosing recordings: every one of them on a timeline, as in the DAW they came from. */
export function Studio({ engine, suggestion, draft, problem, hovering, onDraft, onBack, onAdd }: Props) {
  const { history, placed, read } = draft, { tracks } = history
  const [leaving, setLeaving] = useState(false)
  const recordings = useMemo(() => new Map(suggestion.files.map((f): [string, Recording] => {
    const shape = readShape(f.shape)
    return [f.path, { name: f.path.split(/[\\/]/).at(-1)!, duration: f.duration_s, shape, loudest: Math.max(1, shape.reduce((a, b) => Math.max(a, b), 0)),
      gainDb: Math.max(-30, Math.min(30, -23 - (f.analysis.loudness_lufs ?? -23))),
      about: `${clock(f.duration_s)}, ${f.channels === 1 ? 'mono' : 'stereo'}, ${f.sample_rate / 1000} kHz` }]
  })), [suggestion])

  const mistake = mistakeIn(draft.name, tracks)
  const unsure = [...new Set(tracks.filter(t => !t.sure).map(t => t.part))], short = waiting(tracks)
  const notices: [string, string][] = [
    ...placed ? [['placed', `Your DAW stored where ${placed === 1 ? 'one recording belongs, so it is' : `${placed} recordings belong, so they are`} already in place. Press play to check.`] as [string, string]] : [],
    ...short.length && !placed ? [['short', `${few(short)} ${short.length > 1 ? 'are' : 'is'} shorter than the song. Drag ${short.length > 1 ? 'each clip' : 'the clip'} to where it plays, or click it and type the time from your DAW.`] as [string, string]] : [],
    ...unsure.length ? [['unsure', `Please check what ${few(unsure)} ${unsure.length > 1 ? 'are' : 'is'}. The file ${unsure.length > 1 ? 'names' : 'name'} did not say.`] as [string, string]] : [],
    ...suggestion.files.length === 1 ? [['one', 'This song has one recording so far. Add its other tracks to get a real mix.'] as [string, string]] : [],
  ].filter(([id]) => !read.includes(id))

  return (
    <main className={hovering ? 'whole hovering' : 'whole'}>
      <Timeline history={history} onHistory={next => onDraft({ ...draft, history: next })} recordings={recordings} engine={engine}
        start={<>
          <button onClick={() => history.past.length ? setLeaving(true) : onBack()}>Back to songs</button>
          <input className="title" aria-label="Song name" title="The name of the song" value={draft.name} maxLength={60} spellCheck={false} onChange={e => onDraft({ ...draft, name: e.target.value })} />
        </>}
        end={<>
          <button onClick={() => onAdd('pickAudio')}>Add files</button>
          <button onClick={() => onAdd('pickFolder')}>Add a folder</button>
          <LookButton />
          <button className="primary" disabled={Boolean(mistake)} onClick={() => onDraft({ ...draft, step: 'sound' })}>Next: choose the sound</button>
        </>}
        notice={(problem || mistake || notices.length > 0) && <div className="notices">
          {(problem || mistake) && <p className="problem" role="alert">{mistake || problem}</p>}
          {notices.map(([id, text]) => <p key={id}>{text}
            {id === 'placed' && <button onClick={() => onDraft({ ...draft, placed: 0, history: record(history, allAtStart(tracks)) })}>Put everything at the start</button>}
            <button onClick={() => onDraft({ ...draft, read: [...read, id] })}>OK</button></p>)}
        </div>} />
      {leaving && <Leave count={recordings.size} onStay={() => setLeaving(false)} onLeave={onBack} />}
    </main>
  )
}

function Leave({ count, onStay, onLeave }: { count: number; onStay(): void; onLeave(): void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => dialog.current?.showModal(), [])
  return (
    <dialog ref={dialog} onClose={onStay} aria-labelledby="leave">
      <h2 id="leave">Leave this song?</h2>
      <p>It has not been mixed yet, so the places and names you set will be lost. Your {plural(count, 'recording')} will not be touched.</p>
      <div className="buttons"><button onClick={() => dialog.current?.close()}>Stay here</button><button className="primary" onClick={onLeave}>Leave</button></div>
    </dialog>
  )
}
