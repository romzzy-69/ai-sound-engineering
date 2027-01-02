// Cutting and placing recordings. Only numbers change here: which stretch of a recording plays, and when.
import type { Source } from './player'
import type { Clip } from './types'

/** A clip while it is being edited. The key stays the same however it is moved or trimmed. `long` is the whole recording's length. */
export interface Piece extends Clip { key: number; path: string; long: number }
/** One track. `own` is the recording it was made for, and `group` is the instrument, so that its microphones can be edited as one. */
export interface Lane { id: string; group: string; own: string; pieces: Piece[] }
export type Edge = 'start' | 'end'

export const SHORTEST = 0.05
const SAME = 1e-4
let lastKey = 0
const tidy = (s: number) => Math.round(s * 1e5) / 1e5
export const endOf = (c: Clip) => c.at_s + c.to_s - c.from_s
const inOrder = (pieces: Piece[]) => [...pieces].sort((a, b) => a.at_s - b.at_s)

/** A recording nobody has touched is one clip, from the start of the song or from where the user's DAW had it. */
export const begin = (path: string, long: number, offset = 0): Piece[] => [{ key: ++lastKey, path, long, at_s: offset, from_s: 0, to_s: long }]
/** Clips that were saved earlier. A clip without a path plays the track's own recording. */
export const resume = (own: string, clips: Clip[], long: (path: string) => number): Piece[] =>
  clips.map(c => ({ ...c, key: ++lastKey, path: c.path ?? own, long: long(c.path ?? own) }))

/** What the engine needs to know. Null means the track's own recording, whole and from the start, as if it was never edited. */
export function finish({ own, pieces }: Pick<Lane, 'own' | 'pieces'>): Clip[] | null {
  const [only] = pieces
  if (pieces.length === 1 && only.path === own && only.at_s < SAME && only.from_s < SAME && only.to_s > only.long - SAME) return null
  return pieces.map(({ at_s, from_s, to_s, path }) => ({ at_s, from_s, to_s, ...path !== own && { path } }))
}

/** This clip, and the same clip on the instrument's other microphones, which must stay in time with it. */
export function together(lanes: Lane[], key: number): number[] {
  const home = lanes.find(l => l.pieces.some(p => p.key === key))
  const mine = home?.pieces.find(p => p.key === key)
  if (!home || !mine) return []
  const near = (a: number, b: number) => Math.abs(a - b) < 0.05
  return lanes.filter(l => l.group === home.group).flatMap(l => l.pieces.filter(p =>
    p === mine || (l !== home && near(p.at_s, mine.at_s) && near(p.from_s, mine.from_s) && near(p.to_s, mine.to_s))).map(p => p.key))
}

interface Span { lane: string; start: number; stop: number }
const spans = (lanes: Lane[], wanted: (p: Piece) => boolean): Span[] =>
  lanes.flatMap(l => l.pieces.filter(wanted).map(p => ({ lane: l.id, start: p.at_s, stop: endOf(p) })))

/** The move closest to the one asked for that puts nothing on top of anything else, or before the song. */
function freeMove(moving: Span[], others: Span[], wanted: number, least = -Infinity): number {
  const lowest = Math.max(least, -Math.min(...moving.map(m => m.start)))
  const taken = moving.flatMap(m => others.filter(o => o.lane === m.lane).map(o => [o.start - m.stop, o.stop - m.start]))
  return [wanted, lowest, ...taken.flat()].map(d => Math.max(d, lowest))
    .filter(d => !taken.some(([from, to]) => d > from + 1e-6 && d < to - 1e-6))
    .reduce((best, d) => Math.abs(d - wanted) < Math.abs(best - wanted) ? d : best, Infinity)
}

