// Drives the real app, with the real engine, the way a person would.
import { execFileSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { join, resolve } from 'node:path'
import { _electron, expect, test, type ElectronApplication, type Page } from '@playwright/test'
import { buildSync } from 'esbuild'

const ROOT = resolve(import.meta.dirname, '../../..')
const SONG = join(ROOT, 'recordings/summertime') // not part of the project: only tested where it exists
const APP = process.env.AIMIX_APP // set to test the packaged program instead of the source

const launched: ElectronApplication[] = []
test.afterEach(async () => { for (const app of launched.splice(0)) await app.close().catch(() => {}) })

async function launch(name: string, ai = 'http://127.0.0.1:9', again = false): Promise<{ app: ElectronApplication; page: Page; home: string; out: string; errors: string[] }> {
  const box = resolve(import.meta.dirname, '../dist/e2e-data', name)
  if (!again) rmSync(box, { recursive: true, force: true })
  const home = join(box, 'songs'), out = join(box, 'exported')
  mkdirSync(out, { recursive: true })
  const app = await _electron.launch({
    colorScheme: null, // the app decides, not the test
    ...(APP ? { executablePath: APP, args: [] } : { args: ['.'] }),
    env: { ...process.env as Record<string, string>, AIMIX_USER_DATA: join(box, 'user'), AIMIX_HOME: home, AIMIX_EXPORT_TO: out, AIMIX_AI_HOST: ai }, // tests never reach a real provider
  })
  launched.push(app)
  const page = await app.firstWindow()
  const errors: string[] = []
  page.on('pageerror', e => errors.push(String(e)))
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()) })
  await expect(page.getByText('is ready')).toBeVisible({ timeout: 30_000 })
  return { app, page, home, out, errors }
}

/** What the next file or folder window will answer. */
const choose = (app: ElectronApplication, ...paths: string[]) =>
  app.evaluate(({ dialog }, filePaths) => { dialog.showOpenDialog = async () => ({ canceled: !filePaths.length, filePaths }) }, paths)

async function add(app: ElectronApplication, page: Page, folder: string) {
  await choose(app, ...readdirSync(folder).filter(f => /\.wav$/i.test(f)).map(f => join(folder, f)))
  await page.getByRole('button', { name: 'Choose files' }).click()
  await onTimeline(page)
}
const onTimeline = (page: Page) => expect(page.getByRole('group', { name: 'Timeline' })).toBeVisible({ timeout: 60_000 })
const next = (page: Page) => page.getByRole('button', { name: 'Next: choose the sound' }).click()

function synthetic(name: string, seconds: number): string {
  const folder = resolve(import.meta.dirname, '../dist/e2e-data', `${name} recordings`)
  rmSync(folder, { recursive: true, force: true })
  mkdirSync(folder, { recursive: true })
  const engine = join(ROOT, 'audio-engine')
  execFileSync(join(engine, '.venv/Scripts/python.exe'), ['-c', `
import sys; sys.path.insert(0, 'tests')
import numpy as np, soundfile as sf
from synth import lead, rhythm
n = max(1, round(${seconds} / 8))
sf.write(sys.argv[1] + '/Rhythm Guitar.wav', np.tile(rhythm(), (n, 1)), 48000, subtype='PCM_24')
sf.write(sys.argv[1] + '/Lead Guitar.wav', np.tile(lead(), (n, 1)), 48000, subtype='PCM_24')`, folder], { cwd: engine })
  return folder
}

const position = (page: Page) => page.getByLabel('Position in the song').evaluate(e => Number((e as HTMLInputElement).value))

/** Renders what the player would play, offline, and compares it with a finished file. */
async function playerError(page: Page, tracks: (string | { url: string; offsetS: number; fromS?: number; toS?: number })[], whole: string, from: number, seconds: number) {
  const code = buildSync({ entryPoints: [resolve(import.meta.dirname, '../src/player.ts')], bundle: true, format: 'iife',
                           globalName: 'playerModule', write: false, target: 'es2023' }).outputFiles[0].text
  return page.evaluate(async ({ code, tracks, whole, from, seconds }) => {
    const { Deck } = new Function(`${code}; return playerModule`)() as typeof import('../src/player')
    const render = async (urls: typeof tracks) => {
      const head = new DataView(await (await fetch(typeof urls[0] === 'string' ? urls[0] : urls[0].url, { headers: { range: 'bytes=0-43' } })).arrayBuffer())
      const rate = head.getUint32(24, true)
      const ctx = new OfflineAudioContext(2, Math.round(rate * seconds), rate)
      const deck = new Deck(ctx, urls.map(t => ({ group: null, offsetS: 0, gainDb: 0, ...typeof t === 'string' ? { url: t } : t })))
      const schedule = await deck.prepare(from, () => 1, from + seconds)
      deck.output.connect(ctx.destination)
      deck.start(0, schedule)
      const done = await ctx.startRendering()
      deck.stop()
      return [done.getChannelData(0), done.getChannelData(1)]
    }
    const a = await render(tracks), b = await render([whole])
    let error = 0, peak = 0
    for (let c = 0; c < 2; c++) for (let i = 0; i < a[c].length; i++) {
      error = Math.max(error, Math.abs(a[c][i] - b[c][i])); peak = Math.max(peak, Math.abs(b[c][i]))
    }
    return { error, peak }
  }, { code, tracks, whole, from, seconds })
}

