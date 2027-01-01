import type { Mic } from './types'

export const MIC: Record<Mic, string> = { close: 'Close mic', far: 'Room mic', di: 'Plugged in (DI)' }
export const DELIVERY: Record<string, [string, string]> = {
  conservative: ['Natural', 'Keeps the performance’s own highs and lows. About as loud as streaming services play music.'],
  loud: ['Loud', 'Closer to commercial loudness, with less contrast between quiet and loud.'],
}
export const COLOURS = ['#c43d2c', '#2a62b8', '#b27a00', '#2c8658', '#8a4a9e', '#1d8397', '#a8486b', '#5d7326']
export const colour = (i: number) => COLOURS[i % COLOURS.length]

export const title = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).replace(/_/g, ' ')
export const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`
/** Time left, such as "42 s" or "2:05". */
export const countdown = (ms: number) => { const s = Math.ceil(ms / 1000); return s < 100 ? `${s} s` : clock(s) }
export const when = (iso: string) => iso ? new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : ''
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`
