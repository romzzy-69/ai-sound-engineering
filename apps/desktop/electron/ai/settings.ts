// The user's key and choices. The key is encrypted by Windows, and never leaves the main process except to its provider.
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'

export interface Vault { available(): boolean; lock(text: string): Buffer; open(data: Buffer): string }
interface Saved { key?: string; model?: string; agreed?: boolean }

export class AiSettings {
  private saved: Saved = {}
  private inMemory = '' // used only when Windows cannot encrypt: kept until the app closes, and never written down

  constructor(private file: string, private vault: Vault) {
    try {
      const found = JSON.parse(readFileSync(file, 'utf8'))
      if (found && typeof found === 'object') this.saved = found
    } catch { /* nothing saved yet */ }
  }

  private write(): void {
    mkdirSync(dirname(this.file), { recursive: true })
    writeFileSync(this.file + '.tmp', JSON.stringify(this.saved))
    renameSync(this.file + '.tmp', this.file)
  }

  get key(): string {
    if (this.inMemory) return this.inMemory
    try { return this.saved.key ? this.vault.open(Buffer.from(this.saved.key, 'base64')) : '' } catch { return '' }
  }

  get remembered(): boolean { return Boolean(this.saved.key) }
  get model(): string { return this.saved.model ?? '' }
  get agreed(): boolean { return this.saved.agreed === true }

  setKey(key: string, model: string): void {
    const safe = this.vault.available()
    this.inMemory = safe ? '' : key
    this.saved = { ...this.saved, model, key: safe ? this.vault.lock(key).toString('base64') : undefined }
    this.write()
  }

  setModel(model: string): void { this.saved.model = model; this.write() }
  agree(): void { this.saved.agreed = true; this.write() }
  forget(): void { this.inMemory = ''; this.saved = {}; this.write() }
}
