import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import type { Result } from '../../src/types'
import { Assistant, type EngineSide } from './assistant'
import { answerIn, explain, gemini, nextReset, standbys, suggested } from './gemini'
import { AiProblem, type AiProvider } from './provider'
import { AiSettings, type Vault } from './settings'

const KEY = 'AQ.test-key-that-is-long-enough-123'
const at = Date.parse('2027-01-15T20:00:00Z') // noon in California

describe('limits and other trouble, in plain words', () => {
  const rpc = (quotaId: string, more: object[] = [], message = 'Quota exceeded') => ({ error: { code: 429, status: 'RESOURCE_EXHAUSTED', message,
    details: [{ '@type': 'type.googleapis.com/google.rpc.QuotaFailure', violations: [{ quotaId }] }, ...more] } })

  it('tells a busy minute from a used-up day, in both of Google’s formats', () => {
    for (const body of [{ error: { code: 'quota_exceeded', message: 'x' } }, rpc('GenerateRequestsPerDayPerProjectPerModel-FreeTier')]) {
      const day = explain(429, body, 'm', at)
      expect(day).toMatchObject({ kind: 'day', until: Date.parse('2027-01-16T08:00:00Z') })
      expect(day.message).toMatch(/all the requests.*today.*You get new ones at/)
    }
    for (const body of [{ error: { code: 'rate_limit_exceeded', message: 'x' } }, { error: { code: 'too_many_requests', message: 'x' } }]) {
      expect(explain(429, body, 'm', at)).toMatchObject({ kind: 'minute', until: at + 60_000 })
    }
    expect(explain(429, rpc('GenerateContentInputTokensPerModelPerMinute-FreeTier', [{ retryDelay: '17.2s' }]), 'm', at)).toMatchObject({ kind: 'minute', until: at + 18_000 })
    const unsaid = explain(429, { error: { code: 429, status: 'RESOURCE_EXHAUSTED', message: 'Resource has been exhausted' } }, 'm', at)
    expect(unsaid.kind).toBe('minute')
    expect(unsaid.message).toMatch(/did not say which/) // never pretends to know
    expect(explain(429, rpc('PerDay', [], 'Quota exceeded, limit: 0'), 'gemini-x', at)).toMatchObject({ kind: 'model' })
  })

  it.each([
    [400, [{ error: { code: 400, status: 'INVALID_ARGUMENT', message: 'API key not valid. Please pass a valid API key.', details: [{ reason: 'API_KEY_INVALID' }] } }], 'key', /did not accept this key/],
    [401, { error: { code: 'authentication', message: 'bad' } }, 'key', /can take a minute/],
    [403, { error: { code: 'permission_denied', message: 'Your API key was reported as leaked.' } }, 'key', /somewhere public/],
    [403, { error: { code: 'permission_denied', message: 'no' } }, 'key', /verify your account/],
    [400, { error: { code: 'invalid_request', message: 'The input token count (40000) exceeds the maximum number of tokens allowed (32768).' } }, 'long', /too long/],
    [404, { error: { code: 'model_not_found', message: 'x' } }, 'model', /no longer offers/],
    [402, { error: { code: 'payment_required', message: 'x' } }, 'ai', /credit/],
    [503, { error: { code: 'service_unavailable', message: 'x' } }, 'busy', /overloaded/],
    [400, { error: { code: 'failed_precondition', message: 'User location is not supported for the API use.' } }, 'ai', /your country/],
    [418, null, 'ai', /code 418/],
  ])('explains %i %j', (status, body, kind, words) => {
    const problem = explain(status, body, 'm', at)
    expect(problem.kind).toBe(kind)
    expect(problem.message).toMatch(words)
  })

  it('finds midnight in California, also when the clocks change', () => {
    for (const [now, midnight] of [['2027-07-01T12:00:00Z', '2027-07-02T07:00:00Z'], ['2027-03-14T09:30:00Z', '2027-03-15T07:00:00Z'],
      ['2027-11-07T08:00:00Z', '2027-11-08T08:00:00Z'], ['2027-01-15T07:59:59Z', '2027-01-15T08:00:00Z']]) {
      expect(new Date(nextReset(Date.parse(now))).toISOString().replace('.000', '')).toBe(midnight)
    }
  })

  it('reads answers, and says why there is none', () => {
    const reply = (text: string, status = 'completed') => ({ status, steps: [{ type: 'thought' }, { type: 'model_output', content: [{ type: 'text', text }] }] })
    expect(answerIn(reply('{"parts":[]}'), 'm')).toEqual({ parts: [] })
    expect(() => answerIn(reply('{"parts":[', 'incomplete'), 'm')).toThrow(/ran out of room/)
    expect(() => answerIn(reply('Sure! Here'), 'm')).toThrow(/valid JSON/)
    expect(() => answerIn({ status: 'failed', errors: [{ code: 'safety' }] }, 'm')).toThrow(/refused/)
    for (const odd of [null, {}, [], 'x', { status: 'completed', steps: 5 }]) expect(() => answerIn(odd, 'm')).toThrow(AiProblem)
  })
})