/** Moves clips in time, and `rows` tracks down. They go to another track only where there is room for them. */
export function move(lanes: Lane[], keys: Set<number>, wanted: number, rows = 0): Lane[] {
  const holds = lanes.flatMap((l, i) => l.pieces.some(p => keys.has(p.key)) ? [i] : [])
  if (!holds.length) return lanes
  const down = Math.min(Math.max(rows, -holds[0]), lanes.length - 1 - holds.at(-1)!)
  const moving = holds.flatMap(i => lanes[i].pieces.filter(p => keys.has(p.key)).map(p => ({ lane: lanes[i + down].id, start: p.at_s, stop: endOf(p) })))
  const by = freeMove(moving, spans(lanes, p => !keys.has(p.key)), wanted)
  if (down && Math.abs(by - Math.max(wanted, -Math.min(...moving.map(m => m.start)))) > Math.min(...moving.map(m => m.stop - m.start)) / 2) return move(lanes, keys, wanted)
  return lanes.map((l, i) => {
    const coming = (lanes[i - down]?.pieces ?? []).filter(p => keys.has(p.key)).map(p => ({ ...p, at_s: tidy(p.at_s + by) }))
    const staying = l.pieces.filter(p => !keys.has(p.key))
    return coming.length || staying.length < l.pieces.length ? { ...l, pieces: inOrder([...staying, ...coming]) } : l
  })
}

/** Moves one end of a clip. What is left keeps its place in the song, and a trimmed end can always be pulled out again. */
export function trim(lanes: Lane[], keys: Set<number>, edge: Edge, wanted: number): Lane[] {
  let least = -Infinity, most = Infinity
  for (const { pieces } of lanes) pieces.forEach((p, i) => {
    if (!keys.has(p.key)) return
    const long = p.to_s - p.from_s
    if (edge === 'start') {
      least = Math.max(least, -p.from_s, (i ? endOf(pieces[i - 1]) : 0) - p.at_s)
      most = Math.min(most, long - SHORTEST)
    } else {
      least = Math.max(least, SHORTEST - long)
      most = Math.min(most, p.long - p.to_s, (pieces[i + 1]?.at_s ?? Infinity) - endOf(p))
    }
  })
  const by = Math.min(Math.max(wanted, least), most)
  return lanes.map(l => l.pieces.some(p => keys.has(p.key)) ? { ...l, pieces: l.pieces.map(p => !keys.has(p.key) ? p : edge === 'start'
    ? { ...p, at_s: tidy(p.at_s + by), from_s: tidy(p.from_s + by) } : { ...p, to_s: tidy(p.to_s + by) }) } : l)
}

const crosses = (p: Piece, at: number) => at > p.at_s + SHORTEST && at < endOf(p) - SHORTEST
export const canSplit = (lanes: Lane[], keys: Set<number>, at: number) => lanes.some(l => l.pieces.some(p => keys.has(p.key) && crosses(p, at)))

export function split(lanes: Lane[], keys: Set<number>, at: number): Lane[] {
  return lanes.map(l => ({ ...l, pieces: l.pieces.flatMap(p => {
    if (!keys.has(p.key) || !crosses(p, at)) return [p]
    const cut = tidy(p.from_s + at - p.at_s)
    return [{ ...p, to_s: cut }, { ...p, key: ++lastKey, at_s: tidy(p.at_s + cut - p.from_s), from_s: cut }]
  }) }))
}

export const remove = (lanes: Lane[], keys: Set<number>): Lane[] =>
  lanes.map(l => l.pieces.some(p => keys.has(p.key)) ? { ...l, pieces: l.pieces.filter(p => !keys.has(p.key)) } : l)

export interface Held { lane: string; piece: Piece }
export const hold = (lanes: Lane[], keys: Set<number>): Held[] =>
  lanes.flatMap(l => l.pieces.filter(p => keys.has(p.key)).map(piece => ({ lane: l.id, piece })))

/** Puts copies on the tracks they came from, moved by `wanted` seconds or to the nearest free place. */
function copies(lanes: Lane[], held: Held[], wanted: number, least?: number): { lanes: Lane[]; made: number[] } {
  const here = held.filter(h => lanes.some(l => l.id === h.lane)), made: number[] = []
  if (!here.length) return { lanes, made }
  const by = freeMove(here.map(h => ({ lane: h.lane, start: h.piece.at_s, stop: endOf(h.piece) })), spans(lanes, () => true), wanted, least)
  return { made, lanes: lanes.map(l => {
    const mine = here.filter(h => h.lane === l.id).map(({ piece }) => {
      made.push(++lastKey)
      return { ...piece, key: lastKey, at_s: tidy(piece.at_s + by) }
    })
    return mine.length ? { ...l, pieces: inOrder([...l.pieces, ...mine]) } : l
  }) }
}
/** Repeats the chosen clips right after themselves. */
export function duplicate(lanes: Lane[], keys: Set<number>) {
  const held = hold(lanes, keys)
  const long = Math.max(...held.map(h => endOf(h.piece))) - Math.min(...held.map(h => h.piece.at_s))
  return copies(lanes, held, long, long)
}
export const paste = (lanes: Lane[], held: Held[], at: number) => copies(lanes, held, at - Math.min(...held.map(h => h.piece.at_s)))

