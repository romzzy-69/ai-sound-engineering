import { useEffect, useRef, useState } from 'react'
import { begin, finish, readShape, resume } from './clips'
import { LookButton } from './Look'
import type { History, Track } from './song'
import { Timeline, type Recording } from './Timeline'
import type { Clip, KeptClip, OpenProject, Version } from './types'
import { Working } from './Working'

interface Props {
  project: OpenProject; version: Version; next: number
  onBusy(busy: boolean): void; onMade(project: OpenProject): void; onClose(): void
}

/** The timeline of a finished version. Changing it makes a new version, and the old one stays. */
export function Arrange({ project, version, next, onBusy, onMade, onClose }: Props) {
  const [history, setHistory] = useState<History | null>(null)
  const [recordings, setRecordings] = useState<Map<string, Recording>>(new Map())
  const [making, setMaking] = useState(false)
  const [problem, setProblem] = useState('')
  const began = useRef<Track[]>([])
  const folder = `${project.folder}\\Originals\\`

  useEffect(() => {
    let current = true
    void window.api.arrangement(project.folder, version.number).then(found => {
      if (!current) return
      if (!found.ok) return setProblem(found.message)
      const long = new Map(found.value.recordings.map(r => [folder + r.file, r.duration_s]))
      const gains = new Map(version.tracks.map(t => [folder + t.original, t.original_gain_db]))
      setRecordings(new Map(found.value.recordings.map(({ file, duration_s, shape: text }) => {
        const shape = readShape(text)
        return [folder + file, { name: file, duration: duration_s, shape, loudest: Math.max(1, shape.reduce((a, b) => Math.max(a, b), 0)), gainDb: gains.get(folder + file) ?? 0 }]
      })))
      began.current = found.value.tracks.map(({ name, part, role, file, offset_s, clips }) => {
        const own = folder + file
        return { id: name, name, group: part, part, role, own, mic: 'close', focus: false, sure: true, pieces: clips
          ? resume(own, clips.map(({ file: other, ...c }): Clip => ({ ...c, ...other && { path: folder + other } })), path => long.get(path)!)
          : begin(own, long.get(own)!, offset_s) }
      })
      setHistory({ past: [], tracks: began.current, future: [] })
    })
    return () => { current = false }
  }, [project.folder, version.number])

  const kept = (t: Track): KeptClip[] | null => finish(t)?.map(({ path, ...c }) => ({ ...c, file: path ? path.slice(folder.length) : null })) ?? null
  const changed = Object.fromEntries(history ? began.current.flatMap(before => {
    const now = history.tracks.find(t => t.id === before.id), to = now ? kept(now) : []
    return JSON.stringify(to) === JSON.stringify(kept(before)) ? [] : [[before.id, to]]
  }) : [])
  const empty = history?.tracks.every(t => !t.pieces.length)

  const make = async () => {
    setMaking(true); setProblem(''); onBusy(true)
    const made = await window.api.rearrange(project.folder, version.number, changed)
    setMaking(false); onBusy(false)
    if (!made.ok) return setProblem(made.kind === 'cancelled' ? 'Stopped. Nothing was saved.' : made.message)
    onMade(made.value)
  }

  if (making) return <Working title={`Making version ${next}`} label={`Making version ${next}`} note={`Version ${version.number} stays as it is.`} />
  return (
    <main className="whole">
      {history ? <Timeline history={history} onHistory={setHistory} recordings={recordings}
        start={<><button onClick={onClose}>Close without changing</button><h1>{project.name}</h1></>}
        end={<><LookButton /><button className="primary" disabled={empty || !Object.keys(changed).length} onClick={() => void make()}>Make version {next}</button></>}
        notice={problem && <div className="notices"><p className="problem" role="alert">{problem}</p></div>} />
        : <div className="bar"><button onClick={onClose}>Close</button><p role="status">{problem || 'Opening the timeline'}</p></div>}
    </main>
  )
}