it('offers only models that can answer, and suggests the newest plain Flash', async () => {
  const model = (id: string, methods = ['generateContent']) => ({ name: `models/${id}`, displayName: id.toUpperCase(), supportedGenerationMethods: methods })
  const pages = [{ models: [model('gemini-3.5-flash-lite'), model('gemini-3.10-flash'), model('gemini-3.8-flash'), model('gemma-4')], nextPageToken: 'b' },
    { models: [model('gemini-4-hydrogen'), model('gemini-3-flash-image'), model('gemini-embedding-2', ['embedContent'])] }]
  const asked: { url: string; init: RequestInit }[] = []
  const google = gemini(async (url, init) => { asked.push({ url, init }); return Response.json(pages[asked.length - 1]) })
  const models = await google.listModels(KEY, new AbortController().signal)
  expect(models.map(m => m.id)).toEqual(['gemini-3.5-flash-lite', 'gemini-3.10-flash', 'gemini-3.8-flash', 'gemini-4-hydrogen'])
  expect(asked.every(a => a.url.startsWith('https://generativelanguage.googleapis.com/') && !a.url.includes(KEY))).toBe(true) // the key never goes in an address
  expect(suggested(models)).toBe('gemini-3.8-flash')
  expect(standbys(models, 'gemini-3.8-flash').map(m => m.id)).toEqual(['gemini-3.10-flash', 'gemini-3.5-flash-lite'])
  expect(standbys(models, 'gemini-4-hydrogen').map(m => m.id)).toEqual(['gemini-3.8-flash', 'gemini-3.10-flash', 'gemini-3.5-flash-lite'])
  expect(standbys(models, 'gemini-3.5-flash-lite')).toEqual([])
  expect(suggested([{ id: 'gemini-4-x', name: '' }, { id: 'gemini-flash-latest', name: '' }])).toBe('gemini-flash-latest')
})

