import { useEffect, useRef, useState } from 'react'
import type { ExportItem, OpenProject, Version } from './types'

const ITEMS: [ExportItem, string, string][] = [
  ['master', 'Master', 'The finished song, to share or upload.'],
  ['mix', 'Mix before mastering', 'For someone else to master.'],
  ['tracks', 'Processed tracks', 'One file per recording plus the reverb, all the same length. Together they make the mix.'],
  ['originals', 'Original recordings', 'Exact copies of what you imported.'],
  ['report', 'Report', 'What was done and why, as text.'],
]

export function Export({ project, version, onClose }: { project: OpenProject; version: Version; onClose(): void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [items, setItems] = useState<ExportItem[]>(['master'])
  const [bits, setBits] = useState('24')
  const [rate, setRate] = useState(0)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [saved, setSaved] = useState('')
  useEffect(() => dialog.current?.showModal(), [])

  const save = async () => {
    setBusy(true); setProblem(''); setSaved('')
    const made = await window.api.exportFiles({ folder: project.folder, version: version.number, items, bit_depth: bits, sample_rate: rate || null })
    setBusy(false)
    if (made?.ok) setSaved(made.value)
    else if (made) setProblem(made.message)
  }
  const converts = items.some(i => ['master', 'mix', 'tracks'].includes(i))
  return (
    <dialog ref={dialog} onClose={onClose} onCancel={e => { if (busy) e.preventDefault() }} aria-labelledby="export-title">
      <h2 id="export-title">Export version {version.number}</h2>
      <fieldset>
        <legend className="hidden">Files</legend>
        {ITEMS.map(([id, label, about]) => (
          <label key={id}><input type="checkbox" checked={items.includes(id)}
            onChange={e => setItems(e.target.checked ? [...items, id] : items.filter(i => i !== id))} /><strong>{label}</strong><span>{about}</span></label>
        ))}
      </fieldset>
      <div className="formats">
        <label>Bit depth <select value={bits} disabled={!converts} onChange={e => setBits(e.target.value)}>
          <option value="16">16-bit (CD)</option><option value="24">24-bit</option><option value="32f">32-bit float</option></select></label>
        <label>Sample rate <select value={rate} disabled={!converts} onChange={e => setRate(Number(e.target.value))}>
          <option value={0}>Same as the song ({version.sample_rate / 1000} kHz)</option>
          {[44100, 48000, 88200, 96000].filter(r => r !== version.sample_rate).map(r => <option key={r} value={r}>{r / 1000} kHz</option>)}</select></label>
      </div>
      {problem && <p className="problem" role="alert">{problem}</p>}
      {saved && <p className="saved" role="status">Exported to {saved} <button onClick={() => window.api.showFolder(saved)}>Show folder</button></p>}
      <p className="quiet">Files go into a new folder each time, so nothing is replaced.</p>
      <div className="buttons">
        <button disabled={busy} onClick={() => dialog.current?.close()}>Close</button>
        <button className="primary" disabled={busy || !items.length} onClick={() => void save()}>{busy ? 'Exporting' : 'Choose where to export'}</button>
      </div>
    </dialog>
  )
}