/** Nudges a move so that an edge lands exactly on a nearby one: another clip, the playhead, the start of the song, or a grid line. */
export function snap(edges: number[], points: number[], by: number, reach: number, grid = 0): number {
  let best = by, nearest = reach
  for (const edge of edges) for (const point of grid ? [...points, Math.round((edge + by) / grid) * grid] : points) {
    const away = Math.abs(point - edge - by)
    if (away < nearest) { nearest = away; best = point - edge }
  }
  return best
}

/** "1:02.5", "62.5" or "0:07,25" in seconds. Null when it is not a time. */
export function readTime(text: string): number | null {
  const found = /^(?:(\d{1,3}):)?(\d{1,5}(?:[.,]\d+)?)$/.exec(text.trim())
  if (!found) return null
  const seconds = Number(found[2].replace(',', '.'))
  return found[1] !== undefined && seconds >= 60 ? null : Number(found[1] ?? 0) * 60 + seconds
}
export function writeTime(s: number, digits = 3): string {
  const whole = Number(s.toFixed(digits)), minutes = Math.floor(whole / 60)
  return `${minutes}:${(whole - minutes * 60).toFixed(digits).padStart(digits ? 3 + digits : 2, '0')}`
}

/** What the player needs to play one track as arranged. Clips that still join up play on without a seam. */
export function heard(lane: Lane, url: (path: string) => string | undefined, gainDb: number): Source[] {
  const joined: Piece[] = []
  for (const piece of lane.pieces) {
    const last = joined.at(-1)
    if (last && last.path === piece.path && Math.abs(last.to_s - piece.from_s) < SAME && Math.abs(endOf(last) - piece.at_s) < SAME) last.to_s = piece.to_s
    else joined.push({ ...piece })
  }
  return joined.flatMap(c => {
    const from = url(c.path)
    return from ? [{ url: from, group: lane.id, offsetS: c.at_s, gainDb, fromS: c.from_s, toS: c.to_s > c.long - SAME ? undefined : c.to_s }] : []
  })
}

/** The outline the engine sends with each recording: a hundred peaks a second. */
export const readShape = (text: string): Uint8Array => Uint8Array.from(atob(text), c => c.charCodeAt(0))
export const SHAPE_PER_S = 100

// --- bars and beats

/** Quarter notes a minute, and the time signature. Only for drawing, snapping and the metronome: the recordings are never stretched to fit. */
export interface Tempo { bpm: number; beats: number; note: number }
/** Seconds from one beat to the next. */
export const beatOf = (t: Tempo) => 60 / t.bpm * 4 / t.note

/** "3.2" is the second beat of the third bar. */
export function barAt(s: number, tempo: Tempo): string {
  const beats = Math.floor(s / beatOf(tempo) + 1e-6)
  return `${Math.floor(beats / tempo.beats) + 1}.${beats % tempo.beats + 1}`
}

export interface Line { at: number; main: boolean }
/** The ruler's lines between two times: labelled ones at least `roomy` pixels apart, with finer ones in between where they fit. */
export function lines(tempo: Tempo, scale: number, from: number, to: number, roomy = 104): { step: number; lines: Line[] } {
  const beat = beatOf(tempo), steps = [beat / 4, beat, ...Array.from({ length: 12 }, (_, i) => beat * tempo.beats * 2 ** i)]
  const main = Math.max(0, steps.findIndex(s => s * scale >= roomy))
  let fine = main
  while (fine > 0 && main - fine < 2 && steps[fine - 1] * scale >= 12) fine--
  const step = steps[fine], each = Math.round(steps[main] / step), found: Line[] = []
  for (let n = Math.max(0, Math.floor(from / step)); n * step <= to; n++) found.push({ at: n * step, main: n % each === 0 })
  return { step, lines: found }
}
