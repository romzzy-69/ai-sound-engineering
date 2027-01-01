// Where projects live, and the list on the first screen.
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, statSync, writeFileSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import type { ProjectSummary } from '../src/types'

export function safeName(name: string): string {
  const cleaned = name.replace(/[<>:"/\\|?*\x00-\x1f]/g, ' ').replace(/\s+/g, ' ').trim().replace(/[. ]+$/, '').slice(0, 60).trim()
  return !cleaned || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(cleaned) ? `Song ${cleaned}`.trim() : cleaned
}

/** A new folder for a project. Never an existing one. */
export function newFolder(home: string, name: string): string {
  const base = safeName(name)
  for (let n = 1; ; n++) {
    const folder = join(home, n === 1 ? base : `${base} ${n}`)
    if (!existsSync(folder)) { mkdirSync(folder, { recursive: true }); return folder }
  }
}

const versionsIn = (folder: string) => {
  try { return readdirSync(folder).filter(f => /^v\d{3,}$/.test(f)).sort() } catch { return [] }
}

export class RecentProjects {
  constructor(private file: string) {}

  private read(): string[] {
    try {
      const list = JSON.parse(readFileSync(this.file, 'utf8'))
      return Array.isArray(list) ? list.filter(f => typeof f === 'string') : []
    } catch { return [] }
  }

  remember(folder: string): void {
    const list = [folder, ...this.read().filter(f => resolve(f) !== resolve(folder))].slice(0, 50)
    mkdirSync(dirname(this.file), { recursive: true })
    writeFileSync(this.file + '.tmp', JSON.stringify(list, null, 2))
    renameSync(this.file + '.tmp', this.file)
  }

  list(): ProjectSummary[] {
    return this.read().map(folder => {
      const versions = versionsIn(folder)
      const last = versions.at(-1)
      return { name: basename(folder), folder, versions: versions.length, missing: !last,
               changed: last ? statSync(join(folder, last)).mtime.toISOString() : '' }
    })
  }
}
