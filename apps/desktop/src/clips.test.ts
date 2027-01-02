import { describe, expect, it } from 'vitest'
import {
  barAt, beatOf, begin, canSplit, duplicate, endOf, finish, heard, hold, lines, move, paste, readTime, remove, resume, snap, split, together, trim, writeTime, type Lane,
} from './clips'

const lane = (id: string, duration: number, clips: [number, number, number][] | null = null, group = id): Lane =>
  ({ id, group, own: `${id}.wav`, pieces: clips ? resume(`${id}.wav`, clips.map(([at_s, from_s, to_s]) => ({ at_s, from_s, to_s })), () => duration)
    : begin(`${id}.wav`, duration) })
const plain = (l: Lane) => l.pieces.map(p => [p.at_s, p.from_s, p.to_s])
const keys = (l: Lane, ...which: number[]) => new Set((which.length ? which : l.pieces.map((_, i) => i)).map(i => l.pieces[i].key))

describe('cutting and placing', () => {
  it('leaves an untouched recording alone', () => {
    expect(finish(lane('a', 12.345678))).toBeNull()
    expect(finish({ ...lane('a', 10), pieces: begin('a.wav', 10, 2) })).toEqual([{ at_s: 2, from_s: 0, to_s: 10 }]) // where the DAW had it
  })
  it('moves a clip, but never before the song or onto another clip', () => {
    const a = lane('a', 2)
    expect(plain(move([a], keys(a), 61.5)[0])).toEqual([[61.5, 0, 2]])
    expect(plain(move([a], keys(a), -5)[0])).toEqual([[0, 0, 2]])
    const b = lane('b', 10, [[0, 0, 2], [5, 2, 4], [8, 4, 6]])
    expect(plain(move([b], keys(b, 0), 4)[0])[0]).toEqual([3, 0, 2]) // stops at the next clip
    expect(plain(move([b], keys(b, 0), 30)[0]).at(-1)).toEqual([30, 0, 2]) // or goes past it, and the order follows
    expect(plain(move([b], keys(b, 1), 1.2)[0])[1]).toEqual([6, 2, 4])
  })
  it('trims without moving what is left, and can pull a trimmed end out again', () => {
    const a = lane('a', 10, [[4, 0, 10]])
    const cut = trim([a], keys(a), 'start', 3)
    expect(plain(cut[0])).toEqual([[7, 3, 10]])
    expect(plain(trim(cut, keys(a), 'start', -99)[0])).toEqual([[4, 0, 10]])
    expect(plain(trim(cut, keys(a), 'end', -99)[0])).toEqual([[7, 3, 3.05]])
    expect(plain(trim(cut, keys(a), 'end', 99)[0])).toEqual([[7, 3, 10]]) // there is no more recording than that
    const two = lane('b', 10, [[0, 0, 4], [4, 6, 8]])
    expect(plain(trim([two], keys(two, 0), 'end', 1)[0])[0]).toEqual([0, 0, 4]) // the next clip is in the way
  })
  it('splits, deletes and repeats', () => {
    const a = lane('a', 10), at = split([a], keys(a), 4.2)
    expect(plain(at[0])).toEqual([[0, 0, 4.2], [4.2, 4.2, 10]])
    expect([canSplit([a], keys(a), 4.2), canSplit([a], keys(a), 10), canSplit([a], new Set(), 4.2)]).toEqual([true, false, false])
    const left = remove(at, keys(at[0], 0))
    expect(plain(left[0])).toEqual([[4.2, 4.2, 10]])
    expect(remove(left, keys(left[0]))[0].pieces).toEqual([]) // an empty track stays, as in a DAW
    const b = lane('b', 2, [[1, 0, 2], [4, 0, 1]]), twice = duplicate([b], keys(b, 0))
    expect(plain(twice.lanes[0])).toEqual([[1, 0, 2], [4, 0, 1], [5, 0, 2]]) // no room right after itself
    expect(twice.made).toEqual([twice.lanes[0].pieces[2].key])
    expect(plain(b)).toEqual([[1, 0, 2], [4, 0, 1]])
  })
  it('keeps the microphones of one instrument in time', () => {
    const lanes = [lane('close', 10, null, 'Sax'), lane('far', 10.01, null, 'Sax'), lane('bass', 10)]
    const both = new Set(together(lanes, lanes[0].pieces[0].key))
    expect(both).toEqual(new Set([lanes[0].pieces[0].key, lanes[1].pieces[0].key]))
    const moved = move(split(lanes, both, 5), both, 0)
    expect(moved.map(l => l.pieces.length)).toEqual([2, 2, 1])
    expect(move(lanes, both, 3).map(l => l.pieces[0].at_s)).toEqual([3, 3, 0])
    const short = [lane('a', 2, null, 'Sax'), lane('b', 7, null, 'Sax')] // two different takes
    expect(together(short, short[0].pieces[0].key)).toHaveLength(1)
  })
  it('snaps to edges that are close', () => {
    expect(snap([2, 4], [0, 10], 5.9, 0.2)).toBe(6)
    expect(snap([2, 4], [0, 10], 5.5, 0.2)).toBe(5.5)
  })
  it('plays clips that still join up without a seam', () => {
    const a = lane('a', 10), [cut] = split([a], keys(a), 4)
    expect(heard(cut, () => 'u', -3)).toEqual([{ url: 'u', group: 'a', offsetS: 0, gainDb: -3, fromS: 0, toS: undefined }])
    const [apart] = move([cut], keys(cut, 1), 1)
    expect(heard(apart, () => 'u', 0).map(s => [s.offsetS, s.fromS, s.toS])).toEqual([[0, 0, 4], [5, 4, undefined]])
    expect(endOf(apart.pieces[1])).toBe(11)
  })
  it('drags clips onto another track, where there is room', () => {
    const lanes = [lane('a', 2), lane('b', 2), lane('c', 60)], chosen = keys(lanes[0])
    const there = move(lanes, chosen, 10, 1)
    expect(there.map(plain)).toEqual([[], [[0, 0, 2], [10, 0, 2]], [[0, 0, 60]]])
    expect(finish(there[1])).toEqual([{ at_s: 0, from_s: 0, to_s: 2 }, { at_s: 10, from_s: 0, to_s: 2, path: 'a.wav' }])
    expect(move(lanes, chosen, 10, 2).map(plain)).toEqual([[[10, 0, 2]], [[0, 0, 2]], [[0, 0, 60]]]) // the third track is full there
    expect(move(lanes, chosen, 61, 9)[2].pieces).toHaveLength(2) // never past the last track
    expect(move(lanes, chosen, -5, -3)).toEqual(lanes)
    expect(heard(there[1], path => path, 0).map(s => [s.url, s.offsetS])).toEqual([['b.wav', 0], ['a.wav', 10]])
  })
  it('copies and pastes at the playhead', () => {
    const lanes = [lane('a', 10, [[1, 0, 2], [4, 5, 6]]), lane('b', 3)], held = hold(lanes, keys(lanes[0], 1))
    const pasted = paste(remove(lanes, keys(lanes[0], 1)), held, 20)
    expect(plain(pasted.lanes[0])).toEqual([[1, 0, 2], [20, 5, 6]])
    expect(pasted.lanes[1]).toBe(lanes[1])
    expect(plain(paste(lanes, held, 2.5).lanes[0])).toEqual([[1, 0, 2], [3, 5, 6], [4, 5, 6]]) // the nearest free place
    expect(paste([lanes[1]], held, 20).made).toEqual([]) // its track is gone
  })
  it('counts bars and beats', () => {
    const common = { bpm: 120, beats: 4, note: 4 }
    expect([0, 1.9, 2, 4.5].map(s => barAt(s, common))).toEqual(['1.1', '1.4', '2.1', '3.2'])
    expect(barAt(1.5, { bpm: 120, beats: 6, note: 8 })).toBe('2.1')
    expect([beatOf(common), beatOf({ bpm: 120, beats: 6, note: 8 })]).toEqual([0.5, 0.25])
    const { step, lines: found } = lines(common, 80, 0, 4) // a bar is 160 pixels and a beat 40
    expect([step, found.filter(l => l.main).map(l => l.at), found.length]).toEqual([0.5, [0, 2, 4], 9])
    expect(lines(common, 0.5, 0, 1800).lines.length).toBeLessThan(80) // far out, only some bars are drawn
    expect(snap([1.07], [], 1, 0.1, 0.5)).toBeCloseTo(0.93)
  })
  it.each([['1:02.5', 62.5], ['62.5', 62.5], ['0:07,25', 7.25], [' 3 ', 3], ['1:75', null], ['abc', null], ['-3', null], ['', null]])(
    'reads %j as a time', (text, s) => expect(readTime(text)).toBe(s))
  it('writes times', () => expect([writeTime(62.5), writeTime(59.9996), writeTime(5, 0), writeTime(65.04, 1)]).toEqual(['1:02.500', '1:00.000', '0:05', '1:05.0']))
})
