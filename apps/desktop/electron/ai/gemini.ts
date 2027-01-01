// Google Gemini, through its Interactions API. Formats checked against Google's documentation in January 2027.
import type { AiModel } from '../../src/types'
import { AiProblem, type AiProvider, type Fetch, type Question } from './provider'

const HOST = 'https://generativelanguage.googleapis.com'
const OTHER_JOBS = /tts|image|audio|live|embed|robotics|computer|transcribe|translate|customtools/

/** Google gives new daily requests at midnight in California, which is another time of day for most people. */
export function nextReset(now: number): number {
  const time = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Los_Angeles', hour: 'numeric', minute: 'numeric', second: 'numeric', hourCycle: 'h23' })
  const secondsIn = (at: number) => {
    const part = Object.fromEntries(time.formatToParts(at).map(p => [p.type, Number(p.value)]))
    return part.hour * 3600 + part.minute * 60 + part.second
  }
  const guess = Math.floor(now / 1000) * 1000 + (86400 - secondsIn(now)) * 1000
  const off = secondsIn(guess) // not midnight when the clocks change that day
  return guess - (off > 43200 ? off - 86400 : off) * 1000
}

const clock = (at: number, now: number) => {
  const time = new Date(at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
  return new Date(at).getDate() === new Date(now).getDate() ? `${time} today` : `${time} tomorrow`
}

interface GoogleError { code?: string | number; status?: string; message?: string; details?: Record<string, any>[] }

/** Turns Google's answer into plain words. It has two error formats, and both reach this app. */
export function explain(status: number, body: unknown, model: string, now = Date.now()): AiProblem {
  const error: GoogleError = (Array.isArray(body) ? body[0] : body as any)?.error ?? {}
  const said = String(error.message ?? ''), details = Array.isArray(error.details) ? error.details : []
  const code = (typeof error.code === 'string' ? error.code : error.status ?? '').toLowerCase()
  const reasons = details.map(d => d.reason).join(' ')
  const quotas = details.flatMap(d => Array.isArray(d.violations) ? d.violations : []).map((v: any) => `${v?.quotaId} ${v?.quotaMetric}`).join(' ')

  if (/reported as leaked/i.test(said)) return new AiProblem('key', 'Google has blocked this key because it was found somewhere public. Make a new key and replace it in AI settings.')
  if (status === 401 || code === 'authentication' || /API_KEY_INVALID|API key (not valid|expired|not found)/i.test(`${reasons} ${said}`)) {
    return new AiProblem('key', 'Google did not accept this key. Check that you copied all of it. A brand new key can take a minute to start working.')
  }
  if (status === 402 || code === 'payment_required') return new AiProblem('ai', 'The prepaid credit for this key has run out. Add credit in Google AI Studio, or use a free key.')
  if (status === 429) {
    const reset = nextReset(now)
    if (/limit: 0\b/.test(said)) return new AiProblem('model', `This key cannot use ${model} for free. Choose another model in AI settings.`)
    if (code === 'quota_exceeded' || /PerDay/i.test(quotas)) {
      return new AiProblem('day', `You have used all the requests Google allows this key today. You get new ones at ${clock(reset, now)}. `
        + 'Until then, another model in AI settings may still have some left, and Automatic always works.', reset)
    }
    const wait = Number(details.find(d => d.retryDelay)?.retryDelay?.replace?.('s', '') ?? /retry in ([\d.]+)s/i.exec(said)?.[1] ?? 60)
    const until = now + Math.min(Math.max(Number.isFinite(wait) ? Math.ceil(wait) : 60, 5), 300) * 1000
    if (code === 'rate_limit_exceeded' || code === 'too_many_requests' || /PerMinute/i.test(quotas)) {
      return new AiProblem('minute', 'That was more than Google allows this key in one minute. Nothing is wrong. Wait for the countdown, then ask again.', until)
    }
    return new AiProblem('minute', 'This key has reached one of Google’s limits, but Google did not say which. Wait a minute and ask again. '
      + `If it keeps happening, today’s requests are used up, and you get new ones at ${clock(reset, now)}.`, until)
  }
  if (/token.*(exceed|too (long|large|many))|context (window|length)|too long/i.test(said)) {
    return new AiProblem('long', `This song’s details are too long for ${model}. Choose a model that can read more in AI settings, or use Automatic.`)
  }
  if (status === 404) return new AiProblem('model', `Google no longer offers ${model} to this key. Choose another model in AI settings.`)
  if (/location is not supported|region/i.test(said)) return new AiProblem('ai', 'Google does not offer Gemini in your country yet. Automatic still works.')
  if (status === 403 || code === 'failed_precondition') {
    return new AiProblem('key', 'Google will not let this key use Gemini yet. Open Google AI Studio and see if it asks you to verify your account or set up billing.')
  }
  if (status >= 500) return new AiProblem('busy', `Google says ${model} is overloaded right now. This is on Google’s side, and your key is fine. Try again in a few minutes, or use Automatic.`)
  return new AiProblem('ai', `Google could not handle that request (code ${status}${code ? `, ${code}` : ''}).`)
}

const BLOCKED = /safety|prohibited|blocklist|recitation|spii|language|content_blocked/i

/** Finds the answer in Google's reply, or says why there is none. */
export function answerIn(reply: any, model: string): unknown {
  const fault = reply?.errors?.[0]
  if (fault && BLOCKED.test(String(fault.code))) throw new AiProblem('ai', 'Gemini refused to answer that. Try other words.')
  if (reply?.status === 'incomplete') throw new AiProblem('long', 'Gemini ran out of room before it finished its answer. Ask for fewer things at once.')
  const text = (Array.isArray(reply?.steps) ? reply.steps : []).filter((s: any) => s?.type === 'model_output')
    .flatMap((s: any) => s.content ?? []).filter((c: any) => c?.type === 'text').map((c: any) => c.text).join('')
  if (reply?.status === 'failed' || !text) throw new AiProblem('ai', `${model} did not give an answer. Try again, or use other words.`)
  try { return JSON.parse(text) } catch { throw new AiProblem('answer', 'The answer was not valid JSON.') }
}

const version = (id: string) => Number(/^gemini-(\d+(?:\.\d+)?)-flash$/.exec(id)?.[1] ?? 0)

/** The newest plain Flash model: quick, able, and the kind Google offers on free keys. */
export function suggested(models: AiModel[]): string {
  const best = models.reduce((a, b) => version(b.id) > version(a.id) ? b : a, models[0])
  return version(best.id) ? best.id : (models.find(m => m.id === 'gemini-flash-latest') ?? best).id
}

/** Other Flash models, newest first, then the lighter ones. These are the kinds a free key can use. */
export function standbys(models: AiModel[], model: string): AiModel[] {
  const rank = (id: string) => {
    const [, number, lite] = /^gemini-(\d+(?:\.\d+)?)-flash(-lite)?$/.exec(id) ?? []
    return number ? Number(number) - (lite ? 1000 : 0) : null
  }
  const light = model.includes('lite') // someone who chose the cheapest kind stays with it
  return models.filter(m => m.id !== model && rank(m.id) !== null && (!light || m.id.includes('lite')))
    .sort((a, b) => rank(b.id)! - rank(a.id)!).slice(0, 3)
}

export function gemini(fetch: Fetch, host = HOST): AiProvider {
  async function call(path: string, init: RequestInit, key: string, model: string): Promise<any> {
    let response: Response
    try {
      response = await fetch(`${host}/v1beta/${path}`, { ...init, redirect: 'error', credentials: 'omit',
        headers: { 'x-goog-api-key': key, 'content-type': 'application/json', 'api-revision': '2026-05-20' } })
    } catch (error) {
      if (init.signal?.aborted) throw error
      throw new AiProblem('ai', 'Could not reach Google. Check your internet connection. Automatic works without it.')
    }
    const body = await response.json().catch(() => null)
    init.signal?.throwIfAborted()
    if (!response.ok) throw explain(response.status, body, model)
    return body
  }

  return {
    name: 'Gemini', hosts: [new URL(host).host], keyPage: 'https://aistudio.google.com/apikey', standbys,
    async listModels(key, signal) {
      const found: AiModel[] = []
      let page = ''
      do {
        const reply = await call(`models?pageSize=1000${page && `&pageToken=${encodeURIComponent(page)}`}`, { signal }, key, 'Gemini')
        for (const m of Array.isArray(reply?.models) ? reply.models : []) {
          const id = String(m.name).replace('models/', '')
          if (id.startsWith('gemini-') && !OTHER_JOBS.test(id) && m.supportedGenerationMethods?.includes('generateContent')) {
            found.push({ id, name: String(m.displayName ?? id) })
          }
        }
        page = typeof reply?.nextPageToken === 'string' ? reply.nextPageToken : ''
      } while (page && found.length < 500)
      if (!found.length) throw new AiProblem('key', 'Google accepted this key, but it offers no Gemini models.')
      return found
    },
    async propose({ model, instructions, text, schema }: Question, key, signal) {
      return answerIn(await call('interactions', { method: 'POST', signal, body: JSON.stringify({
        model, system_instruction: instructions, input: text, store: false,
        response_format: { type: 'text', mime_type: 'application/json', schema } }) }, key, model), model)
    },
  }
}