async function checkPlayback(page: Page) {
  await page.getByRole('button', { name: 'Play', exact: true }).click()
  await expect.poll(() => position(page), { timeout: 10_000 }).toBeGreaterThan(0.5)
  const before = { at: await position(page), time: Date.now() }
  await page.getByText('Mix before mastering', { exact: true }).click() // swapping keeps the place
  await page.waitForTimeout(1200)
  const drift = await position(page) - before.at - (Date.now() - before.time) / 1000
  expect(Math.abs(drift)).toBeLessThan(0.25)
  await page.getByText('Original recordings', { exact: true }).click()
  await page.waitForTimeout(600)
  await expect(page.getByRole('button', { name: 'Pause' })).toBeVisible()
  await page.getByRole('button', { name: 'Pause' }).click()
}

test('a whole song, from recordings to export', async () => {
  const source = synthetic('journey', 8)
  const { app, page, home, out, errors } = await launch('journey')
  await add(app, page, source)
  await expect(page.getByLabel('Instrument name')).toHaveCount(2)
  await page.getByLabel('Song name').fill('My: first/song')
  await next(page)
  await page.getByText('Rock', { exact: true }).click()
  await page.getByLabel(/Anything you want/).fill('guitar louder') // unclear: must ask, and must not start
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await expect(page.getByRole('alert')).toContainText('Which one do you mean', { timeout: 30_000 })
  expect(existsSync(home) ? readdirSync(home) : []).toEqual([])
  await page.getByLabel(/Anything you want/).fill('lead guitar a little louder')
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await expect(page.getByRole('heading', { name: 'My first song', exact: true })).toBeVisible({ timeout: 90_000 })
  await checkPlayback(page)

  await page.locator('.listen').getByText('Master', { exact: true }).click()
  await page.getByRole('button', { name: 'Solo Lead Guitar' }).click() // moves from the master to the tracks
  await expect(page.getByRole('radio', { name: 'Mix before mastering' })).toBeChecked()
  await page.getByRole('button', { name: 'Solo Lead Guitar' }).click()

  await page.getByLabel('What should change?').fill('add a tambourine')
  await page.getByRole('button', { name: 'Make version 2' }).click()
  await expect(page.getByRole('alert')).toContainText('did not understand')
  await page.getByLabel('What should change?').fill('less reverb')
  await page.getByRole('button', { name: 'Make version 2' }).click()
  await expect(page.getByRole('button', { name: /Version 2.*less reverb/ })).toBeVisible({ timeout: 60_000 })

  await page.getByRole('button', { name: 'Export' }).click()
  await page.getByRole('checkbox', { name: /Processed tracks/ }).check()
  await page.getByLabel('Bit depth').selectOption('16')
  for (let i = 0; i < 2; i++) {
    await page.getByRole('button', { name: 'Choose where to export' }).click()
    await expect.poll(() => readdirSync(out).filter(f => !f.endsWith('.partial')).length, { timeout: 30_000 }).toBe(i + 1)
  }
  expect(readdirSync(join(out, 'My first song v002')).sort()).toEqual(['Effect returns', 'Master.wav', 'Processed tracks'])
  await expect(page.getByRole('status')).toContainText('My first song v002 (2)')
  await page.getByRole('button', { name: 'Close' }).click()

  await page.getByRole('button', { name: 'Back to songs' }).click()
  await page.getByRole('button', { name: /My first song.*2 versions/ }).click()
  await expect(page.getByText('Version 2', { exact: true }).first()).toBeVisible()
  expect(errors).toEqual([])
  await app.close()
})

test('a folder, more tracks, and names of your own', async () => {
  const source = synthetic('folder', 8), nested = join(source, 'Band'), more = join(source, 'later')
  for (const folder of [nested, more, join(source, '__MACOSX')]) mkdirSync(folder)
  copyFileSync(join(source, 'Lead Guitar.wav'), join(nested, 'Banjo-CU29.wav'))
  copyFileSync(join(source, 'Rhythm Guitar.wav'), join(more, 'Mandolin.wav'))
  writeFileSync(join(source, '__MACOSX', '._Banjo.wav'), 'not audio')
  const { app, page, home, errors } = await launch('folder')

  await choose(app) // closing the window without choosing changes nothing
  await page.getByRole('button', { name: 'Choose a folder' }).click()
  await expect(page.getByRole('button', { name: 'Choose a folder' })).toBeVisible()
  await choose(app, join(source, '__MACOSX'))
  await page.getByRole('button', { name: 'Choose a folder' }).click()
  await expect(page.getByRole('alert')).toContainText('no WAV, FLAC or AIFF')

  await choose(app, nested)
  await page.getByRole('button', { name: 'Choose a folder' }).click()
  const names = page.getByLabel('Instrument name')
  await expect(names).toHaveCount(1, { timeout: 30_000 })
  await expect(page.getByText('one recording so far')).toBeVisible()
  await names.fill('Grandad’s five-string')
  await next(page)
  await page.getByText('Jazz', { exact: true }).click()
  await page.getByLabel(/Anything you want/).fill('banjo a little louder')
  await page.getByRole('button', { name: 'Back to the timeline' }).click()

  await choose(app, join(nested, 'Banjo-CU29.wav')) // already here
  await page.getByRole('button', { name: 'Add files' }).click()
  await expect(page.getByRole('alert').last()).toContainText('already in this song')
  await choose(app, more)
  await page.getByRole('button', { name: 'Add a folder' }).click()
  await expect(names).toHaveCount(2, { timeout: 30_000 })
  await expect(names.first()).toHaveValue('Grandad’s five-string')

  const kinds = page.getByLabel(/^What .* is$/)
  expect(await kinds.last().locator('option').count()).toBeGreaterThan(30)
  await kinds.last().selectOption({ label: 'Ukulele' }) // an untouched name follows the instrument
  await expect(names.last()).toHaveValue('Ukulele')
  await kinds.last().selectOption({ label: 'Something else, name it yourself' })
  await page.keyboard.type('Hurdy gurdy')
  await expect(names.last()).toHaveValue('Hurdy gurdy')
  await page.getByRole('button', { name: 'Remove track' }).click()
  await expect(names).toHaveCount(1)
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(names.last()).toHaveValue('Hurdy gurdy') // with the name and kind it had
  await choose(app, join(source, 'Lead Guitar.wav'))
  await page.getByRole('button', { name: 'Add files' }).click()
  await expect(names).toHaveCount(3, { timeout: 30_000 })
  await names.last().click()
  await page.getByRole('button', { name: 'Remove track' }).click()
  await page.getByRole('button', { name: 'Back to songs' }).click() // asks first, because nothing is saved yet
  await page.getByRole('button', { name: 'Stay here' }).click()
  await next(page)
  await expect(page.getByRole('radio', { name: /Jazz/ })).toBeChecked()
  await expect(page.getByLabel(/Anything you want/)).toHaveValue('banjo a little louder')
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await expect(page.getByRole('button', { name: 'Solo Grandad’s five-string' })).toBeVisible({ timeout: 90_000 })
  await expect(page.getByRole('button', { name: 'Solo Hurdy gurdy' })).toBeVisible()
  const brief = JSON.parse(readFileSync(join(home, 'Band', 'v001', 'brief.json'), 'utf8'))
  expect(brief.parts.map((p: { role: string }) => p.role)).toEqual(['banjo', 'other'])
  expect(brief.parts[0].adjust.level_db).toBeGreaterThan(0)
  expect(errors).toEqual([])
})

