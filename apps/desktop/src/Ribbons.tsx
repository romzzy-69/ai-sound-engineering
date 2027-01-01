import { useEffect, useMemo, useRef } from 'react'
import { groupGain, type PartState, type PartStates } from './listening'
import type { Player } from './player'
import type { Report } from './types'
import { clock, colour } from './words'

/** A ribbon as thick as the instrument is loud. 45 dB below the loudest moment of the song is a hairline. */
function shape(level: number[], loudest: number): string {
  const half = level.map(v => Math.max(0.01, Math.min(1, 1 + (20 * Math.log10(Math.max(v, 1e-9) / loudest)) / 45)) * 48)
  const top = half.map((h, i) => `${i},${(50 - h).toFixed(1)}`)
  const bottom = half.map((h, i) => `${i},${(50 + h).toFixed(1)}`).reverse()
  return `M${top.join('L')}L${bottom.join('L')}Z`
}

interface Props {
  timeline: Report['timeline']; duration: number; player: Player; playing: boolean
  states: PartStates; onState(part: string, edit: Partial<PartState>): void
}

export function Ribbons({ timeline, duration, player, playing, states, onState }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const seek = useRef<HTMLInputElement>(null)
  const time = useRef<HTMLSpanElement>(null)
  const shapes = useMemo(() => {
    const loudest = Math.max(1e-9, ...timeline.parts.flatMap(p => p.level))
    return timeline.parts.map(p => ({ name: p.name, path: shape(p.level, loudest), bins: p.level.length - 1 }))
  }, [timeline])

  // The playhead moves straight on the page, without re-drawing everything sixty times a second.
  const show = () => {
    const at = player.tick()
    box.current?.style.setProperty('--at', String(at / duration))
    if (time.current) time.current.textContent = `${clock(at)} of ${clock(duration)}`
    if (seek.current) { seek.current.value = String(at); seek.current.setAttribute('aria-valuetext', clock(at)) }
  }
  useEffect(() => {
    show()
    if (!playing) return
    let frame = requestAnimationFrame(function next() { show(); frame = requestAnimationFrame(next) })
    return () => cancelAnimationFrame(frame)
  })

  return (
    <div className="ribbons" ref={box}>
      <ul>
        {shapes.map((part, i) => {
          const state = states[part.name]
          return (
            <li key={part.name} className={groupGain(states, part.name) === 0 ? 'silent' : ''} style={{ color: colour(i) }}>
              <div className="controls">
                <strong>{part.name}</strong>
                <button aria-pressed={state.solo} aria-label={`Solo ${part.name}`} onClick={() => onState(part.name, { solo: !state.solo })}>Solo</button>
                <button aria-pressed={state.mute} aria-label={`Mute ${part.name}`} onClick={() => onState(part.name, { mute: !state.mute })}>Mute</button>
                <input type="range" min={0} max={1} step={0.01} value={state.volume} aria-label={`Listening volume of ${part.name}`}
                  onChange={e => onState(part.name, { volume: Number(e.target.value) })} />
              </div>
              <div className="band" aria-hidden="true">
                {['ahead', 'played'].map(half => (
                  <svg key={half} className={half} viewBox={`0 0 ${part.bins} 100`} preserveAspectRatio="none"><path d={part.path} /></svg>
                ))}
              </div>
            </li>
          )
        })}
      </ul>
      <input ref={seek} className="seek" type="range" min={0} max={duration} step={0.01} defaultValue={0} aria-label="Position in the song"
        onChange={e => { player.seek(Number(e.target.value)); show() }} />
      <span className="time" ref={time} />
    </div>
  )
}
