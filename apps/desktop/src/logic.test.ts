import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { resolveMedia, serveMedia } from '../electron/media'
import { findRecordings } from '../electron/recordings'
import { newFolder, RecentProjects, safeName } from '../electron/projects'
import { groupGain, matchedLevel, mediaUrl, sourcesFor } from './listening'
import {
  addTo, allAtStart, begun, belong, changeRole, describeInstrument, homes, mistakeIn, record, redo, toParts, undo, unused, waiting, without, withNew, type Track,
} from './song'
import type { SuggestedPart, Suggestion, Version } from './types'
import { decode, parseWav } from './wav'

function wav(bits: number, code: number, samples: number[], extra = 0): ArrayBuffer {
  const size = bits / 8, data = samples.length * size
  const view = new DataView(new ArrayBuffer(44 + (extra ? 8 + extra : 0) + data))
  const text = (at: number, s: string) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)))
  text(0, 'RIFF'); text(8, 'WAVEfmt '); view.setUint32(16, 16, true)
  view.setUint16(20, code, true); view.setUint16(22, 2, true); view.setUint32(24, 48000, true); view.setUint16(34, bits, true)
  let at = 36
  if (extra) { text(at, 'LIST'); view.setUint32(at + 4, extra, true); at += 8 + extra }
  text(at, 'data'); view.setUint32(at + 4, data, true); at += 8
  for (const s of samples) {
    if (code === 3) view.setFloat32(at, s, true)
    else if (bits === 16) view.setInt16(at, s * 0x8000, true)
    else if (bits === 32) view.setInt32(at, s * 0x80000000, true)
    else { const v = s * 0x800000; view.setUint16(at, v & 0xffff, true); view.setInt8(at + 2, v >> 16) }
    at += size
  }
  return view.buffer
}

describe('reading WAV files', () => {
  it.each([[16, 1], [24, 1], [32, 1], [32, 3]])('decodes %i-bit format %i exactly', (bits, code) => {
    const bytes = wav(bits, code, [0.5, -0.5, -1, 0.25, 0, -0.125])
    const format = parseWav(bytes)!
    expect(format).toMatchObject({ sampleRate: 48000, channels: 2, frames: 3 })
    const [left, right] = decode(bytes.slice(format.dataStart), format)
    expect([...left]).toEqual([0.5, -1, 0])
    expect([...right]).toEqual([-0.5, 0.25, -0.125])
  })
  it('finds audio after other chunks, and says when it needs more bytes', () => {
    const bytes = wav(16, 1, [0.5, 0.5], 100)
    expect(parseWav(bytes)!.dataStart).toBe(152)
    expect(parseWav(bytes.slice(0, 60))).toBeNull()
  })
  it('refuses other files', () => expect(() => parseWav(new ArrayBuffer(100))).toThrow('not a WAV'))
})

const version = {
  number: 2, tracks: [{ name: 'Sax close', part: 'Sax', file: 'Processed tracks/01 Sax #1.wav', listen: 'Originals/a.wav', offset_s: 1, original_gain_db: -3 }],
  returns: ['Effect returns/Reverb.wav'],
  levels: { master: { lufs: -16, peak_db: -1 }, mix: { lufs: -24, peak_db: -6 }, originals: { lufs: -24, peak_db: -4 } },
} as unknown as Version

describe('listening', () => {
  it('points at the right files', () => {
    expect(sourcesFor('k', version, 'mix').map(s => s.url)).toEqual(
      ['media://project/k/v002/Processed%20tracks/01%20Sax%20%231.wav', 'media://project/k/v002/Effect%20returns/Reverb.wav'])
    expect(sourcesFor('k', version, 'originals')[0]).toMatchObject({ offsetS: 1, gainDb: -3, group: 'Sax' })
  })
  it('matches loudness without clipping anything', () => {
    const results = (['master', 'mix', 'originals'] as const).map(l => version.levels[l].lufs! + matchedLevel(version, l))
    expect(new Set(results)).toEqual(new Set([-21]))
    for (const l of ['master', 'mix', 'originals'] as const) expect(version.levels[l].peak_db + matchedLevel(version, l)).toBeLessThanOrEqual(-1)
  })
  it('solos, mutes and keeps the shared reverb out of both', () => {
    const on = { solo: false, mute: false, volume: 1 }
    expect(groupGain({ A: on, B: on }, null)).toBe(1)
    const soloed = { A: { ...on, solo: true, volume: 0.5 }, B: on }
    expect([groupGain(soloed, 'A'), groupGain(soloed, 'B'), groupGain(soloed, null)]).toEqual([0.5, 0, 0])
    expect(groupGain({ A: { ...on, mute: true }, B: on }, null)).toBe(0)
  })
})