test('a short part, placed on the timeline', async () => {
  const source = synthetic('timeline', 16)
  execFileSync(join(ROOT, 'audio-engine/.venv/Scripts/python.exe'), ['-c', `
import sys; sys.path.insert(0, 'tests')
import soundfile as sf
from synth import lead
sf.write(sys.argv[1] + '/Banjo.flac', lead(2, seed=9, start_s=0), 48000, subtype='PCM_24')`, source], { cwd: join(ROOT, 'audio-engine') })
  const { app, page, home, errors } = await launch('timeline')
  const shot = (name: string) => page.screenshot({ path: resolve(import.meta.dirname, `../dist/shots/timeline-${name}.png`), fullPage: true })
  await choose(app, source)
  await page.getByRole('button', { name: 'Choose a folder' }).click()
  await expect(page.getByText('Banjo is shorter than the song.')).toBeVisible({ timeout: 30_000 }) // the timeline is the first thing there
  const clips = page.getByRole('button', { name: /^Banjo, clip/ }), starts = page.getByLabel('Starts at')
  const drag = async (from: { x: number; y: number }, by: number) => {
    await page.mouse.move(from.x, from.y); await page.mouse.down()
    await page.mouse.move(from.x + by / 2, from.y); await page.mouse.move(from.x + by, from.y, { steps: 4 }); await page.mouse.up()
  }
  const box = async (n = 0) => { await clips.nth(n).scrollIntoViewIfNeeded(); return (await clips.nth(n).boundingBox())! }
  let at = await box()
  await drag({ x: at.x + at.width / 2, y: at.y + 20 }, 200)
  const perSecond = at.width / 2
  await expect.poll(async () => Number((await starts.inputValue()).split(':')[1])).toBeGreaterThan(200 / perSecond - 0.5)
  await expect(page.getByText('Banjo is shorter than the song.')).toBeHidden() // it has a place now
  at = await box()
  await drag({ x: at.x + at.width - 3, y: at.y + 20 }, -perSecond / 2) // trims the end
  await expect.poll(async () => Number((await page.getByLabel('to', { exact: true }).inputValue()).split(':')[1])).toBeLessThan(1.7)
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(page.getByLabel('to', { exact: true })).toHaveValue('0:02.000')
  await starts.fill('0:05.25')
  await starts.press('Enter')
  await expect(clips).toHaveAccessibleName('Banjo, clip 1 of 1, from 0:05.25 to 0:07.25')
  await page.getByRole('button', { name: 'Duplicate' }).click()
  await expect(clips).toHaveCount(2)
  await starts.fill('10')
  await starts.press('Enter')
  await clips.first().press('Enter') // chooses it
  await clips.first().press('ArrowRight')
  await expect(clips.first()).toHaveAccessibleName(/from 0:05.26/)
  await page.keyboard.press('Control+z')
  const ruler = (await page.locator('.ruler').boundingBox())!
  await page.mouse.click(ruler.x + 272 + 6 * perSecond, ruler.y + 10) // the playhead goes inside the first clip
  await clips.first().press('s')
  await expect(clips).toHaveCount(3)
  await clips.nth(1).press('Enter')
  await clips.nth(1).press('Delete')
  await expect(clips).toHaveCount(2)
  await shot('setup')
  await page.getByRole('button', { name: 'Play', exact: true }).click() // a FLAC, which gets a copy to play
  const clock = page.getByLabel('Playhead')
  await expect.poll(async () => Number((await clock.textContent())!.split(':')[1]), { timeout: 10_000 }).toBeGreaterThan(6.5)
  await page.keyboard.press('Space')
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeVisible()
  await page.getByLabel('Zoom').fill('0.6')
  await shot('zoomed')
  await page.getByLabel('Zoom').fill('0')

  await page.getByLabel('Song name').fill('Placed')
  await next(page)
  await page.getByRole('button', { name: 'Back to the timeline' }).click() // nothing is lost on the way there and back
  await expect(clips).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Undo' })).toBeEnabled()
  await next(page)
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await expect(page.getByRole('button', { name: 'Solo Banjo' })).toBeVisible({ timeout: 90_000 })
  const brief = (v: string) => JSON.parse(readFileSync(join(home, 'Placed', v, 'brief.json'), 'utf8')).parts
    .flatMap((p: { mics: { name: string; clips: { at_s: number; from_s: number; to_s: number }[] | null }[] }) => p.mics)
  const banjo = brief('v001').find((m: { name: string }) => m.name === 'Banjo').clips
  expect(banjo).toHaveLength(2)
  expect(banjo[0]).toMatchObject({ at_s: 5.25, from_s: 0 })
  expect(banjo[1]).toMatchObject({ at_s: 10, from_s: 0, to_s: 2 })
  expect(brief('v001').filter((m: { clips: unknown }) => m.clips === null)).toHaveLength(2)

  // What the timeline plays is what the engine makes: same place, same cuts.
  const project = join(home, 'Placed'), track = JSON.parse(readFileSync(join(project, 'v001/version.json'), 'utf8')).tracks.find((t: { part: string }) => t.part === 'Banjo')
  const { url, copy } = await page.evaluate(async ({ project, listen }) => {
    const opened = await window.api.openProject(project), preview = await window.api.previewUrls([`${project}\\Originals\\Banjo.flac`])
    const other = await window.api.previewUrls([`${project}\\v001\\Master.wav`])
    if (!opened.ok || !preview.ok || other.ok) throw new Error('previews')
    return { url: preview.value[0], copy: `media://project/${opened.value.key}/${listen.split('/').map(encodeURIComponent).join('/')}` }
  }, { project, listen: track.listen })
  const { error, peak } = await playerError(page, banjo.map((c: { at_s: number; from_s: number; to_s: number }) => ({ url, offsetS: c.at_s, fromS: c.from_s, toS: c.to_s })), copy, 4.5, 7)
  expect(peak).toBeGreaterThan(0.1)
  expect(error).toBeLessThan(0.02) // only the last samples of each five-millisecond fade may differ

  await page.getByRole('button', { name: 'Edit the timeline' }).click()
  await expect(clips).toHaveCount(2, { timeout: 15_000 })
  const make = page.getByRole('button', { name: 'Make version 2' })
  await expect(make).toBeDisabled()
  await clips.last().press('Enter')
  await starts.fill('0:12.5')
  await starts.press('Enter')
  await shot('results')
  await make.click()
  await expect(page.getByRole('button', { name: /Version 2.*Timeline: changed Banjo/ })).toBeVisible({ timeout: 60_000 })
  expect(brief('v002').find((m: { name: string }) => m.name === 'Banjo').clips[1].at_s).toBe(12.5)
  expect(brief('v001').find((m: { name: string }) => m.name === 'Banjo').clips[1].at_s).toBe(10)
  expect(errors).toEqual([])
  await app.close()
  expect(existsSync(resolve(home, '../user/preview'))).toBe(false) // the temporary copies are gone
})

