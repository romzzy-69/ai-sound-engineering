import { useCallback, useEffect, useState } from 'react'
import { Home } from './Home'
import { Results } from './Results'
import { addTo, begun, record, recordingsOf, toParts, withNew, type Draft } from './song'
import { Sound } from './Sound'
import { Studio } from './Studio'
import type { EngineInfo, OpenProject, Result, Suggestion } from './types'
import { Working } from './Working'
import { plural } from './words'

type Screen =
  | { at: 'home' }
  | { at: 'reading'; count: number }
  | { at: 'setup'; suggestion: Suggestion; draft: Draft; problem?: string }
  | { at: 'mixing'; draft: Draft }
  | { at: 'results'; project: OpenProject; ask?: string }

const MOST = 64

export function App() {
  const [engine, setEngine] = useState<Result<EngineInfo> | null>(null)
  const [screen, setScreen] = useState<Screen>({ at: 'home' })
  const [problem, setProblem] = useState('')
  const [hovering, setHovering] = useState(false)

  const connect = useCallback(() => { setEngine(null); void window.api.engineInfo().then(setEngine) }, [])
  useEffect(connect, [connect])

  const read = useCallback(async (chosen: Result<string[]>) => {
    setProblem(chosen.ok ? '' : chosen.message)
    if (!chosen.ok || !chosen.value.length) return
    setScreen({ at: 'reading', count: chosen.value.length })
    const found = await window.api.suggest(chosen.value)
    if (found.ok) setScreen({ at: 'setup', suggestion: found.value, draft: begun(found.value) })
    else { setScreen({ at: 'home' }); if (found.kind !== 'cancelled') setProblem(found.message) }
  }, [])

  /** Adds recordings to the song being set up. Whatever happens, the user's own choices survive. */
  const addMore = async (chosen: Result<string[]>, draft: Draft, suggestion: Suggestion) => {
    const back = (problem?: string) => setScreen({ at: 'setup', suggestion, draft, problem })
    if (!chosen.ok) return back(chosen.message)
    if (!chosen.value.length) return
    const using = recordingsOf(draft.history.tracks)
    const all = withNew(using, chosen.value), added = all.slice(using.length)
    if (!added.length) return back('Those recordings are already in this song.')
    if (all.length > MOST) return back(`That would make ${all.length} recordings. One song can have up to ${MOST}.`)
    setScreen({ at: 'reading', count: all.length })
    const found = await window.api.suggest(all)
    if (found.ok) {
      const history = record(draft.history, addTo(draft.history.tracks, found.value, added))
      const known = new Set(all), gone = suggestion.files.filter(f => !known.has(f.path)) // undo may still bring these back
      setScreen({ at: 'setup', suggestion: { ...found.value, files: [...found.value.files, ...gone] }, draft: { ...draft, history } })
    } else back(found.kind === 'cancelled' ? undefined : found.message)
  }

  const open = useCallback(async (folder: string | null) => {
    setProblem('')
    const found = folder ? await window.api.openProject(folder) : await window.api.findProject()
    if (found?.ok) setScreen({ at: 'results', project: found.value })
    else if (found) setProblem(found.message)
  }, [])

  const mix = async (draft: Draft, suggestion: Suggestion) => {
    setScreen({ at: 'mixing', draft })
    // The AI works from measurements, so the first mix is always an automatic one.
    const { ai, style, delivery, request } = draft
    const made = await window.api.create({ name: draft.name.trim(), parts: toParts(draft.history.tracks), style, delivery, request: ai ? '' : request })
    setScreen(made.ok ? { at: 'results', project: made.value, ask: ai ? draft.request : undefined }
      : { at: 'setup', suggestion, draft, problem: made.kind === 'cancelled' ? 'Stopped. Nothing was saved.' : made.message })
  }

  // Recordings, or a folder of them, can be dropped anywhere on the first screen and on the timeline.
  const canDrop = engine?.ok && (screen.at === 'home' || (screen.at === 'setup' && screen.draft.step === 'timeline'))
  const dropped = (chosen: Result<string[]>) => screen.at === 'setup' ? addMore(chosen, screen.draft, screen.suggestion) : read(chosen)
  useEffect(() => {
    const over = (event: DragEvent) => { event.preventDefault(); setHovering(Boolean(canDrop)) }
    const leave = (event: DragEvent) => { if (!event.relatedTarget) setHovering(false) }
    const drop = (event: DragEvent) => {
      event.preventDefault()
      setHovering(false)
      if (!canDrop) return
      const files = [...event.dataTransfer?.files ?? []]
      if (files.length) void window.api.gather(files.map(f => window.api.pathOf(f))).then(dropped)
    }
    window.addEventListener('dragover', over)
    window.addEventListener('dragleave', leave)
    window.addEventListener('drop', drop)
    return () => {
      window.removeEventListener('dragover', over)
      window.removeEventListener('dragleave', leave)
      window.removeEventListener('drop', drop)
    }
  }, [canDrop, screen])

  const home = () => { setProblem(''); setScreen({ at: 'home' }) }
  if (screen.at === 'setup' && engine?.ok) {
    const { suggestion, draft, problem } = screen, shared = { engine: engine.value, suggestion, draft, problem,
      onDraft: (draft: Draft) => setScreen({ at: 'setup', suggestion, draft, problem: draft.step === screen.draft.step ? problem : undefined }) }
    return draft.step === 'sound' ? <Sound {...shared} onMix={() => void mix(draft, suggestion)} />
      : <Studio {...shared} hovering={hovering} onBack={home} onAdd={from => void window.api[from]().then(chosen => addMore(chosen, draft, suggestion))} />
  }
  if (screen.at === 'reading') {
    return <Working title={`Listening to ${plural(screen.count, 'recording')}`} label="Reading"
      note="Working out which instruments these are. Your recordings are only read, never changed." />
  }
  if (screen.at === 'mixing') {
    return <Working title={`Mixing ${screen.draft.name}`} label="Mixing" note="Your recordings are only read, never changed." />
  }
  if (screen.at === 'results') return <Results key={screen.project.key} opened={screen.project} ask={screen.ask} onBack={home} />
  return <Home engine={engine} problem={problem} hovering={hovering}
    onRetry={connect} onAdd={from => void window.api[from]().then(read)} onOpen={folder => void open(folder)} />
}
