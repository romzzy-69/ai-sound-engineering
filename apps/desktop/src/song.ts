// The song while it is being put together: its tracks, which instrument each belongs to, and every step back.
import { begin, finish, type Lane } from './clips'
import type { FileChoice, Mic, PartChoice, Role, Suggestion } from './types'
import { title } from './words'

/** One track. Tracks of the same group are microphones on one instrument, and share its name, type and place. */
export interface Track extends Lane { name: string; mic: Mic; part: string; role: Role; focus: boolean; sure: boolean }
export type About = Partial<Pick<Track, 'part' | 'role' | 'focus' | 'sure'>>

export interface History { past: Track[][]; tracks: Track[]; future: Track[][] }

export interface Draft {
  name: string; history: History; style: string; delivery: string; request: string; ai: boolean
  step: 'timeline' | 'sound'
  placed: number // how many recordings the user's DAW had already given a place
  read: string[] // notices the user has closed
}

const MICS = 16 // the engine's limit for one instrument
let last = 0
const fresh = () => `t${++last}`
const lower = (s: string) => s.trim().toLowerCase()

/** `name`, or `name 2` and so on when it is taken. */
export function unused(name: string, taken: string[]): string {
  const used = new Set(taken.map(lower))
  let candidate = name
  for (let n = 2; used.has(candidate.toLowerCase()); n++) candidate = `${name} ${n}`
  return candidate
}

/** What to read when recordings are added: everything already here, then what is new. Paths on Windows ignore case. */
export function withNew(here: string[], chosen: string[]): string[] {
  const seen = new Set(here.map(p => p.toLowerCase()))
  return [...here, ...chosen.filter(p => !seen.has(p.toLowerCase()) && seen.add(p.toLowerCase()))]
}

export const recordingsOf = (tracks: Track[]): string[] => [...new Set(tracks.flatMap(t => t.pieces.length ? t.pieces.map(p => p.path) : [t.own]))]

/**
 * Puts recordings into a song, leaving every choice the user already made alone.
 * A new recording joins the instrument it was recorded with, or becomes an instrument of its own.
 */
export function addTo(tracks: Track[], suggestion: Suggestion, added: string[]): Track[] {
  const wanted = new Set(added.map(p => p.toLowerCase())), long = new Map(suggestion.files.map(f => [f.path, f.duration_s]))
  let now = tracks
  for (const { name, role, focus, sure, files } of suggestion.parts) {
    const mate = now.find(t => files.some(f => f.path === t.own || t.pieces.some(p => p.path === f.path)))
    const about = mate ?? { group: fresh(), part: unused(name, now.map(t => t.part)), role, focus, sure }
    for (const file of files) {
      if (!wanted.has(file.path.toLowerCase())) continue
      now = among(now, { id: fresh(), group: about.group, part: about.part, role: about.role, focus: about.focus, sure: about.sure,
        own: file.path, name: unused(file.name, now.map(t => t.name)), mic: file.mic, pieces: begin(file.path, long.get(file.path) ?? 0, file.offset_s) })
    }
  }
  return now
}

/** Puts a track under the others of its instrument, or last. */
function among(tracks: Track[], track: Track): Track[] {
  const after = tracks.findLastIndex(t => t.group === track.group)
  return after < 0 ? [...tracks, track] : [...tracks.slice(0, after + 1), track, ...tracks.slice(after + 1)]
}

export function begun(suggestion: Suggestion): Draft {
  const folder = suggestion.files[0].path.split(/[\\/]/).at(-2) ?? ''
  const tracks = addTo([], suggestion, suggestion.files.map(f => f.path))
  return { name: title(folder.replace(/[_-]+/g, ' ').trim()) || 'New song', history: { past: [], tracks, future: [] }, style: 'neutral',
    delivery: 'conservative', request: '', ai: false, step: 'timeline', placed: tracks.filter(t => t.pieces[0].at_s > 0).length, read: [] }
}

/** What the engine gets. Tracks with nothing on them are left out. */
export function toParts(tracks: Track[]): PartChoice[] {
  const parts = new Map<string, PartChoice>()
  for (const track of tracks) {
    if (!track.pieces.length) continue
    const path = track.pieces.some(p => p.path === track.own) ? track.own : track.pieces[0].path
    const file: FileChoice = { path, name: track.name, mic: track.mic, offset_s: 0, clips: finish({ own: path, pieces: track.pieces }) }
    const part = parts.get(track.group)
    if (part) part.files.push(file)
    else parts.set(track.group, { name: track.part.trim(), role: track.role, focus: track.focus, files: [file] })
  }
  return [...parts.values()]
}

