// Plays many files in exact sync, streaming them from disk in short pieces.
// Every piece is scheduled on the sound card's own clock, so tracks cannot drift apart.
import { decode, parseWav, type WavFormat } from './wav'

/** offsetS is where it starts in the song. fromS and toS play only that stretch of the file. */
export interface Source { url: string; group: string | null; offsetS: number; gainDb: number; fromS?: number; toS?: number }
export type GroupGain = (group: string | null) => number
/** A metronome: seconds between clicks, and how many of them make a bar. Only for listening. */
export interface Click { every: number; bar: number }

const PIECE_S = 1
const AHEAD_S = 4
const FADE_S = 0.005 // at a cut, so it cannot click. The engine does the same.
const CLICK_S = 0.05
const CLICK_PEAK = 0.5 // of full scale, whatever the level of the tracks
export const dbGain = (db: number) => 10 ** (db / 20)

const headers = new Map<string, Promise<WavFormat>>()

async function fetchRange(url: string, start: number, end: number): Promise<ArrayBuffer> {
  const response = await fetch(url, { headers: { range: `bytes=${start}-${end}` } }).catch(() => null)
  if (!response?.ok) throw new Error(`Could not read ${decodeURIComponent(url.split('/').at(-1) ?? '')}. Was it moved or deleted?`)
  return response.arrayBuffer()
}

function openWav(url: string): Promise<WavFormat> {
  let header = headers.get(url)
  if (!header) {
    header = (async () => {
      for (const size of [4096, 1 << 20, 1 << 24]) { // cover art and notes can sit before the audio
        const format = parseWav(await fetchRange(url, 0, size - 1))
        if (format) return format
      }
      throw new Error('This WAV file is damaged.')
    })()
    headers.set(url, header)
    header.catch(() => headers.delete(url))
  }
  return header
}

/** Fades a cut in or out. The real start and end of a recording are left as they are. */
function soften(channels: Float32Array[], first: number, began: number, end: number, format: WavFormat): void {
  const fade = Math.min(Math.floor(FADE_S * format.sampleRate), Math.floor((end - began) / 2))
  const last = first + channels[0].length
  for (const data of channels) {
    if (began > 0) for (let i = first; i < Math.min(last, began + fade); i++) data[i - first] *= (i - began) / fade
    if (end < format.frames) for (let i = Math.max(first, end - fade); i < last; i++) data[i - first] *= (end - 1 - i) / fade
  }
}

/** A short, dry tick. The first beat of a bar is higher and louder. */
function tick(ctx: BaseAudioContext, first: boolean): AudioBuffer {
  const buffer = ctx.createBuffer(1, Math.round(CLICK_S * ctx.sampleRate), ctx.sampleRate), data = buffer.getChannelData(0)
  for (let i = 0; i < data.length; i++) {
    const t = i / ctx.sampleRate
    data[i] = (first ? 1 : 0.6) * Math.sin(2 * Math.PI * (first ? 1800 : 1200) * t) * Math.exp(-t / 0.009) * (1 - i / data.length)
  }
  return buffer
}

/** One set of files playing together from one position. */
export class Deck {
  readonly output: GainNode
  private groups = new Map<string | null, GainNode>()
  private tracks: { source: Source; format: WavFormat; first: number; end: number; next: number; input: GainNode }[] = []
  private pieces = new Map<AudioBufferSourceNode, true>()
  private timer: ReturnType<typeof setInterval> | undefined
  private stopped = false
  private startedAt = 0
  private from = 0
  private click: { every: number; bar: number; next: number; sounds: AudioBuffer[]; to: GainNode } | null = null
  private clicks = new Map<AudioBufferSourceNode, number>()

  constructor(private ctx: BaseAudioContext, private sources: Source[], private onError: (error: Error) => void = () => {}) {
    this.output = ctx.createGain()
  }

