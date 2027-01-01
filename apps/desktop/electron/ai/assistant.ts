// One request to an AI, from the user's words to a checked list of changes. Nothing is rendered here.
import type { AiModel, AiState, AiSuggestion, Result } from '../../src/types'
import { suggested } from './gemini'
import { INSTRUCTIONS, write } from './prompt'
import { AiProblem, type AiProvider } from './provider'
import type { AiSettings } from './settings'

export interface EngineSide {
  describe(folder: string, version: number): Promise<Result<{ song: object; schema: object }>>
  check(folder: string, version: number, proposal: unknown): Promise<Result<Omit<AiSuggestion, 'id'>>>
  say(stage: string, done: number): void
  log(text: string): void
}
export interface Accepted { folder: string; version: number; request: string; proposal: unknown; provider: string; model: string }

const LONGEST_MS = 120_000

export class Assistant {
  private stopper: AbortController | null = null
  private accepted: (Accepted & { id: number }) | null = null
  private nextId = 1
  private known: { at: string; value: { song: object; schema: object } } | null = null // finished versions never change

  constructor(private provider: AiProvider, private settings: AiSettings, private engine: EngineSide, private pause = 3000) {}

  get busy(): boolean { return this.stopper !== null }
  stop(): void { this.stopper?.abort() }

  state(): AiState {
    return { provider: this.provider.name, ready: Boolean(this.settings.key), remembered: this.settings.remembered, model: this.settings.model }
  }

  /** Runs one thing that can be stopped, and turns every failure into words without the key in them. */
  private async guarded<T>(work: (signal: AbortSignal) => Promise<Result<T>>): Promise<Result<T>> {
    if (this.stopper) return { ok: false, kind: 'busy', message: `${this.provider.name} is still answering. Wait for it, or stop it.` }
    const stopper = this.stopper = new AbortController()
    const timer = setTimeout(() => stopper.abort('slow'), LONGEST_MS)
    try {
      return await work(stopper.signal)
    } catch (error) {
      if (stopper.signal.aborted) {
        return stopper.signal.reason === 'slow'
          ? { ok: false, kind: 'ai', message: `${this.provider.name} took too long to answer. Try again in a few minutes.` }
          : { ok: false, kind: 'cancelled', message: 'Stopped. Nothing was changed.' }
      }
      if (error instanceof AiProblem) return { ok: false, kind: error.kind, message: error.message, until: error.until }
      const key = this.settings.key, text = String(error instanceof Error ? error.stack : error)
      this.engine.log(`AI: ${key ? text.replaceAll(key, '[key]') : text}\n`)
      return { ok: false, kind: 'ai', message: 'Something went wrong while asking. Nothing was changed.' }
    } finally {
      clearTimeout(timer)
      this.stopper = null
    }
  }

  private wait(signal: AbortSignal): Promise<void> {
    return new Promise((go, no) => {
      const timer = setTimeout(go, this.pause)
      signal.addEventListener('abort', () => { clearTimeout(timer); no(signal.reason) }, { once: true })
    })
  }

  setKey(typed: string): Promise<Result<AiModel[]>> {
    return this.guarded(async signal => {
      const key = typed.trim()
      if (!/^[\x21-\x7e]{20,400}$/.test(key)) throw new AiProblem('key', 'That does not look like a key. Copy it again from Google AI Studio.')
      const models = await this.provider.listModels(key, signal)
      this.settings.setKey(key, models.some(m => m.id === this.settings.model) ? this.settings.model : suggested(models))
      return { ok: true, value: models }
    })
  }

  models(): Promise<Result<AiModel[]>> {
    return this.guarded(async signal => ({ ok: true, value: await this.provider.listModels(this.settings.key, signal) }))
  }

  setModel(model: string): void { if (/^[\w.-]{1,120}$/.test(model)) this.settings.setModel(model) }
  agree(): void { this.settings.agree() }
  forget(): void { this.settings.forget(); this.accepted = null }

  /** The suggestion the user said yes to. Kept until the next question, so stopping a mix does not cost another request. */
  take(id: number): Accepted | null {
    if (this.accepted?.id !== id) return null
    const { id: _, ...wanted } = this.accepted
    return wanted
  }

  propose(folder: string, version: number, request: string): Promise<Result<AiSuggestion>> {
    return this.guarded(async signal => {
      this.accepted = null
      const key = this.settings.key, model = this.settings.model
      if (!key) return { ok: false, kind: 'nokey', message: `Add your own ${this.provider.name} key first.` }
      const at = `${folder}|${version}`
      if (this.known?.at !== at) {
        const described = await this.engine.describe(folder, version)
        if (!described.ok) return described
        this.known = { at, value: described.value }
      }
      const { song, schema } = this.known.value
      if (!this.settings.agreed) return { ok: false, kind: 'consent', message: `${INSTRUCTIONS}\n\n${write(request, song)}` }
      signal.throwIfAborted()

      const answeredBy = async (model: string): Promise<Result<AiSuggestion>> => {
        let wrong: string | undefined
        for (let attempt = 1; ; attempt++) {
          try {
            const proposal = await this.provider.propose({ model, instructions: INSTRUCTIONS, text: write(request, song, wrong), schema }, key, signal)
            signal.throwIfAborted()
            const checked = await this.engine.check(folder, version, proposal)
            if (checked.ok) {
              const id = this.nextId++
              this.accepted = { id, folder, version, request, proposal, provider: this.provider.name, model }
              return { ok: true, value: { id, ...checked.value } }
            }
            if (checked.kind !== 'proposal' && checked.kind !== 'invalid') return checked
            throw new AiProblem('answer', checked.message)
          } catch (error) {
            if (signal.aborted || !(error instanceof AiProblem) || error.kind !== 'answer') throw error
            if (attempt > 1) throw new AiProblem('ai', `${this.provider.name} gave an answer that broke the safety rules twice, so it was not used. Try other words, or another model in AI settings.`)
            wrong = error.message
          }
        }
      }
      const isBusy = (error: unknown): error is AiProblem => !signal.aborted && error instanceof AiProblem && error.kind === 'busy'

      this.engine.say(`Waiting for ${this.provider.name}`, 0.9)
      try { return await answeredBy(model) } catch (error) { if (!isBusy(error)) throw error }
      this.engine.say(`${this.provider.name} is overloaded. Trying again`, 0.9)
      await this.wait(signal)
      let busy: AiProblem
      try { return await answeredBy(model) } catch (error) { if (!isBusy(error)) throw error; busy = error }

      // Overload is usually one model at a time, so the others the key can use are worth a try.
      const all = await this.provider.listModels(key, signal).catch(() => [])
      const tried: string[] = []
      for (const other of this.provider.standbys(all, model)) {
        this.engine.say(`Trying ${other.name} instead`, 0.9)
        try {
          const answer = await answeredBy(other.id)
          return answer.ok ? { ok: true, value: { ...answer.value, instead: { wanted: all.find(m => m.id === model)?.name ?? model, used: other.name } } } : answer
        } catch (error) {
          if (signal.aborted || !(error instanceof AiProblem) || error.kind === 'key') throw error
          tried.push(other.name) // overloaded too, or not offered to this key
        }
      }
      throw tried.length ? new AiProblem('busy', `${busy.message} The app also tried ${tried.join(' and ')}, without luck.`) : busy
    })
  }
}