test('parts where the DAW had them, tracks that share, and dark mode', async () => {
  const source = synthetic('daw', 24)
  execFileSync(join(ROOT, 'audio-engine/.venv/Scripts/python.exe'), ['-c', `
import sys; sys.path.insert(0, 'tests')
import pathlib, soundfile as sf
from synth import lead
from test_arrange import stamp
folder = pathlib.Path(sys.argv[1])
for name, seed in (('Banjo', 3), ('Mandolin', 4)): sf.write(folder / f'{name}.wav', lead(3, seed=seed, start_s=0), 48000, subtype='PCM_24')
for name, at in (('Rhythm Guitar', 60), ('Lead Guitar', 60), ('Banjo', 66.5), ('Mandolin', 74)): stamp(folder / f'{name}.wav', round(at * 48000))`, source], { cwd: join(ROOT, 'audio-engine') })
  const { app, page, home, errors } = await launch('daw')
  const shot = (name: string) => page.screenshot({ path: resolve(import.meta.dirname, `../dist/shots/${name}.png`) })
  const startsDark = await page.evaluate(() => matchMedia('(prefers-color-scheme: dark)').matches)
  await page.getByRole('button', { name: startsDark ? 'Use light mode' : 'Use dark mode' }).click()
  await expect(page.getByRole('button', { name: startsDark ? 'Use dark mode' : 'Use light mode' })).toBeVisible()
  expect(JSON.parse(readFileSync(resolve(home, '../user/look.json'), 'utf8'))).toEqual({ dark: !startsDark }) // remembered
  const dark = async (wanted: boolean) => { await page.evaluate(d => window.api.setDark(d), wanted); await expect.poll(() => page.evaluate(() => matchMedia('(prefers-color-scheme: dark)').matches)).toBe(wanted) }
  await dark(true)
  await shot('dark home')
  await choose(app, source)
  await page.getByRole('button', { name: 'Choose a folder' }).click()
  await expect(page.getByText('Your DAW stored where 2 recordings belong')).toBeVisible({ timeout: 30_000 })
  const banjo = page.getByRole('button', { name: /^Banjo, clip/ }), mandolin = page.getByRole('button', { name: /^Mandolin, clip/ })
  await expect(banjo).toHaveAccessibleName(/from 0:06.50 to 0:09.50/)
  await expect(mandolin).toHaveAccessibleName(/from 0:14.00 to 0:17.00/)
  await page.getByRole('button', { name: 'Put everything at the start' }).click()
  await expect(mandolin).toHaveAccessibleName(/from 0:00.00/)
  await page.getByRole('button', { name: 'Undo' }).click()

  // The mandolin's clip goes onto the banjo's track, as in any DAW.
  const from = (await mandolin.boundingBox())!, to = (await banjo.boundingBox())!
  await page.mouse.move(from.x + 30, from.y + 40); await page.mouse.down()
  await page.mouse.move(from.x + 32, from.y + 30); await page.mouse.move(from.x + 30, to.y + 40, { steps: 5 }); await page.mouse.up()
  await expect(banjo).toHaveCount(2)
  await expect(mandolin).toHaveCount(0)
  await expect(banjo.last()).toHaveAccessibleName(/from 0:14.00 to 0:17.00/)
  await banjo.last().press('Control+c')
  await page.keyboard.press('Home')
  await page.keyboard.press('Control+v')
  await expect(banjo).toHaveCount(3)
  await expect(banjo.first()).toHaveAccessibleName(/from 0:00.00 to 0:03.00/)
  await page.keyboard.press('Control+z')
  await expect(banjo).toHaveCount(2)
  // A box drawn over empty space selects what it touches.
  const lane = (await banjo.first().boundingBox())!
  await page.mouse.move(lane.x - 25, lane.y + 60); await page.mouse.down(); await page.mouse.move(from.x + 40, lane.y + 30, { steps: 6 })
  await shot('dark selecting'); await page.mouse.up()
  await expect(page.locator('.clip[aria-pressed=true]')).toHaveCount(2)
  await page.getByRole('button', { name: 'Solo Banjo' }).click()
  await page.getByRole('button', { name: 'Mute Lead Guitar' }).click()
  await shot('dark timeline')
  await dark(false)
  await banjo.first().press('Enter')
  await shot('light timeline')
  await dark(true)

  await page.getByLabel('Song name').fill('Shared')
  await next(page)
  await expect(page.getByText('3 instruments from 4 recordings, ready to mix. 1 empty track will be left out.')).toBeVisible()
  await shot('dark sound')
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await expect(page.getByRole('button', { name: 'Edit the timeline' })).toBeEnabled({ timeout: 90_000 })
  await page.screenshot({ path: resolve(import.meta.dirname, '../dist/shots/dark results.png'), fullPage: true })
  const parts = JSON.parse(readFileSync(join(home, 'Shared/v001/brief.json'), 'utf8')).parts
  expect(parts.map((p: { name: string }) => p.name).sort()).toEqual(['Banjo', 'Lead Guitar', 'Rhythm Guitar'])
  const clips = parts.find((p: { name: string }) => p.name === 'Banjo').mics[0].clips
  expect(clips).toMatchObject([{ at_s: 6.5, source: null }, { at_s: 14, source: { file: 'Mandolin.wav' } }])

  await page.getByRole('button', { name: 'Edit the timeline' }).click()
  await expect(banjo).toHaveCount(2, { timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'Make version 2' })).toBeDisabled()
  await banjo.first().press('Enter')
  await page.keyboard.press('Delete')
  await page.getByRole('button', { name: 'Make version 2' }).click()
  await expect(page.getByRole('button', { name: /Version 2.*Timeline: changed Banjo/ })).toBeVisible({ timeout: 60_000 })
  expect(errors).toEqual([])
})

