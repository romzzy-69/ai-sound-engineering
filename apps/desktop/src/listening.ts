// What the player plays for each choice, and how loud, for one version of a song.
import type { Program, Source } from './player'
import type { ListenTo, Version } from './types'

export interface PartState { solo: boolean; mute: boolean; volume: number }
export type PartStates = Record<string, PartState>

export const mediaUrl = (key: string, path: string) => `media://project/${key}/${path.split('/').map(encodeURIComponent).join('/')}`
export const versionFolder = (n: number) => `v${String(n).padStart(3, '0')}`

export function sourcesFor(key: string, version: Version, listen: ListenTo): Source[] {
  const file = (path: string) => mediaUrl(key, `${versionFolder(version.number)}/${path}`)
  if (listen === 'master') return [{ url: file('Master.wav'), group: null, offsetS: 0, gainDb: 0 }]
  if (listen === 'originals') {
    return version.tracks.map(t => ({ url: mediaUrl(key, t.listen), group: t.part, offsetS: t.offset_s, gainDb: t.original_gain_db }))
  }
  return [...version.tracks.map(t => ({ url: file(t.file), group: t.part, offsetS: 0, gainDb: 0 })),
          ...version.returns.map(path => ({ url: file(path), group: null, offsetS: 0, gainDb: 0 }))]
}

/**
 * Gain for fair comparison. Louder nearly always sounds better, so each choice is brought to the same
 * loudness: the loudest one that all of them can reach without clipping.
 */
export function matchedLevel(version: Version, listen: ListenTo): number {
  const loudness = Object.values(version.levels).filter(l => l.lufs !== null)
  const own = version.levels[listen].lufs
  if (own === null || !loudness.length) return 0
  const reachable = Math.min(...loudness.map(l => l.lufs! + Math.max(0, -1 - l.peak_db)))
  return reachable - own
}

/** Solo wins over mute. The reverb is shared by every part, so it only plays when all of them do. */
export function groupGain(states: PartStates, group: string | null): number {
  const all = Object.values(states)
  const soloed = all.some(s => s.solo)
  if (group === null) return soloed || all.some(s => s.mute) ? 0 : 1
  const state = states[group]
  if (!state) return 1
  return (soloed ? state.solo : !state.mute) ? state.volume : 0
}

export const programFor = (key: string, version: Version, listen: ListenTo, match: boolean): Program =>
  ({ sources: sourcesFor(key, version, listen), levelDb: match ? matchedLevel(version, listen) : 0, durationS: version.duration_s })
