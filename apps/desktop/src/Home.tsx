import { useEffect, useState } from 'react'
import { AiSettings } from './AiSettings'
import { LookButton } from './Look'
import type { EngineInfo, ProjectSummary, Result } from './types'
import { colour, plural, when } from './words'

interface Props {
  engine: Result<EngineInfo> | null; problem: string; hovering: boolean
  onRetry(): void; onAdd(from: 'pickAudio' | 'pickFolder'): void; onOpen(folder: string | null): void
}

export function Home({ engine, problem, hovering, onRetry, onAdd, onOpen }: Props) {
  const [songs, setSongs] = useState<ProjectSummary[]>([])
  useEffect(() => { void window.api.listProjects().then(setSongs) }, [])
  const [settings, setSettings] = useState(false)
  const ready = Boolean(engine?.ok)

  return (
    <main className="home">
      <LookButton />
      <section className={`drop ${hovering ? 'hovering' : ''}`}>
        <div className="tails" aria-hidden="true">
          {[92, 64, 78, 46, 70].map((width, i) => <i key={i} style={{ width: `${width}%`, background: colour(i) }} />)}
        </div>
        <div>
          <h1>Drop a song’s folder here</h1>
          <p>Add every track of one song: WAV, FLAC or AIFF. You get back a mix, a master and each cleaned-up track.</p>
          <div className="ways">
            <button className="primary" disabled={!ready} onClick={() => onAdd('pickFolder')}>Choose a folder</button>
            <button disabled={!ready} onClick={() => onAdd('pickAudio')}>Choose files</button>
          </div>
          <p className="quiet">A folder brings in all its tracks at once. To pick several files, hold Ctrl while you click them.</p>
        </div>
      </section>

      {problem && <p className="problem" role="alert">{problem}</p>}
      {engine && !engine.ok && (
        <p className="problem" role="alert">The audio engine did not start. {engine.message} <button onClick={onRetry}>Try again</button></p>
      )}

      <section className="songs">
        <header>
          <h2>Your songs</h2>
          <button disabled={!ready} onClick={() => onOpen(null)}>Open a song folder</button>
        </header>
        {songs.length === 0 ? <p className="quiet">Songs you mix will be listed here.</p> : (
          <ul>
            {songs.map(song => (
              <li key={song.folder}>
                <button disabled={!ready || song.missing} onClick={() => onOpen(song.folder)}>
                  <strong>{song.name}</strong>
                  <span>{song.missing ? 'Not found. It may have been moved or deleted.' : plural(song.versions, 'version')}</span>
                  <span>{when(song.changed)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <footer className="quiet">
        {engine?.ok ? `Audio engine ${engine.value.version} is ready. Your recordings never leave this computer.`
          : engine ? '' : 'Starting the audio engine'} <button onClick={() => setSettings(true)}>AI settings</button>
      </footer>
      {settings && <AiSettings onClose={() => setSettings(false)} />}
    </main>
  )
}
