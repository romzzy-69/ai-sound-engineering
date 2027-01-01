// What the app needs from any AI provider. Adding one means one new adapter and no other change.
import type { AiModel } from '../../src/types'

export type Fetch = (url: string, init: RequestInit) => Promise<Response>

export interface Question { model: string; instructions: string; text: string; schema: object }

export interface AiProvider {
  name: string
  hosts: string[] // the only addresses this adapter may contact
  keyPage: string
  listModels(key: string, signal: AbortSignal): Promise<AiModel[]>
  /** Which other models to ask when `model` is overloaded, best first. Never a dearer kind than the user chose. */
  standbys(models: AiModel[], model: string): AiModel[]
  /** The answer is untrusted until the engine has checked it. */
  propose(question: Question, key: string, signal: AbortSignal): Promise<unknown>
}

/** A problem worth explaining to the user. `until` is when trying again makes sense, in milliseconds. */
export class AiProblem extends Error {
  constructor(public kind: 'minute' | 'day' | 'key' | 'model' | 'busy' | 'long' | 'answer' | 'ai', message: string, public until?: number) {
    super(message)
  }
}
