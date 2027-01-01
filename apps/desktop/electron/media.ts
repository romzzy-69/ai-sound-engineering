// Serves audio from opened projects to the player, in pieces, and nothing else.
import { createReadStream } from 'node:fs'
import { realpath, stat } from 'node:fs/promises'
import { extname, join, sep } from 'node:path'
import { Readable } from 'node:stream'

/**
 * Turns media://project/<key>/<path> into a file, or null when it is not a WAV inside that project.
 * media://recording/<key>/<name> is a recording of the song being set up. Only the key counts.
 */
export async function resolveMedia(url: string, projects: Map<string, string>, recordings: Map<string, string> = new Map()): Promise<string | null> {
  const parsed = new URL(url)
  const [key, ...rest] = parsed.pathname.split('/').filter(Boolean).map(decodeURIComponent)
  if (parsed.host === 'recording') return (key && recordings.get(key)) || null
  const folder = key && projects.get(key)
  if (parsed.host !== 'project' || !folder || !rest.length) return null
  try {
    const root = await realpath(folder)
    const file = await realpath(join(root, ...rest))
    return file.startsWith(root + sep) && extname(file).toLowerCase() === '.wav' ? file : null
  } catch { return null }
}

export async function serveMedia(request: Request, projects: Map<string, string>, recordings?: Map<string, string>): Promise<Response> {
  const file = await resolveMedia(request.url, projects, recordings)
  if (!file) return new Response(null, { status: 404 })
  const size = (await stat(file)).size
  const range = /^bytes=(\d+)-(\d*)$/.exec(request.headers.get('range') ?? '')
  const start = range ? Number(range[1]) : 0
  const end = Math.min(range?.[2] ? Number(range[2]) : size - 1, size - 1)
  if (start > end) return new Response(null, { status: 416, headers: { 'content-range': `bytes */${size}` } })
  return new Response(Readable.toWeb(createReadStream(file, { start, end })) as ReadableStream, {
    status: range ? 206 : 200,
    headers: {
      'content-type': 'audio/wav', 'content-length': String(end - start + 1), 'accept-ranges': 'bytes',
      'content-range': `bytes ${start}-${end}/${size}`, 'access-control-allow-origin': '*',
      'access-control-expose-headers': 'content-range', 'cache-control': 'no-store',
    },
  })
}
