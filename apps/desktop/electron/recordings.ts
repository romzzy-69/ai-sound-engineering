import { readdir, stat } from 'node:fs/promises'
import { basename, extname, join } from 'node:path'
import type { Result } from '../src/types'

export const AUDIO = ['wav', 'flac', 'aif', 'aiff']
export const MOST = 64 // the engine's limit for one song
const DEEPEST = 4

const isAudio = (name: string) => AUDIO.includes(extname(name).slice(1).toLowerCase())
// Zip files made on a Mac carry a hidden twin of every recording, which is not audio.
const isHidden = (name: string) => name.startsWith('.') || name === '__MACOSX'
// A song this app has mixed: take its original recordings, not the finished versions.
const isVersion = (name: string) => /^v\d{3}(\.partial)?$/.test(name)

/** Every recording among these files and inside these folders. Only looks, never opens or changes anything. */
export async function findRecordings(paths: string[]): Promise<Result<string[]>> {
  const found: string[] = []
  const look = async (folder: string, depth: number): Promise<void> => {
    const inside = (await readdir(folder, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }))
    for (const item of inside) if (item.isFile() && isAudio(item.name) && !isHidden(item.name)) found.push(join(folder, item.name))
    for (const item of inside) {
      if (found.length > MOST) return
      if (item.isDirectory() && depth < DEEPEST && !isHidden(item.name) && !isVersion(item.name)) {
        await look(join(folder, item.name), depth + 1).catch(() => {}) // a folder Windows will not let us read
      }
    }
  }
  let folders = 0
  for (const path of paths) {
    if ((await stat(path)).isDirectory()) { folders++; await look(path, 0) }
    else if (isAudio(path) && !isHidden(basename(path))) found.push(path)
  }
  if (found.length > MOST) {
    return { ok: false, kind: 'problem', message: `That is more than ${MOST} recordings, the most one song can have. Choose the tracks of a single song.` }
  }
  if (paths.length && !found.length) {
    return { ok: false, kind: 'problem', message: folders ? 'There are no WAV, FLAC or AIFF recordings in that folder.'
      : 'Those are not recordings this app can read. Choose WAV, FLAC or AIFF files, one per microphone or track.' }
  }
  return { ok: true, value: found }
}
