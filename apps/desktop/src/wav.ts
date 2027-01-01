// Just enough WAV reading to stream the files this app makes and imports.

export interface WavFormat {
  sampleRate: number; channels: number; bytesPerSample: number; float: boolean
  dataStart: number; frames: number
}

/** Reads the header from the first bytes of a file. Returns null when more bytes are needed. */
export function parseWav(bytes: ArrayBuffer): WavFormat | null {
  const view = new DataView(bytes)
  const tag = (at: number) => String.fromCharCode(view.getUint8(at), view.getUint8(at + 1), view.getUint8(at + 2), view.getUint8(at + 3))
  if (view.byteLength < 12 || tag(0) !== 'RIFF' || tag(8) !== 'WAVE') throw new Error('This is not a WAV file.')
  let format: Omit<WavFormat, 'dataStart' | 'frames'> | null = null
  for (let at = 12; at + 8 <= view.byteLength;) {
    const id = tag(at), size = view.getUint32(at + 4, true), body = at + 8
    if (id === 'fmt ') {
      if (body + Math.min(size, 26) > view.byteLength) return null
      let code = view.getUint16(body, true)
      if (code === 0xfffe) code = view.getUint16(body + 24, true) // the real format of an "extensible" WAV
      const bits = view.getUint16(body + 14, true)
      if (!((code === 1 && [16, 24, 32].includes(bits)) || (code === 3 && bits === 32))) {
        throw new Error(`This kind of WAV cannot be played here (format ${code}, ${bits} bits).`)
      }
      format = { sampleRate: view.getUint32(body + 4, true), channels: view.getUint16(body + 2, true),
                 bytesPerSample: bits / 8, float: code === 3 }
    } else if (id === 'data') {
      if (!format) throw new Error('This WAV file is damaged.')
      return { ...format, dataStart: body, frames: Math.floor(size / (format.channels * format.bytesPerSample)) }
    }
    at = body + size + (size % 2)
  }
  return null
}

/** Interleaved samples to one array per channel, scaled to -1..1. */
export function decode(bytes: ArrayBuffer, format: Pick<WavFormat, 'channels' | 'bytesPerSample' | 'float'>): Float32Array<ArrayBuffer>[] {
  const { channels, bytesPerSample, float } = format
  const frames = Math.floor(bytes.byteLength / (channels * bytesPerSample))
  const view = new DataView(bytes)
  const read = float ? (at: number) => view.getFloat32(at, true)
    : bytesPerSample === 2 ? (at: number) => view.getInt16(at, true) / 0x8000
    : bytesPerSample === 3 ? (at: number) => (view.getInt8(at + 2) * 0x10000 + view.getUint16(at, true)) / 0x800000
    : (at: number) => view.getInt32(at, true) / 0x80000000
  return Array.from({ length: channels }, (_, channel) => {
    const out = new Float32Array(frames)
    for (let i = 0, at = channel * bytesPerSample; i < frames; i++, at += channels * bytesPerSample) out[i] = read(at)
    return out
  })
}
