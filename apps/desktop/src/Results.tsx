import { useCallback, useEffect, useRef, useState } from 'react'
import { Arrange } from './Arrange'
import { Assisted } from './Assisted'
import { Details } from './Details'
import { Export } from './Export'
import { groupGain, programFor, type PartState, type PartStates } from './listening'
import { LookButton } from './Look'
import { Player } from './player'
import { Ribbons } from './Ribbons'
import type { ListenTo, OpenProject, Report, Version } from './types'
import { ProgressBar } from './Working'
import { when } from './words'

const LISTEN: [ListenTo, string, string][] = [
  ['master', 'Master', 'The finished song, ready to share.'],
  ['mix', 'Mix before mastering', 'The processed tracks together, without the final mastering.'],
  ['originals', 'Original recordings', 'Your untouched recordings, balanced to the same levels but with no processing.'],
]
const fresh = (version: Version): PartStates =>
  Object.fromEntries(version.tracks.map(t => [t.part, { solo: false, mute: false, volume: 1 }]))

/** `ask` is a request for the AI that the user already made while setting the song up. */
export function Results({ opened, ask, onBack }: { opened: OpenProject; ask?: string; onBack(): void }) {
  const [project, setProject] = useState(opened)
  const [number, setNumber] = useState(opened.versions.at(-1)!.number)
  const version = project.versions.find(v => v.number === number)!
  const [report, setReport] = useState<Report | null>(null)
  const [listen, setListen] = useState<ListenTo>('master')
  const [match, setMatch] = useState(false)
  const [states, setStates] = useState<PartStates>(() => fresh(version))
  const [volume, setVolume] = useState(1)
  const [request, setRequest] = useState('')
  const [questions, setQuestions] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [ai, setAi] = useState(Boolean(ask || opened.versions.at(-1)!.assisted))
  const [exporting, setExporting] = useState(false)
  const [arranging, setArranging] = useState(false)
  const [problem, setProblem] = useState('')
  const [, redraw] = useState(0)

  const live = useRef(states)
  live.current = states
  const editing = useRef(false)
  editing.current = arranging // the timeline has a player of its own
  const showing = useRef<ListenTo>(listen)
  showing.current = listen
  const makePlayer = () => new Player(version.sample_rate, programFor(project.key, version, listen, match),
    group => showing.current === 'master' && !group ? 1 : groupGain(live.current, group), () => redraw(n => n + 1), setProblem)
  const player = useRef<Player>(null!)
  player.current ??= makePlayer()

  useEffect(() => () => player.current.close(), [])
  useEffect(() => {
    let current = true
    void window.api.report(project.folder, number).then(r => {
      if (!current) return
      if (r.ok) setReport(r.value)
      else setProblem(r.message)
    })
    return () => { current = false }
  }, [project.folder, number])

  const choose = useCallback((next: { listen?: ListenTo; match?: boolean; version?: Version }) => {
    const to = { listen, match, version, ...next }
    setListen(to.listen); setMatch(to.match); setNumber(to.version.number)
    showing.current = to.listen
    player.current.setProgram(programFor(project.key, to.version, to.listen, to.match))
  }, [listen, match, version, project.key])

  const setPart = (part: string, edit: Partial<PartState>) => {
    const next = { ...states, [part]: { ...states[part], ...edit } }
    setStates(next)
    live.current = next
    // The master is one finished file, so listening to single instruments moves to the tracks behind it.
    if (listen === 'master') choose({ listen: 'mix' })
    else player.current.refreshGroups()
  }

  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      const on = event.target as HTMLElement
      if (editing.current || event.code !== 'Space' || on.closest('button, textarea, select, dialog, summary, input:not([type=range])')) return
      event.preventDefault()
      if (player.current.playing) player.current.pause()
      else void player.current.play()
    }
    window.addEventListener('keydown', press)
    return () => window.removeEventListener('keydown', press)
  }, [])

  const revise = async () => {
    setProblem(''); setQuestions([])
    const checked = await window.api.checkRequest(project.folder, number, request)
    if (!checked.ok) return setProblem(checked.message)
    if (checked.value.questions.length) return setQuestions(checked.value.questions)
    setBusy(true)
    const made = await window.api.revise(project.folder, number, request)
    setBusy(false)
    if (!made.ok) return setProblem(made.kind === 'cancelled' ? 'Stopped. Nothing was saved.' : made.message)
    setRequest('')
    showNewest(made.value)
  }
  const showNewest = (now: OpenProject) => {
    const latest = now.versions.at(-1)!
    setProject(now); setNumber(latest.number)
    player.current.setProgram(programFor(now.key, latest, listen, match))
  }

  const playing = player.current.playing
  const next = Math.max(...project.versions.map(v => v.number)) + 1
  const anyHeld = Object.values(states).some(s => s.solo || s.mute)
  if (arranging) {
    return <Arrange key={number} project={project} version={version} next={next} onBusy={setBusy}
      onMade={now => { setArranging(false); showNewest(now) }} onClose={() => setArranging(false)} />
  }
  return (
    <main className="results">
      <nav>
        <button onClick={onBack} disabled={busy}>Back to songs</button>
        <h1>{project.name}</h1>
        <span>Version {number}</span>
        <LookButton />
        <button className="primary" disabled={busy} onClick={() => setExporting(true)}>Export</button>
      </nav>
      {problem && <p className="problem" role="alert">{problem} <button onClick={() => setProblem('')}>Dismiss</button></p>}

      <section className="player" aria-label="Player">
        <div className="listen" role="radiogroup" aria-label="What you hear">
          {LISTEN.map(([id, label]) => (
            <label key={id}><input type="radio" name="listen" checked={listen === id} onChange={() => choose({ listen: id })} /><span>{label}</span></label>
          ))}
        </div>
        <p className="quiet">{LISTEN.find(l => l[0] === listen)![2]}{listen !== 'master' && anyHeld && ' The shared reverb is silent while you solo or mute.'}</p>
        {report && <Ribbons timeline={report.timeline} duration={version.duration_s} player={player.current} playing={playing} states={states} onState={setPart} />}
        <div className="transport">
          <button className="play" onClick={() => playing ? player.current.pause() : void player.current.play()}>{playing ? 'Pause' : 'Play'}</button>
          <button disabled={busy || !report?.changes_allowed} onClick={() => { player.current.pause(); setArranging(true) }}>Edit the timeline</button>
          <label className="check"><input type="checkbox" checked={match} onChange={e => choose({ match: e.target.checked })} /> Compare at the same loudness</label>
          <label className="volume">Volume <input type="range" min={0} max={1} step={0.01} value={volume}
            onChange={e => { setVolume(Number(e.target.value)); player.current.setVolume(Number(e.target.value) ** 2) }} /></label>
        </div>
        <p className="quiet">Solo, mute and volume only change what you hear now. They never change the files.</p>
      </section>

      <div className="below">
        <section className="ask">
          <h2><label htmlFor="request">What should change?</label></h2>
          {(ai || !busy) && (
            <div className="modes" role="radiogroup" aria-label="Who works it out">
              <label className="check"><input type="radio" name="mode" checked={!ai} disabled={busy} onChange={() => setAi(false)} /> Automatic, on this computer</label>
              <label className="check"><input type="radio" name="mode" checked={ai} disabled={busy} onChange={() => setAi(true)} /> Gemini, with your own key</label>
            </div>
          )}
          {ai ? <Assisted project={project} version={number} next={next} first={project === opened ? ask : undefined}
            onBusy={setBusy} onMade={showNewest} onAutomatic={() => setAi(false)} />
          : busy ? <ProgressBar label={`Making version ${next}`} /> : (
            <form onSubmit={e => { e.preventDefault(); void revise() }}>
              <textarea id="request" rows={3} maxLength={2000} value={request} onChange={e => { setRequest(e.target.value); setQuestions([]) }}
                onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && request.trim()) { e.preventDefault(); void revise() } }}
                placeholder={`For example: ${version.tracks[0].part.toLowerCase()} a little louder, or too much reverb`} />
              {questions.length > 0 && <ul className="questions" role="alert">{questions.map(q => <li key={q}>{q}</li>)}</ul>}
              <button className="primary" disabled={!request.trim()}>Make version {next}</button>
              <p className="quiet">Starts from version {number}, and is worked out again from your original recordings.</p>
            </form>
          )}
          {report && <Details report={report} version={version} onBlindTest={() => window.api.openBlindTest(project.folder, number)} />}
        </section>

        <section className="versions">
          <h2>Versions</h2>
          <ol reversed>
            {[...project.versions].reverse().map(v => (
              <li key={v.number}>
                <button aria-current={v.number === number} onClick={() => choose({ version: v })}>
                  <strong>Version {v.number}</strong>
                  <span className="quiet">{v.parent ? `From version ${v.parent}, ` : ''}{when(v.created)}</span>
                  {v.request && <q>{v.request}</q>}
                  {v.assisted && <span className="quiet">Suggested by {v.assisted.provider}</span>}
                  {v.changes.map(c => <span key={c}>{c}</span>)}
                </button>
              </li>
            ))}
          </ol>
        </section>
      </div>
      {exporting && <Export project={project} version={version} onClose={() => setExporting(false)} />}
    </main>
  )
}