test('a metronome to listen along with', async () => {
  const { app, page, errors } = await launch('metronome')
  await choose(app, synthetic('metronome', 40))
  await page.getByRole('button', { name: 'Choose a folder' }).click()
  await onTimeline(page)

  // Where the clicks fall, and which ones start a bar, rendered without the sound card.
  const code = buildSync({ entryPoints: [resolve(import.meta.dirname, '../src/player.ts')], bundle: true, format: 'iife',
                           globalName: 'playerModule', write: false, target: 'es2023' }).outputFiles[0].text
  const heard = await page.evaluate(async code => {
    const { Deck } = new Function(`${code}; return playerModule`)() as typeof import('../src/player')
    const ctx = new OfflineAudioContext(1, 48000 * 3, 48000), deck = new Deck(ctx, [])
    const schedule = await deck.prepare(1.3, () => 1)
    deck.output.connect(ctx.destination)
    deck.start(0, schedule)
    deck.setClick({ every: 0.5, bar: 4 }, 0.5)
    const sound = (await ctx.startRendering()).getChannelData(0), found: { at: number; peak: number }[] = []
    deck.stop()
    for (let i = 0; i < sound.length; i++) {
      if (Math.abs(sound[i]) > 1e-3 && (!found.length || i / 48000 - found.at(-1)!.at > 0.1)) found.push({ at: i / 48000, peak: 0 })
      if (found.length) found.at(-1)!.peak = Math.max(found.at(-1)!.peak, Math.abs(sound[i]))
    }
    return found
  }, code)
  expect(heard.map(h => Math.round((h.at + 1.3) * 1000) / 1000)).toEqual([1.5, 2, 2.5, 3, 3.5, 4])
  expect(heard.map(h => h.peak > 0.35)).toEqual([false, true, false, false, false, true])
  expect(Math.max(...heard.map(h => h.peak))).toBeLessThan(0.5)

  // What the real player asks the sound card for.
  await page.evaluate(() => {
    const log: number[] = (window as never as { clicks: number[] }).clicks = [], start = AudioBufferSourceNode.prototype.start
    AudioBufferSourceNode.prototype.start = function (when = 0, ...rest) { if (this.buffer!.duration < 0.06) log.push(when); return start.call(this, when, ...rest) }
  })
  const clicks = () => page.evaluate(() => (window as never as { clicks: number[] }).clicks)
  const forget = () => page.evaluate(() => { (window as never as { clicks: number[] }).clicks.length = 0 })
  const gap = async () => { const all = await clicks(); return all.length > 2 ? Math.round((all.at(-1)! - all.at(-2)!) * 1000) / 1000 : 0 }
  const button = page.getByRole('button', { name: 'Metronome' }), tempo = page.getByLabel('Tempo')
  await tempo.fill('100'); await tempo.press('Enter')
  await expect(button).toHaveAttribute('aria-pressed', 'false')
  await page.getByRole('button', { name: 'Play', exact: true }).click()
  await expect.poll(async () => page.getByLabel('Playhead').textContent(), { timeout: 10_000 }).not.toBe('0:00.00')
  expect(await clicks()).toEqual([]) // silent until it is asked for
  await button.click()
  await expect(button).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByText('It is never in your mix.')).toBeVisible()
  await expect.poll(gap).toBe(0.6)
  await page.screenshot({ path: resolve(import.meta.dirname, '../dist/shots/metronome.png') })
  await forget()
  await tempo.fill('200'); await tempo.press('Enter') // while it plays
  await expect.poll(gap).toBe(0.3)
  await page.keyboard.press('c')
  await expect(button).toHaveAttribute('aria-pressed', 'false')
  await forget()
  await page.waitForTimeout(700)
  expect(await clicks()).toEqual([])
  await page.keyboard.press('Space')
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeVisible()
  expect(errors).toEqual([])
})