describe('putting a song together', () => {
  const part = (name: string, role: string, paths: string[], offset = 0): SuggestedPart =>
    ({ name, role, focus: false, why: '', sure: true, files: paths.map(path => ({ path, name: path, mic: 'close', offset_s: offset })) })
  const read = (...parts: SuggestedPart[]): Suggestion => ({ warnings: [], parts,
    files: parts.flatMap(p => p.files.map(f => ({ path: f.path, duration_s: f.path.startsWith('short') ? 2 : 100 }) as Suggestion['files'][number])) })
  const song = (...parts: SuggestedPart[]) => begun(read(...parts)).history
  const names = (tracks: Track[]) => toParts(tracks).map(p => [p.name, ...p.files.map(f => f.path)])

  it('starts with a track for every recording, where the DAW had it', () => {
    const draft = begun(read(part('Bass', 'bass', ['C:/My_song/di.wav', 'C:/My_song/amp.wav']), part('Banjo', 'banjo', ['short.wav'], 12.5)))
    expect([draft.name, draft.placed, draft.history.tracks.length]).toEqual(['My song', 1, 3])
    const [bass, banjo] = toParts(draft.history.tracks)
    expect(bass.files.map(f => f.clips)).toEqual([null, null])
    expect(banjo.files[0].clips).toEqual([{ at_s: 12.5, from_s: 0, to_s: 2 }])
    expect(toParts(allAtStart(draft.history.tracks))[1].files[0].clips).toBeNull()
  })
  it('keeps every choice already made when recordings are added', () => {
    const before = describeInstrument(song(part('Guitar', 'rhythm_guitar', ['a.wav'])), 't0', {})
    const mine = describeInstrument(before, before.tracks[0].group, { part: 'Grandad’s box', role: 'accordion', focus: true })
    const after = addTo(mine.tracks, read(part('Guitar', 'rhythm_guitar', ['a.wav', 'b.wav']), part('Grandad’s box', 'other', ['c.wav'])), ['b.wav', 'c.wav'])
    expect(names(after)).toEqual([['Grandad’s box', 'a.wav', 'b.wav'], ['Grandad’s box 2', 'c.wav']])
    expect(after[1]).toMatchObject({ role: 'accordion', focus: true })
  })
  it('never adds the same recording twice', () => expect(withNew(['C:/a.wav'], ['c:/A.WAV', 'C:/b.wav', 'C:/b.wav'])).toEqual(['C:/a.wav', 'C:/b.wav']))
  it('finds a free name', () => expect(unused('Bass', ['bass', 'Bass 2 '])).toBe('Bass 3'))

  it('groups microphones and sets them apart', () => {
    const { tracks } = song(part('Sax', 'saxophone', ['close.wav', 'far.wav']), part('Bass', 'bass', ['bass.wav']), part('Room', 'room', ['room.wav']))
    const joined = belong(tracks, tracks[3].id, tracks[0].group)
    expect(names(joined)).toEqual([['Sax', 'close.wav', 'far.wav', 'room.wav'], ['Bass', 'bass.wav']])
    expect(homes(joined, joined[2].id).map(t => t.part)).toEqual(['Bass'])
    expect(names(belong(joined, joined[0].id, null))).toEqual([['Sax', 'far.wav', 'room.wav'], ['close.wav', 'close.wav'], ['Bass', 'bass.wav']])
  })
  it('steps back and forth, but never takes back a name', () => {
    const start = song(part('Sax', 'saxophone', ['a.wav']), part('Bass', 'bass', ['b.wav']))
    const fewer = record(start, without(start.tracks, start.tracks[0].id))
    const named = describeInstrument(fewer, fewer.tracks[0].group, { part: 'Upright' })
    expect(names(undo(named).tracks)).toEqual([['Sax', 'a.wav'], ['Upright', 'b.wav']])
    expect(names(redo(undo(named)).tracks)).toEqual([['Upright', 'b.wav']])
    expect(record(start, [...start.tracks])).toBe(start) // nothing happened, so there is no step
    expect(undo(start)).toBe(start)
  })
  it('lets a name follow the instrument until the user types one', () => {
    const usual = (role: string) => ({ bass: 'Bass', ukulele: 'Ukulele' })[role], start = song(part('Bass', 'bass', ['a.wav']), part('Ukulele', 'ukulele', ['b.wav']))
    const { group } = start.tracks[0]
    expect(changeRole(start, group, 'ukulele', usual).tracks[0]).toMatchObject({ part: 'Ukulele 2', role: 'ukulele' })
    expect(changeRole(describeInstrument(start, group, { part: 'Thump' }), group, 'ukulele', usual).tracks[0].part).toBe('Thump')
    expect(changeRole(start, group, 'other', usual).tracks[0].part).toBe('Bass')
  })
  it('sends a track whose recording was dragged away under the one it holds', () => {
    const [a, b] = song(part('A', 'bass', ['a.wav']), part('B', 'banjo', ['short.wav'])).tracks
    const shared = [{ ...a, pieces: [] }, { ...b, pieces: [{ ...b.pieces[0], path: 'a.wav', at_s: 3 }] }]
    expect(toParts(shared)).toMatchObject([{ name: 'B', files: [{ path: 'a.wav', clips: [{ at_s: 3, from_s: 0, to_s: 2 }] }] }])
  })
  it('says what is missing, and what still waits for its place', () => {
    const { tracks } = song(part('A', 'bass', ['a.wav']), part('a ', 'banjo', ['short.wav']))
    expect(mistakeIn('Song', tracks)).toContain('Two instruments')
    expect(mistakeIn(' ', tracks)).toContain('song a name')
    expect(mistakeIn('Song', tracks.map(t => ({ ...t, pieces: [] })))).toContain('nothing on the timeline')
    expect(waiting(tracks)).toEqual([tracks[1].part])
    expect(waiting([tracks[0], { ...tracks[1], pieces: [{ ...tracks[1].pieces[0], at_s: 1 }] }])).toEqual([])
  })
})

