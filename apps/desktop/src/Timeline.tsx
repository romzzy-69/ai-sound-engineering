import { useEffect, useLayoutEffect, useReducer, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import {
  barAt, beatOf, canSplit, duplicate, endOf, finish, heard, hold, lines, move, paste, readTime, remove, snap, split, together, trim, writeTime,
  type Edge, type Held, type Tempo,
} from './clips'
import { Icon } from './Icon'
import { Player } from './player'
import { belong, changeRole, describeInstrument, homes, record, redo, setMic, undo, without, type History, type Track } from './song'
import type { EngineInfo, Mic } from './types'
import { Wave } from './Wave'
import { colour, MIC } from './words'

/** What the timeline knows about a recording. gainDb brings it to an even loudness for listening. */
export interface Recording { name: string; duration: number; shape: Uint8Array; loudest: number; gainDb: number; about?: string }
interface Props {
  history: History; onHistory(next: History): void
  recordings: Map<string, Recording>
  /** With the engine's list of instruments, tracks can be named and sorted. Without it they can only be cut and placed. */
  engine?: EngineInfo
  start: ReactNode; end: ReactNode; notice?: ReactNode
}

interface Drag { row: number; x: number; y: number; grabbed: number; keys: Set<number>; edge: Edge | null; moved: boolean }
interface Box { x: number; y: number; toX: number; toY: number; add: Set<number> }

const HEAD = 272, RULER = 44, CLOSEST = 400, SNAP_PX = 8
const SIGNATURES = ['2/4', '3/4', '4/4', '5/4', '6/8', '7/8', '12/8']
const SNAPS = { clips: 'Snap to clips', beats: 'Snap to clips and beats', off: 'Do not snap' }

/** The tempo is only for the ruler, so the last one used is remembered on this computer and nowhere else. */
function savedTempo(): Tempo {
  const [bpm, beats, note] = (localStorage.getItem('tempo') ?? '').split(' ').map(Number)
  return bpm >= 30 && bpm <= 300 && SIGNATURES.includes(`${beats}/${note}`) ? { bpm, beats, note } : { bpm: 120, beats: 4, note: 4 }
}

/** A time the user can type. It only counts once they press Enter or leave the box. */
function TimeBox({ label, value, onSet }: { label: string; value: number; onSet(to: number): void }) {
  const [text, setText] = useState<string | null>(null)
  const done = () => {
    const to = text === null ? null : readTime(text)
    setText(null)
    if (to !== null && Math.abs(to - value) > 1e-4) onSet(to)
  }
  return (
    <label>{label} <input value={text ?? writeTime(value)} inputMode="decimal" spellCheck={false} onChange={e => setText(e.target.value)} onBlur={done}
      onKeyDown={e => { if (e.key === 'Enter') done(); if (e.key === 'Escape') setText(null) }} /></label>
  )
}

export function Timeline({ history, onHistory, recordings, engine, start, end: finishing, notice }: Props) {
  const saved = history.tracks
  const [preview, setPreview] = useState<Track[] | null>(null)
  const [chosen, setChosen] = useState<Set<number>>(new Set())
  const [at, setAt] = useState<string | null>(null) // the track shown below
  const [held, setHeld] = useState<Held[]>([]) // copied clips
  const [solo, setSolo] = useState<Set<string>>(new Set())
  const [mute, setMute] = useState<Set<string>>(new Set())
  const [zoom, setZoom] = useState(0) // 0 shows the whole song, 1 is as close as it gets
  const [tall, setTall] = useState(88)
  const [view, setView] = useState({ left: 0, width: 800 })
  const [snapping, setSnapping] = useState<keyof typeof SNAPS>('clips')
  const [tempo, setTempoNow] = useState(savedTempo)
  const [bpm, setBpm] = useState(String(tempo.bpm))
  const [clicking, setClicking] = useState(false) // always off at first, so that nobody is surprised by it
  const [volume, setVolume] = useState(1)
  const [area, setArea] = useState<Box | null>(null)
  const [note, setNote] = useState('')
  const [urls, setUrls] = useState<Map<string, string>>(new Map())
  const [, redraw] = useReducer((n: number) => n + 1, 0)

  const lanes = preview ?? saved
  const pieces = lanes.flatMap(l => l.pieces)
  const end = Math.max(20, ...saved.flatMap(l => l.pieces.map(endOf))) // a drag must not change the scale under the pointer
  const length = Math.max(end * (zoom ? 1.25 : 1.04), ...pieces.map(p => endOf(p) + 2))
  const furthest = Math.max(view.width / (end * 1.04), 0.1)
  const scale = furthest * (Math.max(CLOSEST, furthest) / furthest) ** zoom
  const primary = pieces.find(p => chosen.has(p.key))
  const groups = [...new Set(lanes.map(t => t.group))]
  const mates = (t: Track) => lanes.filter(x => x.group === t.group)
  const label = (t: Track) => mates(t).length > 1 ? `${t.part}: ${t.name}` : t.part
  const track = lanes.find(t => t.id === at)

  const setTempo = (to: Tempo) => { setTempoNow(to); localStorage.setItem('tempo', `${to.bpm} ${to.beats} ${to.note}`) }

  // --- listening
  const hears = useRef({ solo, mute })
  hears.current = { solo, mute }
  const player = useRef<Player>(null!)
  player.current ??= new Player(48000, { sources: [], levelDb: 0, durationS: length }, id => {
    const now = hears.current
    return now.solo.size ? Number(now.solo.has(id!)) : Number(!now.mute.has(id!))
  }, redraw, setNote)
  useEffect(() => () => player.current.close(), [])
  const program = (to: Map<string, string>) => ({
    durationS: Math.max(1, ...saved.flatMap(l => l.pieces.map(endOf))), levelDb: 4 - 10 * Math.log10(Math.max(1, groups.length)),
    sources: saved.flatMap(t => {
      const longest = [...t.pieces].sort((a, b) => b.long - a.long)[0] // recordings that share a track keep their own balance
      return longest ? heard(t, path => to.get(path), recordings.get(longest.path)!.gainDb) : []
    }),
  })
  const arrangement = JSON.stringify(saved.map(l => [l.id, l.own, finish(l)]))
  useEffect(() => player.current.setProgram(program(urls)), [arrangement, urls])
  useEffect(() => player.current.refreshGroups(), [solo, mute])
  useEffect(() => player.current.setClick(clicking ? { every: beatOf(tempo), bar: tempo.beats } : null), [clicking, tempo])
  const metronome = () => { setClicking(!clicking); setNote(clicking ? '' : 'The metronome follows the tempo you type. It is never in your mix.') }
  const play = async () => {
    if (player.current.playing) return player.current.pause()
    setNote('')
    const missing = [...new Set(saved.flatMap(t => t.pieces.map(p => p.path)))].filter(p => !urls.has(p))
    if (missing.length) {
      setNote('Getting your recordings ready to play')
      const ready = await window.api.previewUrls(missing)
      if (!ready.ok) return setNote(ready.message)
      setNote('')
      const next = new Map([...urls, ...missing.map((p, i): [string, string] => [p, ready.value[i]])])
      setUrls(next)
      player.current.setProgram(program(next))
    }
    await player.current.play()
  }

  // --- the view
  const box = useRef<HTMLDivElement>(null)
  const sheet = useRef<HTMLDivElement>(null)
  const clock = useRef<HTMLOutputElement>(null)
  const look = () => {
    const b = box.current
    if (b) setView(was => { const left = b.scrollLeft, width = Math.max(200, b.clientWidth - HEAD); return was.left === left && was.width === width ? was : { left, width } })
  }
  useLayoutEffect(() => {
    look()
    const watch = new ResizeObserver(look)
    watch.observe(box.current!)
    return () => watch.disconnect()
  }, [])
  const keep = useRef<{ time: number; x: number } | null>(null)
  const zoomTo = (to: number, x?: number) => {
    const time = x === undefined ? player.current.position : (view.left + x) / scale, px = time * scale - view.left
    keep.current = { time, x: x ?? (px >= 0 && px <= view.width ? px : view.width / 2) }
    setZoom(Math.min(1, Math.max(0, to)))
  }
  useLayoutEffect(() => { // what was under the pointer, or the playhead, stays where it was
    if (keep.current) box.current!.scrollLeft = keep.current.time * scale - keep.current.x
    keep.current = null
    look()
  }, [scale])

  const show = () => {
    const now = player.current.tick(), on = box.current
    sheet.current?.style.setProperty('--playhead', `${HEAD + now * scale}px`)
    if (clock.current) clock.current.textContent = writeTime(now, 2)
    if (clock.current) clock.current.dataset.bar = barAt(now, tempo)
    if (on && player.current.playing && !drag.current && (now * scale < on.scrollLeft || now * scale > on.scrollLeft + view.width)) on.scrollLeft = now * scale - 40
  }
  const playing = player.current.playing
  const goTo = (to: number) => { player.current.seek(to); show(); redraw() }
  const spot = (x: number, y: number) => { // in the sheet's own pixels, from the start of the song and the top of the first track
    const from = sheet.current!.getBoundingClientRect()
    return { x: x - from.left - HEAD, y: y - from.top - RULER }
  }
  const drawn = lines(tempo, scale, view.left / scale, (view.left + view.width) / scale)

  // --- editing
  const commit = (next: Track[]) => { setPreview(null); onHistory(record(history, next)); setNote('') }
  const step = (to: History) => { setPreview(null); setNote(''); onHistory(to) }
  const cut = () => { if (canSplit(saved, chosen, player.current.position)) commit(split(saved, chosen, player.current.position) as Track[]) }
  const erase = () => { if (chosen.size) { commit(remove(saved, chosen) as Track[]); setChosen(new Set()) } }
  const copy = () => { if (chosen.size) { setHeld(hold(saved, chosen)); setNote('Copied. Ctrl+V puts it at the playhead.') } }
  const add = ({ lanes: next, made }: ReturnType<typeof paste>) => { if (made.length) { commit(next as Track[]); setChosen(new Set(made)) } }
  const place = (to: number) => { if (primary) commit(move(saved, chosen, to - primary.at_s) as Track[]) }
  const pull = (edge: Edge, by: number) => { if (primary) commit(trim(saved, new Set(together(saved, primary.key).filter(k => chosen.has(k))), edge, by) as Track[]) }
  const drop = (id: string) => { commit(without(saved, id)); setAt(null); setNote('Left out of the song. The file is still on your computer. Undo brings it back.') }

  const drag = useRef<Drag | null>(null), sweep = useRef<Box | null>(null)
  const pointer = useRef({ x: 0, y: 0, free: false }), crawl = useRef(0)
  const follow = () => {
    const now = spot(pointer.current.x, pointer.current.y), d = drag.current
    if (sweep.current) {
      const s = { ...sweep.current, toX: now.x, toY: now.y }, [from, to] = [Math.min(s.x, s.toX) / scale, Math.max(s.x, s.toX) / scale]
      sweep.current = s
      if (Math.hypot(s.toX - s.x, s.toY - s.y) < 4) return
      setArea(s)
      const [first, last] = [Math.floor(Math.min(s.y, s.toY) / tall), Math.floor(Math.max(s.y, s.toY) / tall)]
      setChosen(new Set([...s.add, ...saved.flatMap((l, i) => i < first || i > last ? [] : l.pieces.filter(p => p.at_s < to && endOf(p) > from).map(p => p.key))]))
    }
    if (!d || (!d.moved && Math.hypot(now.x - d.x, now.y - d.y) < 4)) return
    d.moved = true
    let by = (now.x - d.x) / scale
    if (snapping !== 'off' && !pointer.current.free) {
      const mine = saved.flatMap(l => l.pieces).find(p => p.key === d.grabbed)!
      const points = [0, player.current.position, ...saved.flatMap(l => l.pieces).filter(p => !d.keys.has(p.key)).flatMap(p => [p.at_s, endOf(p)])]
      by = snap(d.edge === 'start' ? [mine.at_s] : d.edge === 'end' ? [endOf(mine)] : [mine.at_s, endOf(mine)], points, by, SNAP_PX / scale, snapping === 'beats' ? drawn.step : 0)
    }
    setPreview((d.edge ? trim(saved, d.keys, d.edge, by) : move(saved, d.keys, by, Math.floor(now.y / tall) - d.row)) as Track[])
  }
  const let_go = (keepIt: boolean) => {
    const moved = drag.current?.moved
    drag.current = null; sweep.current = null
    cancelAnimationFrame(crawl.current)
    setArea(null)
    if (moved && keepIt && preview) commit(preview)
    else setPreview(null)
  }
  /** Near an edge of the view, the song slides along under the pointer. */
  const slide = () => {
    const on = box.current, from = on?.getBoundingClientRect()
    if (!on || !from || !(drag.current ?? sweep.current)) return
    const near = (past: number) => Math.max(0, Math.min(1, past / 48)) * 14, { x, y } = pointer.current
    const right = near(x - from.right + 48) - near(from.left + HEAD + 48 - x), down = near(y - from.bottom + 30) - near(from.top + RULER + 12 - y)
    const before = [on.scrollLeft, on.scrollTop]
    if (drag.current?.moved || area) { on.scrollLeft += right; on.scrollTop += down }
    if (on.scrollLeft !== before[0] || on.scrollTop !== before[1]) live.current.follow()
    crawl.current = requestAnimationFrame(() => live.current.slide())
  }
  const begin = (event: PointerEvent) => {
    pointer.current = { x: event.clientX, y: event.clientY, free: event.altKey }
    crawl.current = requestAnimationFrame(() => live.current.slide())
  }
  const grab = (event: PointerEvent, key: number, row: number) => {
    if (event.button !== 0) return
    const family = together(saved, key), edge = ((event.target as HTMLElement).dataset.edge ?? null) as Edge | null
    let next = new Set(chosen)
    if (event.ctrlKey || event.shiftKey) family.forEach(k => chosen.has(key) ? next.delete(k) : next.add(k))
    else if (!chosen.has(key) || edge) next = new Set(family)
    setChosen(next); setAt(saved[row].id); setNote('')
    if (!next.has(key)) return
    drag.current = { row, ...spot(event.clientX, event.clientY), grabbed: key, keys: next, edge, moved: false }
    begin(event)
  }
  const press = (event: PointerEvent) => { // on an empty place: a click moves the playhead, and a drag selects
    if (event.button !== 0) return
    const from = spot(event.clientX, event.clientY)
    sweep.current = { ...from, toX: from.x, toY: from.y, add: event.ctrlKey || event.shiftKey ? chosen : new Set() }
    if (!event.ctrlKey && !event.shiftKey) setChosen(new Set())
    setAt(saved[Math.floor(from.y / tall)]?.id ?? null)
    begin(event)
  }

  const key = (event: KeyboardEvent) => {
    const on = event.target as HTMLElement
    if (on.closest('textarea, select, dialog, input:not([type=range])')) return
    const pressed = event.key.toLowerCase(), held_ = event.ctrlKey || event.metaKey
    if (pressed === ' ' && on.closest('button:not(.clip)')) return // the space bar presses that button
    const does = pressed === ' ' ? () => void play()
      : held_ && pressed === 'z' ? () => step(event.shiftKey ? redo(history) : undo(history)) : held_ && pressed === 'y' ? () => step(redo(history))
      : held_ && pressed === 'a' ? () => setChosen(new Set(pieces.map(p => p.key)))
      : held_ && pressed === 'd' ? () => add(duplicate(saved, chosen))
      : held_ && pressed === 'c' ? copy : held_ && pressed === 'x' ? () => { copy(); erase() }
      : held_ && pressed === 'v' ? () => { if (held.length) add(paste(saved, held, player.current.position)) }
      : held_ ? null
      : pressed === 'delete' || pressed === 'backspace' ? erase
      : pressed === 's' ? cut
      : pressed === 'c' ? metronome
      : pressed === 'home' ? () => goTo(0)
      : pressed === 'escape' ? () => { if (drag.current ?? sweep.current) let_go(false); else setChosen(new Set()) }
      : (pressed === 'arrowleft' || pressed === 'arrowright') && on.tagName !== 'INPUT'
        ? () => chosen.size ? commit(move(saved, chosen, (pressed === 'arrowleft' ? -1 : 1) * (event.shiftKey ? 0.1 : 0.01)) as Track[])
          : goTo(Math.max(0, player.current.position + (pressed === 'arrowleft' ? -1 : 1) * (event.shiftKey ? 5 : 1)))
      : null
    if (!does) return
    event.preventDefault()
    does()
  }
  const wheel = (event: WheelEvent) => {
    if (!event.ctrlKey) return
    event.preventDefault()
    zoomTo(zoom - event.deltaY / 1500, event.clientX - box.current!.getBoundingClientRect().left - HEAD)
  }

  // Listeners live as long as the timeline, and always reach the newest functions.
  const live = useRef({ follow, let_go, slide, key, wheel, show })
  live.current = { follow, let_go, slide, key, wheel, show }
  useEffect(() => {
    const on = box.current!, ending = new AbortController(), { signal } = ending
    const moved = (e: globalThis.PointerEvent) => {
      if (!drag.current && !sweep.current) return
      pointer.current = { x: e.clientX, y: e.clientY, free: e.altKey }
      live.current.follow()
    }
    const up = (e: globalThis.PointerEvent) => {
      const s = sweep.current
      if (s && Math.hypot(s.toX - s.x, s.toY - s.y) < 4) goToRef.current(s.x)
      if (drag.current || s) live.current.let_go(e.type === 'pointerup')
    }
    window.addEventListener('pointermove', moved, { signal })
    window.addEventListener('pointerup', up, { signal })
    window.addEventListener('pointercancel', up, { signal })
    window.addEventListener('keydown', e => live.current.key(e), { signal })
    on.addEventListener('wheel', e => live.current.wheel(e), { signal, passive: false }) // React's own listener cannot stop the page from zooming
    return () => { ending.abort(); cancelAnimationFrame(crawl.current) }
  }, [])
  const goToRef = useRef((_: number) => {})
  goToRef.current = x => goTo(Math.max(0, x / scale))
  useEffect(() => {
    show()
    if (!playing) return
    let frame = requestAnimationFrame(function next() { live.current.show(); frame = requestAnimationFrame(next) })
    return () => cancelAnimationFrame(frame)
  })

  const toggle = (set: Set<string>, id: string) => { const next = new Set(set); if (!next.delete(id)) next.add(id); return next }
  const usual = (role: string) => engine?.roles.find(r => r.id === role)?.name
  const kinds = [...new Set(engine?.roles.map(r => r.group) ?? [])]
  const calm = { onMouseDown: (e: { preventDefault(): void }) => e.preventDefault() } // so that the space bar keeps meaning play

  return (
    <div className="studio">
      <header className="bar">{start}<span className="gap" />{finishing}</header>
      <div className="tools" role="toolbar" aria-label="Edit">
        <button {...calm} disabled={!history.past.length} onClick={() => step(undo(history))} title="Undo (Ctrl+Z)"><Icon name="undo" />Undo</button>
        <button {...calm} disabled={!history.future.length} onClick={() => step(redo(history))} title="Redo (Ctrl+Y)"><Icon name="redo" />Redo</button>
        <i />
        <button {...calm} disabled={!canSplit(saved, chosen, player.current.position)} onClick={cut} title="Cuts the selected clip where the playhead is (S)"><Icon name="split" />Split</button>
        <button {...calm} disabled={!primary} onClick={() => add(duplicate(saved, chosen))} title="Plays the selected clip again, right after itself (Ctrl+D)"><Icon name="copy" />Duplicate</button>
        <button {...calm} disabled={!primary} onClick={() => place(player.current.position)} title="Starts the selected clip where the playhead is"><Icon name="toPlayhead" />Move to playhead</button>
        <button {...calm} disabled={!primary} onClick={erase} title="Takes the selected clip out of the song (Delete)"><Icon name="bin" />Delete</button>
        <i />
        <select aria-label="Snapping" title="What a clip jumps to while you drag it. Hold Alt to drag freely." value={snapping} onChange={e => setSnapping(e.target.value as keyof typeof SNAPS)}>
          {Object.entries(SNAPS).map(([id, text]) => <option key={id} value={id}>{text}</option>)}
        </select>
        <span className="gap" />
        <label>Track height <input type="range" min={46} max={170} value={tall} onChange={e => setTall(Number(e.target.value))} /></label>
        <label title="Or hold Ctrl and turn the mouse wheel">Zoom <input type="range" min={0} max={1} step={0.005} value={zoom} onChange={e => zoomTo(Number(e.target.value))} /></label>
      </div>
      {notice}

      <div className="lanes" ref={box} onScroll={look} role="group" aria-label="Timeline" style={{ '--head': `${HEAD}px`, '--tall': `${tall}px` }}>
        <div className="sheet" ref={sheet} style={{ width: HEAD + length * scale }} onPointerDown={e => { if (e.target === e.currentTarget) press(e) }}>
          <div className="ruler" onPointerDown={e => { e.currentTarget.setPointerCapture(e.pointerId); goTo(Math.max(0, spot(e.clientX, 0).x / scale)) }}
            onPointerMove={e => { if (e.buttons === 1) goTo(Math.max(0, spot(e.clientX, 0).x / scale)) }}>
            <i />
            <div>{drawn.lines.map(l => l.main
              ? <span key={l.at} style={{ left: l.at * scale }}><b>{barAt(l.at, tempo)}</b>{writeTime(l.at, 3)}</span>
              : <em key={l.at} style={{ left: l.at * scale }} />)}</div>
          </div>
          {lanes.map((t, i) => {
            const first = lanes[i - 1]?.group !== t.group, silent = solo.size ? !solo.has(t.id) : mute.has(t.id)
            return (
              <div className={`row${silent ? ' silent' : ''}${tall < 72 ? ' low' : ''}`} key={t.id} style={{ '--colour': colour(groups.indexOf(t.group)) }}>
                <div className={`head${t.id === at ? ' at' : ''}${first ? '' : ' more'}`} onPointerDown={() => { if (t.id !== at) setChosen(new Set()) }} onClick={() => setAt(t.id)} onFocus={() => setAt(t.id)}>
                  <span className="number">{i + 1}</span>
                  {first && engine ? <input aria-label="Instrument name" title="Type any name you like" value={t.part} maxLength={60} spellCheck={false}
                    onChange={e => onHistory(describeInstrument(history, t.group, { part: e.target.value }))}
                    onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} />
                    : <strong title={label(t)}>{first ? t.part : t.name}</strong>}
                  <span className="hear">
                    <button {...calm} className="mute" aria-pressed={mute.has(t.id)} aria-label={`Mute ${label(t)}`} title="Mute, only while you listen here" onClick={() => {
                      setMute(toggle(mute, t.id)); setNote(mute.has(t.id) ? '' : 'Mute is only for listening here. To leave a track out of the mix, remove it.') }}>M</button>
                    <button {...calm} className="solo" aria-pressed={solo.has(t.id)} aria-label={`Solo ${label(t)}`} title="Solo, only while you listen here" onClick={() => setSolo(toggle(solo, t.id))}>S</button>
                  </span>
                  {first && engine ? (
                    <select className={t.sure ? '' : 'check-this'} aria-label={`What ${t.part} is`} title="The type of instrument sets where the mix starts from" value={t.role}
                      onChange={e => {
                        onHistory(changeRole(history, t.group, e.target.value, usual))
                        if (e.target.value === 'other') e.target.closest('.head')!.querySelector('input')!.select()
                      }}>
                      {kinds.map(group => <optgroup key={group} label={group}>
                        {engine.roles.filter(r => r.group === group).map(r => <option key={r.id} value={r.id}>{r.label}</option>)}</optgroup>)}
                    </select>
                  ) : <small>{first ? (mates(t).length > 1 ? t.name : '') : `Microphone ${mates(t).indexOf(t) + 1} of ${t.part}`}</small>}
                </div>
                <div className="lane" onPointerDown={e => { if (!(e.target as HTMLElement).closest('.clip')) press(e) }}>
                  {t.pieces.map((p, n) => (
                    <button key={p.key} className="clip" aria-pressed={chosen.has(p.key)} style={{ left: p.at_s * scale, width: Math.max(4, (p.to_s - p.from_s) * scale) }}
                      aria-label={`${label(t)}, clip ${n + 1} of ${t.pieces.length}, from ${writeTime(p.at_s, 2)} to ${writeTime(endOf(p), 2)}`}
                      onPointerDown={e => grab(e, p.key, i)}
                      onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); setChosen(new Set(together(saved, p.key))); setAt(t.id) } }}>
                      <b style={{ left: HEAD }}>{recordings.get(p.path)!.name}</b><i data-edge="start" /><i data-edge="end" />
                    </button>
                  ))}
                  <Wave pieces={t.pieces} recordings={recordings} scale={scale} left={view.left} width={view.width} high={tall - 5} />
                </div>
              </div>
            )
          })}
          <div className="grid" aria-hidden="true">{drawn.lines.map(l => <i key={l.at} className={l.main ? 'main' : ''} style={{ left: l.at * scale }} />)}</div>
          {area && <div className="area" style={{ left: HEAD + Math.min(area.x, area.toX), top: RULER + Math.min(area.y, area.toY), width: Math.abs(area.toX - area.x), height: Math.abs(area.toY - area.y) }} />}
          <div className="playhead" />
        </div>
      </div>

      <section className="inspector" aria-label="Selected">
        {primary ? <div>
          <strong>{recordings.get(primary.path)!.name}</strong>
          <TimeBox label="Starts at" value={primary.at_s} onSet={place} />
          <TimeBox label="Plays from" value={primary.from_s} onSet={to => pull('start', to - primary.from_s)} />
          <TimeBox label="to" value={primary.to_s} onSet={to => pull('end', to - primary.to_s)} />
        </div> : <div><p className="quiet">Drag a clip to where it plays, or onto another track. Drag its ends to trim it. Click one to split it, repeat it or type its exact time.</p></div>}
        {track ? <div>
          <strong>{label(track)}</strong>
          {engine && <>
            <label>Recorded as <select value={track.mic} onChange={e => onHistory(setMic(history, track.id, e.target.value as Mic))}>
              {engine.mics.map(mic => <option key={mic} value={mic}>{MIC[mic] ?? mic}</option>)}</select></label>
            <label>Belongs to <select value="" onChange={e => commit(belong(saved, track.id, e.target.value === 'alone' ? null : e.target.value))}>
              <option value="">{mates(track).length > 1 ? track.part : 'its own instrument'}</option>
              {mates(track).length > 1 && <option value="alone">an instrument of its own</option>}
              {homes(saved, track.id).map(t => <option key={t.group} value={t.group}>{t.part}</option>)}</select></label>
            <label className="check" title="The mix is built around instruments in front, such as the lead singer">
              <input type="checkbox" checked={track.focus} onChange={e => onHistory(describeInstrument(history, track.group, { focus: e.target.checked }))} /> Put in front</label>
          </>}
          <button onClick={() => drop(track.id)} title="Leaves this recording out of the song. The file stays on your computer.">Remove track</button>
          <span className="quiet">{recordings.get(track.own)?.about}</span>
        </div> : <div><p className="quiet">Click a track to change how it was recorded, or to remove it.</p></div>}
      </section>

      <footer className="transport">
        <button {...calm} aria-label="Back to the start" title="Back to the start (Home)" onClick={() => goTo(0)}><Icon name="start" /></button>
        <button {...calm} className="play" aria-label={playing ? 'Pause' : 'Play'} title="Space bar" onClick={() => void play()}><Icon name={playing ? 'pause' : 'play'} /></button>
        <output className="clock" ref={clock} aria-label="Playhead" />
        <button {...calm} className="metronome" aria-label="Metronome" aria-pressed={clicking} onClick={metronome}
          title="Clicks on every beat while you listen here. Never in your mix. (C)"><Icon name="metronome" /><span>Metronome</span></button>
        <label>Tempo <input type="number" min={30} max={300} step={0.01} value={bpm} title="For the ruler, snapping and the metronome. Your recordings are never stretched."
          onChange={e => { setBpm(e.target.value); const to = Number(e.target.value); if (to >= 30 && to <= 300) setTempo({ ...tempo, bpm: to }) }}
          onBlur={() => setBpm(String(tempo.bpm))} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} /></label>
        <select aria-label="Time signature" value={`${tempo.beats}/${tempo.note}`}
          onChange={e => { const [beats, count] = e.target.value.split('/').map(Number); setTempo({ ...tempo, beats, note: count }) }}>
          {SIGNATURES.map(s => <option key={s}>{s}</option>)}</select>
        <p role="status">{note}</p>
        <label>Volume <input type="range" min={0} max={1} step={0.01} value={volume} onChange={e => { setVolume(Number(e.target.value)); player.current.setVolume(Number(e.target.value) ** 2) }} /></label>
      </footer>
    </div>
  )
}