  /** Opens the files and reads the first pieces, so that playback can start everywhere at once. */
  async prepare(from: number, gain: GroupGain, untilS = from + 2 * PIECE_S): Promise<() => void> {
    const rate = this.ctx.sampleRate
    this.from = Math.round(from * rate) / rate
    const formats = await Promise.all(this.sources.map(s => openWav(s.url)))
    this.sources.forEach((source, i) => {
      if (!this.groups.has(source.group)) {
        const node = this.ctx.createGain()
        node.gain.value = gain(source.group)
        node.connect(this.output)
        this.groups.set(source.group, node)
      }
      const input = this.ctx.createGain()
      // A mono recording goes to both sides at -3 dB, exactly as the engine does it.
      input.gain.value = dbGain(source.gainDb) * (formats[i].channels === 1 ? Math.SQRT1_2 : 1)
      input.connect(this.groups.get(source.group)!)
      const { sampleRate, frames } = formats[i]
      const first = Math.round((source.fromS ?? 0) * sampleRate)
      const end = source.toS === undefined ? frames : Math.min(frames, Math.round(source.toS * sampleRate))
      const next = first + Math.max(0, Math.round((this.from - source.offsetS) * sampleRate))
      this.tracks.push({ source, format: formats[i], first, end, next, input })
    })
    const ready = await Promise.all(this.tracks.map(track => this.read(track, untilS)))
    return () => ready.flat().forEach(play => play())
  }

  /** Reads one track up to a song position. Returns what schedules the pieces. */
  private async read(track: Deck['tracks'][number], untilS: number): Promise<(() => void)[]> {
    const { source, format, end } = track, began = track.first
    const size = format.channels * format.bytesPerSample
    const waiting = []
    while (track.next < end && (track.next - began) / format.sampleRate + source.offsetS < untilS) {
      const first = track.next
      const count = Math.min(Math.round(PIECE_S * format.sampleRate), end - first)
      track.next += count
      waiting.push(fetchRange(source.url, format.dataStart + first * size, format.dataStart + (first + count) * size - 1)
        .then(bytes => {
          const channels = decode(bytes, format)
          soften(channels, first, began, end, format)
          const buffer = this.ctx.createBuffer(format.channels, channels[0].length, format.sampleRate)
          channels.forEach((data, i) => buffer.copyToChannel(data, i))
          return () => this.place(buffer, track.input, (first - began) / format.sampleRate + source.offsetS)
        }))
    }
    return Promise.all(waiting)
  }

  private place(buffer: AudioBuffer, input: AudioNode, songTime: number): void {
    if (this.stopped) return
    const when = this.startedAt + songTime - this.from
    const late = this.ctx.currentTime - when // only if the disk could not keep up: skip ahead, stay in sync
    if (late >= buffer.duration) return
    const node = this.ctx.createBufferSource()
    node.buffer = buffer
    node.connect(input)
    node.onended = () => { node.disconnect(); this.pieces.delete(node) }
    this.pieces.set(node, true)
    if (late > 0) node.start(0, late)
    else node.start(when)
  }

  start(at: number, scheduleFirst: () => void): void {
    this.startedAt = Math.round(at * this.ctx.sampleRate) / this.ctx.sampleRate
    scheduleFirst()
    const more = () => {
      this.addClicks()
      for (const track of this.tracks) {
        this.read(track, this.position + AHEAD_S).then(ready => ready.forEach(play => play()),
          error => { if (!this.stopped) this.onError(error) })
      }
    }
    more()
    this.timer = setInterval(more, 250)
  }

  /** Turns the metronome on, off or to another tempo. Call it after start(). */
  setClick(click: Click | null, gain: number): void {
    for (const [node, when] of this.clicks) if (when > this.ctx.currentTime) { node.onended = null; node.stop(); node.disconnect(); this.clicks.delete(node) }
    this.click = null
    if (!click) return
    const to = this.ctx.createGain()
    to.gain.value = gain
    to.connect(this.output)
    this.click = { ...click, next: Math.ceil(this.position / click.every - 1e-6), sounds: [tick(this.ctx, true), tick(this.ctx, false)], to }
    this.addClicks()
  }

  private addClicks(): void {
    for (const c = this.click; c && c.next * c.every < this.position + AHEAD_S; c.next++) {
      const node = this.ctx.createBufferSource(), when = Math.max(0, this.startedAt + c.next * c.every - this.from)
      node.buffer = c.sounds[c.next % c.bar ? 1 : 0]
      node.connect(c.to)
      node.onended = () => { node.disconnect(); this.clicks.delete(node) }
      this.clicks.set(node, when)
      node.start(when)
    }
  }

  get position(): number { return this.from + Math.max(0, this.ctx.currentTime - this.startedAt) }

  setGroup(group: string | null, value: number): void {
    this.groups.get(group)?.gain.setTargetAtTime(value, this.ctx.currentTime, 0.012)
  }

