import type { Measurements, Report, Version } from './types'
import { clock, DELIVERY, title } from './words'

const NUMBERS: [string, keyof Measurements, string][] = [
  ['Loudness', 'integrated_lufs', 'LUFS'], ['Highest peak', 'true_peak_dbtp', 'dBTP'],
  ['Quiet-to-loud range', 'loudness_range_lu', 'LU'], ['Lost when played in mono', 'mono_loss_lu', 'LU'],
]

export function Details({ report, version, onBlindTest }: { report: Report; version: Version; onBlindTest(): void }) {
  const { warnings, mix_decisions, master_decisions, measurements } = report.report
  const both = [measurements['Mix (unmastered)'], measurements.Master]
  return (
    <>
      {warnings.length > 0 && <><h2>Worth knowing</h2><ul className="warnings">{warnings.map(w => <li key={w}>{w}</li>)}</ul></>}
      <details>
        <summary>What was done, and why</summary>
        <p>{title(version.style)} style, {(DELIVERY[version.delivery]?.[0] ?? version.delivery).toLowerCase()} loudness, {clock(version.duration_s)} long.</p>
        <h3>Mix</h3>
        <ul>{mix_decisions.map(d => <li key={d}>{d}</li>)}</ul>
        {report.plan.mix.parts.filter(p => p.operations.length).map(p => (
          <div key={p.name}><h3>{p.name}</h3><ul>{p.operations.map((op, i) => <li key={i}>{op.reason}</li>)}</ul></div>
        ))}
        <h3>Master</h3>
        <ul>{master_decisions.map(d => <li key={d}>{d}</li>)}</ul>
        <table>
          <thead><tr><th>Measured</th><th>Mix</th><th>Master</th></tr></thead>
          <tbody>{NUMBERS.map(([label, key, unit]) => (
            <tr key={key}><th>{label}</th>{both.map((m, i) => <td key={i}>{m[key] === null ? 'Too quiet' : `${m[key]!.toFixed(1)} ${unit}`}</td>)}</tr>
          ))}</tbody>
        </table>
        <p><button onClick={onBlindTest}>Take the blind test</button> Hear three unnamed versions and pick a favourite, in your web browser.</p>
      </details>
    </>
  )
}