test('files dropped on the timeline, a small window, and a look that is remembered', async () => {
  const source = synthetic('dropped', 40)
  const first = await launch('dropped')
  await first.page.evaluate(() => window.api.setDark(true))
  await first.app.close()
  const { app, page, errors } = await launch('dropped', undefined, true)
  expect(await page.evaluate(() => matchMedia('(prefers-color-scheme: dark)').matches)).toBe(true)
  const drop = async (...files: string[]) => {
    await page.evaluate(() => { const box = document.createElement('input'); box.type = 'file'; box.multiple = true; box.id = 'dropped'; box.hidden = true; document.body.append(box) })
    await page.locator('#dropped').setInputFiles(files.map(f => join(source, f)))
    await page.evaluate(() => {
      const box = document.querySelector<HTMLInputElement>('#dropped')!, data = new DataTransfer()
      for (const file of box.files!) data.items.add(file)
      box.remove()
      window.dispatchEvent(new DragEvent('drop', { dataTransfer: data, cancelable: true }))
    })
  }
  const names = page.getByLabel('Instrument name')
  await drop('Rhythm Guitar.wav')
  await onTimeline(page)
  await expect(names).toHaveCount(1)
  await drop('Lead Guitar.wav')
  await expect(names).toHaveCount(2, { timeout: 30_000 })

  await app.evaluate(async ({ BrowserWindow }) => { // the timeline survives any size on the way to the smallest
    for (let step = 20; step >= 0; step--) {
      BrowserWindow.getAllWindows()[0].setSize(860 + step * 25, 620 + step * 13)
      await new Promise(done => setTimeout(done, 60))
    }
  })
  await expect.poll(() => page.evaluate(() => innerWidth)).toBeLessThan(900)
  const fits = await page.evaluate(() => ({ wide: document.documentElement.scrollWidth - innerWidth, tall: document.documentElement.scrollHeight - innerHeight,
    lanes: document.querySelector('.lanes')!.clientHeight }))
  expect(fits.wide).toBeLessThanOrEqual(0)
  expect(fits.tall).toBeLessThanOrEqual(0)
  const clip = page.getByRole('button', { name: /^Lead Guitar, clip/ })
  await clip.click()
  await page.screenshot({ path: resolve(import.meta.dirname, '../dist/shots/small timeline.png') })
  expect(fits.lanes).toBeGreaterThan(200)

  // Held at the edge, a clip takes the view along with it.
  await page.getByLabel('Zoom').fill('0.5')
  const lanes = page.locator('.lanes'), scrolled = () => lanes.evaluate(e => e.scrollLeft)
  await lanes.evaluate(e => { e.scrollLeft = 0 })
  const box = (await lanes.boundingBox())!, row = (await clip.boundingBox())!
  await page.mouse.move(box.x + 400, row.y + 40); await page.mouse.down()
  await page.mouse.move(box.x + 430, row.y + 40); await page.mouse.move(box.x + box.width - 20, row.y + 40, { steps: 4 })
  await expect.poll(scrolled, { timeout: 5000 }).toBeGreaterThan(300)
  await page.mouse.up()
  await expect(clip).not.toHaveAccessibleName(/from 0:00.00/)
  expect(errors).toEqual([])
})