describe('finding recordings in a folder', () => {
  const song = join(mkdtempSync(join(tmpdir(), 'aimix-')), 'song')
  const put = (...path: string[]) => { mkdirSync(join(song, ...path.slice(0, -1)), { recursive: true }); writeFileSync(join(song, ...path), 'x') }
  put('Song', 'Track 10.wav'); put('Song', 'Track 2.WAV'); put('Song', 'Drums', 'Kick.aif'); put('Song', 'notes.txt'); put('Song', '._Track 2.wav')
  put('__MACOSX', 'Song', '._Track 2.wav'); put('__MACOSX', 'Song', 'Track 3.wav'); put('v001', 'Master.wav'); put('empty', 'readme.txt')
  const names = async (...paths: string[]) => { const r = await findRecordings(paths); return r.ok ? r.value.map(p => p.slice(song.length + 1).replaceAll('\\', '/')) : r.message }
  it('looks inside, in a sensible order, and skips what is not a recording', async () => {
    expect(await names(song)).toEqual(['Song/Track 2.WAV', 'Song/Track 10.wav', 'Song/Drums/Kick.aif'])
    expect(await names(join(song, 'Song', 'Track 2.WAV'), join(song, 'Song', 'Drums'))).toEqual(['Song/Track 2.WAV', 'Song/Drums/Kick.aif'])
  })
  it('says what is wrong', async () => {
    expect(await names(join(song, 'empty'))).toContain('no WAV')
    expect(await names(join(song, 'Song', 'notes.txt'))).toContain('not recordings')
    expect(await names()).toEqual([])
    for (let i = 0; i < 70; i++) put('many', `${i}.wav`)
    expect(await names(join(song, 'many'))).toContain('more than 64')
  })
})

describe('files', () => {
  const root = mkdtempSync(join(tmpdir(), 'aimix-'))
  const project = join(root, 'song')
  mkdirSync(join(project, 'Originals'), { recursive: true })
  writeFileSync(join(project, 'Originals', 'a b.wav'), 'abcdefghij')
  writeFileSync(join(project, 'notes.txt'), 'no')
  writeFileSync(join(root, 'secret.wav'), 'no')
  const open = new Map([['k', project]])

  it('serves pieces of audio inside an open project', async () => {
    const response = await serveMedia(new Request(mediaUrl('k', 'Originals/a b.wav'), { headers: { range: 'bytes=2-4' } }), open)
    expect([response.status, await response.text()]).toEqual([206, 'cde'])
  })
  it.each(['media://project/k/..%2Fsecret.wav', 'media://project/k/Originals/..%5C..%5Csecret.wav', 'media://project/k/notes.txt',
    'media://project/other/Originals/a%20b.wav', 'media://elsewhere/k/Originals/a%20b.wav', 'media://project/k/gone.wav'])(
    'refuses %s', async url => expect(await resolveMedia(url, open)).toBeNull())
  it('serves a recording being set up only by its key', async () => {
    const recordings = new Map([['r1', join(root, 'secret.wav')]])
    expect(await resolveMedia('media://recording/r1/Any%20name.wav', open, recordings)).toBe(join(root, 'secret.wav'))
    expect(await resolveMedia('media://recording/r2/secret.wav', open, recordings)).toBeNull()
    expect(await resolveMedia('media://recording/r1/secret.wav', open)).toBeNull()
  })
  it('makes safe, new folder names', () => {
    expect([safeName('a/b: "c"?'), safeName('CON'), safeName(' .. '), safeName('Été 1.')]).toEqual(['a b c', 'Song CON', 'Song', 'Été 1'])
    expect([newFolder(root, 'x'), newFolder(root, 'x')]).toEqual([join(root, 'x'), join(root, 'x 2')])
  })
  it('remembers projects, newest first, and survives a damaged list', () => {
    const file = join(root, 'data', 'projects.json')
    const recent = new RecentProjects(file)
    recent.remember(project); recent.remember(root); recent.remember(project)
    expect(recent.list().map(p => [p.name, p.missing])).toEqual([['song', true], [root.split(/[\\/]/).at(-1), true]])
    writeFileSync(file, '{broken')
    expect(recent.list()).toEqual([])
  })
})