  /** Fades out, then lets go of everything. */
  stop(at = this.ctx.currentTime, fade = 0.02): void {
    clearInterval(this.timer)
    this.output.gain.setValueAtTime(this.output.gain.value, at)
    this.output.gain.linearRampToValueAtTime(0, at + fade)
    setTimeout(() => {
      this.stopped = true
      for (const node of [...this.pieces.keys(), ...this.clicks.keys()]) { node.onended = null; node.stop(); node.disconnect() }
      this.pieces.clear()
      this.clicks.clear()
      this.output.disconnect()
    }, Math.max(0, at - this.ctx.currentTime + fade) * 1000 + 50)
  }
}

export interface Program { sources: Source[]; levelDb: number; durationS: number }

export class Player {
  private ctx: AudioContext | null = null
  private volumeNode: GainNode | null = null
  private deck: Deck | null = null
  private ticket = 0
  private restingAt = 0
  private volumeValue = 1
  private click: Click | null = null
  playing = false

  constructor(private sampleRate: number, private program: Program,
              private gain: GroupGain, private changed: () => void, private failed: (message: string) => void) {}

  get position(): number { return Math.min(this.program.durationS, this.playing && this.deck ? this.deck.position : this.restingAt) }

  /** Call often while playing: stops at the end of the song. */
  tick(): number {
    if (this.playing && this.deck && this.deck.position >= this.program.durationS) { this.pause(); this.restingAt = 0 }
    return this.position
  }

  async play(): Promise<void> {
    this.playing = true
    this.changed()
    await this.restart(this.restingAt)
  }

  pause(): void {
    this.restingAt = this.position
    this.ticket++
    this.playing = false
    this.deck?.stop()
    this.deck = null
    this.changed()
  }

  seek(to: number): void {
    const at = Math.min(Math.max(0, to), Math.max(0, this.program.durationS - 0.05))
    this.restingAt = at
    if (this.playing) void this.restart(at)
  }

  /** Swaps what is playing without losing the place. */
  setProgram(program: Program): void {
    this.program = program
    if (this.playing) void this.restart(null)
  }

  refreshGroups(): void {
    for (const group of new Set(this.program.sources.map(s => s.group))) this.deck?.setGroup(group, this.gain(group))
  }

  setVolume(value: number): void {
    this.volumeValue = value
    if (this.ctx) this.volumeNode?.gain.setTargetAtTime(value, this.ctx.currentTime, 0.012)
  }

  setClick(click: Click | null): void {
    this.click = click
    this.deck?.setClick(click, this.clickGain)
  }
  /** The tracks are turned down when there are many. The metronome is not. */
  private get clickGain(): number { return CLICK_PEAK / dbGain(this.program.levelDb) }

  close(): void {
    this.ticket++
    this.playing = false
    this.deck?.stop()
    void this.ctx?.close()
    this.ctx = null
  }

  /** from = null keeps the current place, and the two versions are swapped at the same musical moment. */
  private async restart(from: number | null): Promise<void> {
    const ticket = ++this.ticket
    try {
      if (!this.ctx) {
        this.ctx = new AudioContext({ sampleRate: this.sampleRate, latencyHint: 'playback' })
        this.volumeNode = this.ctx.createGain()
        this.volumeNode.gain.value = this.volumeValue
        this.volumeNode.connect(this.ctx.destination)
      }
      const ctx = this.ctx
      if (ctx.state === 'suspended') await ctx.resume()
      const lead = 0.4
      const swapAt = ctx.currentTime + lead
      const target = from ?? (this.deck ? this.deck.position + lead : this.restingAt)
      const next = new Deck(ctx, this.program.sources, error => { if (ticket === this.ticket) { this.pause(); this.failed(error.message) } })
      next.output.gain.value = 0
      const schedule = await next.prepare(target, this.gain)
      if (ticket !== this.ticket || this.ctx !== ctx) return
      const at = from === null && ctx.currentTime < swapAt ? swapAt : ctx.currentTime + 0.05
      if (from === null && at !== swapAt) return void this.restart(null) // the disk was slow: aim again
      next.output.connect(this.volumeNode!)
      next.output.gain.setValueAtTime(0, at)
      next.output.gain.linearRampToValueAtTime(dbGain(this.program.levelDb), at + 0.02)
      next.start(at, schedule)
      next.setClick(this.click, this.clickGain)
      this.deck?.stop(at)
      this.deck = next
      this.refreshGroups()
    } catch (error) {
      if (ticket !== this.ticket) return
      this.playing = false
      this.changed()
      this.failed(error instanceof Error ? error.message : String(error))
    }
  }
}