const OWN = process.env.AIMIX_SONG // any folder of recordings on this computer: reads, stops, reads again and mixes it
test('a song of your own', async () => {
  test.skip(!OWN, 'set AIMIX_SONG to a folder of recordings')
  const shots = resolve(import.meta.dirname, '../dist/shots')
  mkdirSync(shots, { recursive: true })
  const { app, page, errors } = await launch('own')
  await page.screenshot({ path: join(shots, 'own 1 home.png') })
  await choose(app, OWN!)
  await page.getByRole('button', { name: 'Choose a folder' }).click()
  const bar = page.getByRole('progressbar', { name: 'Reading' })
  await expect.poll(() => bar.evaluate(e => (e as HTMLProgressElement).value)).toBeGreaterThan(0)
  await page.screenshot({ path: join(shots, 'own 2 reading.png') })
  await page.getByRole('button', { name: 'Stop' }).click()
  const again = page.getByRole('button', { name: 'Choose a folder' })
  await expect(again).toBeVisible({ timeout: 10_000 })
  const started = Date.now()
  await again.click()
  await onTimeline(page)
  console.log(`read in ${((Date.now() - started) / 1000).toFixed(1)} s`)
  await page.evaluate(() => window.api.setDark(true))
  await page.getByRole('button', { name: /clip 1/ }).first().click()
  await page.screenshot({ path: join(shots, 'own 3 timeline.png') })
  await next(page)
  const mixing = Date.now()
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await expect(page.getByText(/Deciding how to mix \(/)).toBeVisible({ timeout: 60_000 })
  await page.screenshot({ path: join(shots, 'own 4 mixing.png') })
  await expect(page.getByRole('button', { name: /^Solo / }).first()).toBeVisible({ timeout: 110_000 })
  console.log(`mixed in ${((Date.now() - mixing) / 1000).toFixed(1)} s`)
  await page.screenshot({ path: join(shots, 'own 5 results.png'), fullPage: true })
  expect(errors).toEqual([])
})

test('stopping leaves nothing behind, and closing the app ends the engine', async () => {
  const source = synthetic('stop', 120)
  const { app, page, home } = await launch('stop')
  await add(app, page, source)
  await next(page)
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await expect(page.getByText('Deciding how to mix')).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByRole('alert')).toContainText('Nothing was saved', { timeout: 15_000 })
  expect(readdirSync(home)).toEqual([])
  const main = await app.evaluate(() => process.pid)
  const engines = () => execFileSync('powershell', ['-NoProfile', '-Command',
    `@(Get-CimInstance Win32_Process -Filter "ParentProcessId=${main}" | Where-Object { $_.Name -match 'python|aimix' }).ProcessId -join ','`])
    .toString().trim()
  const running = engines()
  expect(running).not.toBe('')
  await page.getByRole('button', { name: 'Mix and master' }).click() // close in the middle of a job
  await expect(page.getByText('Deciding how to mix')).toBeVisible({ timeout: 30_000 })
  await app.close()
  await expect.poll(() => execFileSync('powershell', ['-NoProfile', '-Command',
    `@(Get-Process -Id ${running} -ErrorAction SilentlyContinue).Count; exit 0`]).toString().trim(), { timeout: 10_000 }).toBe('0')
})

test('the real multitrack', async () => {
  test.skip(!existsSync(SONG), 'the Summertime multitrack is not on this computer')
  const shots = resolve(import.meta.dirname, '../dist/shots')
  mkdirSync(shots, { recursive: true })
  const { app, page, home, errors } = await launch('summertime')
  await page.screenshot({ path: join(shots, '1 home.png') })
  await add(app, page, SONG)
  await page.screenshot({ path: join(shots, '2 timeline.png') })
  await next(page)
  await page.screenshot({ path: join(shots, '2b sound.png'), fullPage: true })
  await page.getByText('Jazz', { exact: true }).click()
  await page.getByRole('button', { name: 'Mix and master' }).click()
  await page.waitForTimeout(3000)
  await page.screenshot({ path: join(shots, '3 working.png') })
  await expect(page.getByRole('heading', { name: 'Summertime', exact: true })).toBeVisible({ timeout: 90_000 })
  await expect(page.getByRole('button', { name: 'Solo Saxophone' })).toBeVisible()
  await page.getByLabel('Position in the song').fill('12')
  await checkPlayback(page)
  await page.screenshot({ path: join(shots, '4 results.png'), fullPage: true })

  const versions = JSON.parse(readFileSync(join(home, 'Summertime', 'v001', 'version.json'), 'utf8'))
  const key = await page.evaluate(async folder => { const r = await window.api.openProject(folder); return r.ok ? r.value.key : '' }, join(home, 'Summertime'))
  const url = (f: string) => `media://project/${key}/v001/${f.split('/').map(encodeURIComponent).join('/')}`
  const { error, peak } = await playerError(page, [...versions.tracks.map((t: { file: string }) => t.file), ...versions.returns].map(url),
    url('Mix (unmastered).wav'), 3.21, 9)
  expect(peak).toBeGreaterThan(0.05)
  expect(error).toBeLessThan(1e-6)

  await page.getByText('What was done, and why').click()
  await page.getByRole('button', { name: 'Export' }).click()
  await page.screenshot({ path: join(shots, '5 export.png') })
  await page.getByRole('button', { name: 'Close' }).click()
  await page.screenshot({ path: join(shots, '6 details.png'), fullPage: true })
  expect(errors).toEqual([])
  await app.close()
})

/** Stands in for Google, on this computer. Each answer is [status, body]; a plain object is a finished proposal. */
async function standIn() {
  const asked: { key: string; body: any }[] = [], answers: ([number, unknown] | object)[] = []
  const server = createServer((request, response) => {
    let text = ''
    request.on('data', d => { text += d }).on('end', () => {
      const key = String(request.headers['x-goog-api-key'])
      let reply: [number, unknown]
      if (key !== KEY) reply = [400, [{ error: { code: 400, status: 'INVALID_ARGUMENT', message: 'API key not valid.', details: [{ reason: 'API_KEY_INVALID' }] } }]]
      else if (request.url!.startsWith('/v1beta/models')) {
        reply = [200, { models: ['gemini-3.8-flash', 'gemini-3.5-flash-lite'].map(id => ({ name: `models/${id}`, displayName: id, supportedGenerationMethods: ['generateContent'] })) }]
      } else {
        asked.push({ key, body: JSON.parse(text) })
        const next = answers.shift() ?? [500, {}]
        reply = Array.isArray(next) ? next as [number, unknown]
          : [200, { status: 'completed', steps: [{ type: 'model_output', content: [{ type: 'text', text: JSON.stringify(next) }] }] }]
      }
      response.writeHead(reply[0], { 'content-type': 'application/json' }).end(JSON.stringify(reply[1]))
    })
  })
  await new Promise<void>(ready => server.listen(0, '127.0.0.1', ready))
  return { asked, answers, server, host: `http://127.0.0.1:${(server.address() as { port: number }).port}` }
}
const KEY = 'AQ.pretend-key-for-the-stand-in-0123456789'