/** What stops this song from being mixed, in words for the user. */
export function mistakeIn(name: string, tracks: Track[]): string {
  const parts = toParts(tracks), names = parts.map(p => lower(p.name))
  const twice = names.find((n, i) => names.indexOf(n) !== i)
  return !name.trim() ? 'Give the song a name.' : !parts.length ? 'There is nothing on the timeline. Undo, or add recordings.'
    : names.includes('') ? 'Give every instrument a name.'
    : twice !== undefined ? `Two instruments are called ${parts[names.indexOf(twice)].name}. Give one of them another name.` : ''
}

// --- steps back and forth

export const record = (h: History, tracks: Track[]): History =>
  tracks === h.tracks || JSON.stringify(tracks) === JSON.stringify(h.tracks) ? h : { past: [...h.past.slice(-199), h.tracks], tracks, future: [] }
export const undo = (h: History): History =>
  h.past.length ? { past: h.past.slice(0, -1), tracks: h.past.at(-1)!, future: [h.tracks, ...h.future] } : h
export const redo = (h: History): History =>
  h.future.length ? { past: [...h.past, h.tracks], tracks: h.future[0], future: h.future.slice(1) } : h

/** Names and types are not steps of their own, so undoing a move never takes back a name typed after it. */
function everywhere(h: History, ids: Set<string>, edit: Partial<Track>): History {
  const change = (tracks: Track[]) => tracks.map(t => ids.has(t.id) ? { ...t, ...edit } : t)
  return { past: h.past.map(change), tracks: change(h.tracks), future: h.future.map(change) }
}
export const describeInstrument = (h: History, group: string, edit: About): History =>
  everywhere(h, new Set(h.tracks.filter(t => t.group === group).map(t => t.id)), edit)
export const setMic = (h: History, id: string, mic: Mic): History => everywhere(h, new Set([id]), { mic })

/** Names nobody chose, such as "Audio 3", which a better one may replace. */
const NOBODYS = /^(audio|track|rec(ording)?|untitled|take|file|guitar)?\s*\d*$/i

/** The name follows the instrument until the user types one of their own. `usual` is what the engine calls each type. */
export function changeRole(h: History, group: string, role: Role, usual: (role: Role) => string | undefined): History {
  const { part, role: before } = h.tracks.find(t => t.group === group)!
  const given = part.replace(/ \d+$/, '') === usual(before) || NOBODYS.test(part)
  const name = given && role !== 'other' ? unused(usual(role) ?? part, h.tracks.filter(t => t.group !== group).map(t => t.part)) : part
  return describeInstrument(h, group, { role, part: name, sure: true })
}

// --- tracks

export const without = (tracks: Track[], id: string): Track[] => tracks.filter(t => t.id !== id)

/** Instruments this track could become another microphone of. */
export const homes = (tracks: Track[], id: string): Track[] => tracks.filter((t, i) =>
  t.group !== tracks.find(x => x.id === id)?.group && tracks.findIndex(x => x.group === t.group) === i && tracks.filter(x => x.group === t.group).length < MICS)

/** Makes a track another microphone of an instrument, or with null an instrument of its own. */
export function belong(tracks: Track[], id: string, group: string | null): Track[] {
  const track = tracks.find(t => t.id === id)!, others = without(tracks, id), home = others.find(t => t.group === group)
  if (home) return among(others, { ...track, group: home.group, part: home.part, role: home.role, focus: home.focus, sure: home.sure })
  const alone = { ...track, group: fresh(), part: unused(track.name, others.map(t => t.part)) }
  const after = others.findLastIndex(t => t.group === track.group)
  return [...others.slice(0, after + 1), alone, ...others.slice(after + 1)]
}

/** Every recording back to one whole clip at the start of the song. */
export const allAtStart = (tracks: Track[]): Track[] => tracks.map(t =>
  t.pieces.length === 1 && t.pieces[0].at_s > 0 ? { ...t, pieces: [{ ...t.pieces[0], at_s: 0 }] } : t)

/** Instruments much shorter than the song that nobody has put anywhere yet. */
export function waiting(tracks: Track[]): string[] {
  const longest = Math.max(0, ...tracks.flatMap(t => t.pieces.map(p => p.long)))
  return [...new Set(tracks.filter(t => t.pieces.length === 1 && t.pieces[0].at_s === 0 && t.pieces[0].long < longest * 0.8).map(t => t.part))]
}