describe('one request', () => {
  const vault = (works = true): Vault => ({ available: () => works, lock: t => Buffer.from([...t].reverse().join('')), open: d => [...d.toString()].reverse().join('') })
  const file = () => join(mkdtempSync(join(tmpdir(), 'aimix-')), 'ai.json')

  function setUp(answers: unknown[], { agreed = true, check = async (_: unknown): Promise<Result<any>> => ({ ok: true, value: { changes: ['x'], questions: [], cannot: [] } }) } = {}) {
    const sent: string[] = [], models: string[] = [], where = file()
    const provider: AiProvider = { name: 'Fake', hosts: [], keyPage: '', listModels: async () => ['m', 'spare', 'last'].map(id => ({ id, name: id.toUpperCase() })),
      standbys: (all, model) => all.filter(m => m.id !== model),
      propose: async q => { sent.push(q.text); models.push(q.model); const next = answers.shift(); if (next instanceof Error) throw next; return next } }
    const settings = new AiSettings(where, vault())
    settings.setKey(KEY, 'm')
    if (agreed) settings.agree()
    let described = 0
    const logged: string[] = []
    const engine: EngineSide = { say: () => {}, log: text => { logged.push(text) }, check: (_f, _v, p) => check(p), describe: async () => { described++; return { ok: true, value: { song: { parts: ['Bass'] }, schema: {} } } } }
    return { sent, models, logged, where, settings, described: () => described, ai: new Assistant(provider, settings, engine, 1) }
  }

  it('sends nothing before the user has seen and agreed to it', async () => {
    const { ai, sent, settings } = setUp([{}], { agreed: false })
    const first = await ai.propose('song', 1, 'warmer')
    expect(first).toMatchObject({ ok: false, kind: 'consent' })
    expect(!first.ok && first.message).toContain('warmer')
    expect(sent).toEqual([])
    settings.agree()
    expect((await ai.propose('song', 1, 'warmer')).ok).toBe(true)
    expect(!first.ok && first.message.endsWith(sent[0])).toBe(true) // what was shown is what was sent
  })

  it('asks once more when an answer breaks the rules, then gives up', async () => {
    const refuse = async (p: unknown): Promise<Result<any>> => p === 'good' ? { ok: true, value: { changes: [], questions: [], cannot: [] } } : { ok: false, kind: 'proposal', message: 'level_db too high' }
    const mended = setUp(['bad', 'good'], { check: refuse })
    expect((await mended.ai.propose('s', 1, 'x')).ok).toBe(true)
    expect(mended.sent[1]).toContain('level_db too high')
    const never = setUp(['bad', 'bad', 'good'], { check: refuse })
    expect(await never.ai.propose('s', 1, 'x')).toMatchObject({ ok: false, message: expect.stringContaining('twice') })
    expect(never.sent).toHaveLength(2)
    expect(never.ai.take(1)).toBeNull()
  })

  it('tries again once when the provider is overloaded, but never at a limit', async () => {
    const busy = setUp([new AiProblem('busy', 'b'), {}])
    expect((await busy.ai.propose('s', 1, 'x')).ok).toBe(true)
    const limit = setUp([new AiProblem('minute', 'wait', 99), {}])
    expect(await limit.ai.propose('s', 1, 'x')).toEqual({ ok: false, kind: 'minute', message: 'wait', until: 99 })
    expect(limit.sent).toHaveLength(1)
  })

  it('asks another model when the chosen one stays overloaded, and says so', async () => {
    const b = () => new AiProblem('busy', 'overloaded.')
    const saved = setUp([b(), b(), new AiProblem('model', 'not for free'), { a: 1 }])
    const answer = await saved.ai.propose('s', 1, 'x')
    expect(saved.models).toEqual(['m', 'm', 'spare', 'last'])
    expect(answer).toMatchObject({ ok: true, value: { instead: { wanted: 'M', used: 'LAST' } } })
    expect(answer.ok && saved.ai.take(answer.value.id)?.model).toBe('last') // the history names the one that answered
    expect(saved.settings.model).toBe('m') // the user's own choice stays
    const none = setUp([b(), b(), b(), b()])
    expect(await none.ai.propose('s', 1, 'x')).toMatchObject({ ok: false, kind: 'busy', message: 'overloaded. The app also tried SPARE and LAST, without luck.' })
  })

  it('measures a version once, and keeps a suggestion until the next question', async () => {
    const { ai, described } = setUp([{ a: 1 }, { a: 2 }])
    const first = await ai.propose('s', 1, 'x')
    const id = first.ok ? first.value.id : 0
    expect(ai.take(id)).toEqual({ folder: 's', version: 1, request: 'x', proposal: { a: 1 }, provider: 'Fake', model: 'm' })
    expect(ai.take(id)).not.toBeNull()
    await ai.propose('s', 1, 'y')
    expect(ai.take(id)).toBeNull()
    expect(described()).toBe(1)
  })

  it('can be stopped, and never lets a surprise reveal the key', async () => {
    const { ai, logged } = setUp([new Error(`boom ${KEY}`)])
    expect(JSON.stringify(await ai.propose('s', 1, 'x'))).not.toContain(KEY)
    expect(logged.join()).toContain('boom [key]')
    expect(logged.join()).not.toContain(KEY)
    const slow = setUp([new AiProblem('busy', 'b'), {}])
    const asking = slow.ai.propose('s', 1, 'x')
    expect(await slow.ai.propose('s', 1, 'x')).toMatchObject({ kind: 'busy' })
    slow.ai.stop()
    expect(await asking).toMatchObject({ ok: false, kind: 'cancelled' })
    expect(slow.ai.busy).toBe(false)
  })

  it('never writes the key down as plain text', async () => {
    const { where, settings, ai } = setUp([])
    expect(readFileSync(where, 'utf8')).not.toContain(KEY)
    expect(new AiSettings(where, vault()).key).toBe(KEY)
    expect(JSON.stringify(ai.state())).not.toContain(KEY)
    ai.forget()
    expect(settings.key).toBe('')
    expect(readFileSync(where, 'utf8')).toBe('{}')
    const unsafe = file(), kept = new AiSettings(unsafe, vault(false))
    kept.setKey(KEY, 'm')
    expect(kept.key).toBe(KEY)
    expect(kept.remembered).toBe(false)
    expect(new AiSettings(unsafe, vault(false)).key).toBe('')
    expect(await ai.setKey('short')).toMatchObject({ ok: false, kind: 'key' })
  })
})