test('asking an AI, with a free key that runs out', async () => {
  const google = await standIn()
  const source = synthetic('assisted', 8)
  const { app, page, home, errors } = await launch('assisted', google.host)
  const shot = (name: string) => page.screenshot({ path: resolve(import.meta.dirname, `../dist/shots/ai-${name}.png`) })
  await add(app, page, source)
  await page.getByLabel('Song name').fill('Private Song Title')
  await next(page)

  await page.getByRole('radio', { name: /Gemini/ }).click() // no key yet, so this asks for one
  await page.getByLabel('Your Gemini key').fill('AQ.a-key-that-google-does-not-know')
  await page.getByRole('button', { name: 'Save key' }).click()
  await expect(page.getByRole('alert')).toContainText('did not accept this key')
  await page.getByLabel('Your Gemini key').fill(KEY)
  await page.getByRole('button', { name: 'Save key' }).click()
  await expect(page.getByRole('status')).toContainText('ready to use')
  await expect(page.getByLabel('Model')).toHaveValue('gemini-3.8-flash')
  await shot('settings')
  await page.getByRole('button', { name: 'Close' }).click()
  await page.getByLabel(/Anything you want/).fill('warm, with a punchy rhythm guitar')
  await page.getByRole('button', { name: 'Mix, then ask Gemini' }).click()

  await expect(page.getByRole('heading', { name: 'This is what Gemini will get' })).toBeVisible({ timeout: 90_000 })
  const shown = await page.getByLabel('Text that will be sent').textContent()
  expect(google.asked).toHaveLength(0)
  await shot('consent')
  google.answers.push({ parts: [{ name: 'Rhythm Guitar', adjust: { attack_ms: 45, warmth_db: 1.5 },
    filters: [{ op: 'bell', freq_hz: 900, gain_db: 1.5, reason: 'Pick attack' }] }], cannot: ['Record a new guitar.'] })
  await page.getByRole('button', { name: 'Send to Gemini' }).click()
  await expect(page.getByText('Rhythm Guitar: warmer by 1.5 dB')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText('Record a new guitar.')).toBeVisible()
  await shot('suggestion')
  const { body } = google.asked[0]
  expect(shown).toBe(`${body.system_instruction}\n\n${body.input}`)
  expect(body.store).toBe(false)
  for (const secret of ['Private Song', '.wav', 'assisted recordings', home]) expect(JSON.stringify(body)).not.toContain(secret)
  expect(readdirSync(join(home, 'Private Song Title')).filter(f => /^v/.test(f))).toEqual(['v001']) // nothing is mixed before a yes
  await page.getByRole('button', { name: 'Make version 2' }).click()
  await expect(page.getByRole('button', { name: /Version 2.*Suggested by Gemini/ })).toBeVisible({ timeout: 60_000 })

  const ask = async (...answers: ([number, unknown] | object)[]) => {
    google.answers.push(...answers)
    await page.getByLabel('What should change?').fill('less harsh')
    await page.getByRole('button', { name: 'Ask Gemini' }).click()
  }
  const alert = page.getByRole('alert')
  await ask([429, { error: { code: 429, status: 'RESOURCE_EXHAUSTED', message: 'x', details: [{ violations: [{ quotaId: 'RequestsPerMinute' }] }, { retryDelay: '5s' }] } }])
  await expect(alert).toContainText('in one minute')
  await expect(page.getByRole('button', { name: /Ask again in \d s/ })).toBeDisabled()
  await shot('minute')
  await expect(page.getByRole('button', { name: 'Ask Gemini' })).toBeEnabled({ timeout: 8000 }) // by itself, when the wait is over
  await ask([429, { error: { code: 'quota_exceeded', message: 'x' } }])
  await expect(alert).toContainText('all the requests Google allows this key today')
  await shot('day')
  await ask([400, { error: { code: 'invalid_request', message: 'The input token count (9) exceeds the maximum number of tokens allowed (8).' } }])
  await expect(alert).toContainText('too long')
  const hostile = { parts: [{ name: 'Rhythm Guitar', adjust: { level_db: 400 }, file: 'C:/x' }] }
  await ask(hostile, hostile)
  await expect(alert).toContainText('broke the safety rules')
  const overloaded: [number, unknown] = [503, { error: { code: 'service_unavailable', message: 'x' } }]
  await ask(overloaded, overloaded, { parts: [{ name: 'Lead Guitar', adjust: { harsh_db: -2 } }] })
  await expect(page.getByText('gemini-3.8-flash was overloaded, so gemini-3.5-flash-lite answered this time.')).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Do not use this' }).click()
  await ask(overloaded, overloaded, overloaded)
  await expect(alert).toContainText('The app also tried gemini-3.5-flash-lite', { timeout: 15_000 })
  await shot('busy')
  await ask({ questions: ['Which part sounds harsh?'] })
  await expect(page.getByText('Which part sounds harsh?')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Make version 3' })).toBeHidden()

  await ask([429, { error: { code: 'quota_exceeded', message: 'x' } }])
  await page.getByRole('button', { name: 'Use Automatic' }).click() // still works with the key used up
  await page.getByLabel('What should change?').fill('less reverb')
  await page.getByRole('button', { name: 'Make version 3' }).click()
  await expect(page.getByRole('button', { name: /Version 3.*less reverb/ })).toBeVisible({ timeout: 60_000 })

  const box = resolve(home, '..')
  await app.close()
  for (const file of readdirSync(box, { recursive: true, withFileTypes: true })) {
    if (file.isFile()) expect(readFileSync(join(file.parentPath, file.name)).includes(KEY), file.name).toBe(false)
  }
  expect(readFileSync(join(box, 'user/ai.json'), 'utf8')).toContain('"key"')
  expect(errors).toEqual([])
  google.server.close()
})
