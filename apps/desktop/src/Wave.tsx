import { memo, useLayoutEffect, useRef } from 'react'
import { endOf, SHAPE_PER_S, type Piece } from './clips'
import type { Recording } from './Timeline'
import { useDark } from './Look'

const TITLE = 17 // the strip with the recording's name

/** The waveforms of one track. Only the part on screen is drawn, so long songs stay quick. */
export const Wave = memo(function Wave({ pieces, recordings, scale, left, width, high }: {
  pieces: Piece[]; recordings: Map<string, Recording>; scale: number; left: number; width: number; high: number
}) {
  const canvas = useRef<HTMLCanvasElement>(null), dark = useDark()
  useLayoutEffect(() => {
    const at = canvas.current!, density = window.devicePixelRatio || 1
    at.width = Math.round(width * density); at.height = Math.round(high * density)
    const pen = at.getContext('2d')!
    pen.scale(density, density)
    pen.fillStyle = getComputedStyle(at).color
    const middle = TITLE + (high - TITLE) / 2, half = (high - TITLE) / 2 - 4
    for (const p of pieces) {
      const { shape, loudest } = recordings.get(p.path)!
      const first = Math.max(0, Math.floor(p.at_s * scale - left)), last = Math.min(width, Math.ceil(endOf(p) * scale - left))
      if (last <= first) continue
      const sample = (i: number) => shape[Math.min(shape.length - 1, Math.max(0, i))] / loudest
      const tall: number[] = []
      for (let x = first; x <= last; x++) {
        const from = ((x + left) / scale - p.at_s + p.from_s) * SHAPE_PER_S, to = from + SHAPE_PER_S / scale
        let peak = 0
        if (to - from < 1) { const i = Math.floor(from), part = from - i; peak = sample(i) * (1 - part) + sample(i + 1) * part } // close up: a smooth line
        else for (let i = Math.floor(from); i < to; i++) peak = Math.max(peak, sample(i))
        tall.push(Math.max(0.5, peak ** 1.5 * half)) // stored as a square root. This keeps quiet notes visible without flattening loud ones
      }
      pen.beginPath()
      pen.moveTo(first, middle)
      tall.forEach((h, i) => pen.lineTo(first + i, middle - h))
      for (let i = tall.length - 1; i >= 0; i--) pen.lineTo(first + i, middle + tall[i])
      pen.fill()
    }
  }, [pieces, recordings, scale, left, width, high, dark])
  return <canvas ref={canvas} style={{ width, height: high }} aria-hidden="true" />
})
