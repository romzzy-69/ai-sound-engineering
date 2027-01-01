// Runs the audio engine as a separate process and talks to it in JSON lines.
import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process'
import { createInterface } from 'node:readline'
import type { Progress, Result } from '../src/types'

interface Waiting { finish(result: Result<unknown>): void; progress?: (p: Progress) => void }

export class Engine {
  private process: ChildProcessWithoutNullStreams | null = null
  private waiting = new Map<number, Waiting>()
  private nextId = 1
  private closing = false

  constructor(private command: string, private args: string[], private log: (text: string) => void,
              private cache: string) {}

  private start(): ChildProcessWithoutNullStreams {
    const child = spawn(this.command, this.args, { windowsHide: true, stdio: 'pipe', env: { ...process.env, NUMBA_CACHE_DIR: this.cache } })
    this.process = child
    createInterface({ input: child.stdout }).on('line', line => this.receive(line))
    child.stderr.on('data', data => this.log(String(data)))
    child.stdin.on('error', () => {}) // reported by 'exit' below
    const gone = (why: string) => {
      if (this.process !== child) return
      this.process = null
      if (!this.closing) this.log(`Engine stopped: ${why}\n`)
      for (const job of this.waiting.values()) {
        job.finish({ ok: false, kind: 'engine', message: `The audio engine stopped (${why}). Your recordings and finished versions are safe. Try again.` })
      }
      this.waiting.clear()
    }
    child.on('error', error => gone(error.message))
    child.on('exit', code => gone(`code ${code}`))
    return child
  }

  private receive(line: string): void {
    let message
    try { message = JSON.parse(line) } catch { return this.log(`Unreadable engine output: ${line.slice(0, 200)}\n`) }
    const job = this.waiting.get(message.id)
    if (!job) return
    if (message.progress) return job.progress?.(message.progress)
    this.waiting.delete(message.id)
    job.finish(message.error ? { ok: false, ...message.error } : { ok: true, value: message.result })
  }

  /** Starts the engine if needed. If it ever crashes, the next request starts a fresh one. */
  request<T>(method: string, params: object = {}, progress?: (p: Progress) => void): { id: number; done: Promise<Result<T>> } {
    const child = this.process ?? this.start()
    const id = this.nextId++
    const done = new Promise<Result<unknown>>(finish => this.waiting.set(id, { finish, progress })) as Promise<Result<T>>
    child.stdin.write(JSON.stringify({ id, method, params }) + '\n')
    return { id, done }
  }

  cancel(id: number): void {
    this.process?.stdin.write(JSON.stringify({ id: 0, method: 'cancel', params: { id } }) + '\n')
  }

  close(): void {
    this.closing = true
    this.process?.stdin.end() // the engine exits by itself when this closes
  }
}
