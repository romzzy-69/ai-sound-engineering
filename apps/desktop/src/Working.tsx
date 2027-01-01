import { useEffect, useState } from 'react'
import type { Progress } from './types'

export function useProgress(): Progress {
  const [progress, setProgress] = useState<Progress>({ stage: 'Starting', done: 0 })
  useEffect(() => window.api.onProgress(setProgress), [])
  return progress
}

export function ProgressBar({ label }: { label: string }) {
  const { stage, done } = useProgress()
  const [stopping, setStopping] = useState(false)
  return (
    <div className="progress">
      <progress aria-label={label} max={1} value={done} />
      <p aria-live="polite">{stopping ? 'Stopping' : stage}</p>
      <button disabled={stopping} onClick={() => { setStopping(true); window.api.cancel() }}>Stop</button>
    </div>
  )
}

export function Working({ title, label, note }: { title: string; label: string; note: string }) {
  return (
    <main className="working">
      <h1>{title}</h1>
      <ProgressBar label={label} />
      <p className="quiet">{note}</p>
    </main>
  )
}
