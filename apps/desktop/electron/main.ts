import { createHash } from 'node:crypto'
import { appendFileSync, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import { app, BrowserWindow, dialog, ipcMain, Menu, nativeTheme, protocol, safeStorage, screen, session, shell } from 'electron'
import type { AiSuggestion, Api, EngineInfo, OpenProject, Progress, Result, Suggestion, Version } from '../src/types'
import { Assistant } from './ai/assistant'
import { gemini } from './ai/gemini'
import { AiSettings } from './ai/settings'
import { Engine } from './engine'
import { serveMedia } from './media'
import { newFolder, RecentProjects } from './projects'
import { AUDIO, findRecordings } from './recordings'

// Tests point these somewhere temporary.
if (process.env.AIMIX_USER_DATA) app.setPath('userData', process.env.AIMIX_USER_DATA)
// Not in Documents: Windows often keeps that inside OneDrive, which would upload the recordings.
const home = process.env.AIMIX_HOME ?? join(app.getPath('home'), 'AI Sound Engineering')
const logFile = join(app.getPath('userData'), 'engine.log')

protocol.registerSchemesAsPrivileged([{ scheme: 'media', privileges: { standard: true, supportFetchAPI: true, corsEnabled: true, stream: true } }])
if (!app.requestSingleInstanceLock()) app.quit()

function log(text: string): void {
  try {
    mkdirSync(app.getPath('userData'), { recursive: true })
    if (existsSync(logFile) && statSync(logFile).size > 1_000_000) renameSync(logFile, logFile + '.old')
    appendFileSync(logFile, text)
  } catch { /* logging must never stop the app */ }
}

const packaged = join(process.resourcesPath, 'engine', 'aimix.exe')
const source = join(__dirname, '../../../../audio-engine/.venv/Scripts/python.exe')
const cache = join(app.getPath('userData'), 'engine-cache') // compiled code, so later starts are quick
const engine = app.isPackaged ? new Engine(packaged, ['serve'], log, cache)
  : new Engine(source, ['-m', 'aimix_engine.cli', 'serve'], log, cache)

const recent = new RecentProjects(join(app.getPath('userData'), 'projects.json'))
const opened = new Map<string, string>() // key used in media addresses -> project folder
// Recordings being set up. The player may read exactly these. FLAC and AIFF files get a temporary WAV copy first.
const listenable = new Set<string>(), previews = new Map<string, string>()
const previewFolder = join(app.getPath('userData'), 'preview')
const clearPreviews = () => { try { rmSync(previewFolder, { recursive: true, force: true }) } catch { /* still in use: next time */ } }
let window: BrowserWindow | null = null
let job: number | null = null

const keyFor = (folder: string) => createHash('sha256').update(resolve(folder).toLowerCase()).digest('hex').slice(0, 16)
const isOpen = (folder: string) => opened.get(keyFor(folder)) !== undefined

async function openProject(folder: string): Promise<Result<OpenProject>> {
  const found = await engine.request<{ versions: Version[] }>('open', { folder }).done
  if (!found.ok) return found
  opened.set(keyFor(folder), resolve(folder))
  recent.remember(folder)
  return { ok: true, value: { name: basename(folder), folder, key: keyFor(folder), versions: found.value.versions } }
}

const show = (progress: Progress) => {
  window?.webContents.send('progress', progress)
  window?.setProgressBar(progress.done)
}

/** Runs one long job, reporting progress to the window. */
async function run<T>(method: string, params: object): Promise<Result<T>> {
  if (job !== null) return { ok: false, kind: 'busy', message: 'Something is already being processed. Wait for it to finish, or stop it.' }
  const { id, done } = engine.request<T>(method, params, show)
  job = id
  const result = await done
  job = null
  window?.setProgressBar(-1)
  return result
}

// A test may stand in for the provider, but only from this computer, so a setting can never send a key elsewhere.
const standIn = /^http:\/\/127\.0\.0\.1:\d+$/.test(process.env.AIMIX_AI_HOST ?? '') ? process.env.AIMIX_AI_HOST : undefined
const provider = gemini((url, init) => session.fromPartition('ai').fetch(url, init), standIn)
const assistant = new Assistant(provider, new AiSettings(join(app.getPath('userData'), 'ai.json'), {
  available: () => safeStorage.isEncryptionAvailable(), lock: text => safeStorage.encryptString(text), open: data => safeStorage.decryptString(data),
}), {
  describe: (folder, version) => run('describe', { folder, version }),
  check: (folder, version, proposal) => engine.request<Omit<AiSuggestion, 'id'>>('check_proposal', { folder, version, proposal }).done,
  say: (stage, done) => show({ stage, done }),
  log,
})

const notOpen = { ok: false as const, kind: 'problem', message: 'That project is not open.' }

type Handlers = { [K in Exclude<keyof Api, 'pathOf' | 'onProgress' | 'cancel' | 'setDark' | 'openKeyPage' | 'showFolder' | 'openBlindTest'>]: Api[K] }
const handlers: Handlers = {
  engineInfo: () => engine.request<EngineInfo>('hello').done,
  async pickAudio() {
    const chosen = await dialog.showOpenDialog(window!, {
      title: 'Add recordings', buttonLabel: 'Add', properties: ['openFile', 'multiSelections'],
      filters: [{ name: 'Recordings', extensions: AUDIO }] })
    return findRecordings(chosen.filePaths)
  },
  async pickFolder() {
    const chosen = await dialog.showOpenDialog(window!, {
      title: 'Choose the folder with the song’s tracks', buttonLabel: 'Use this folder', properties: ['openDirectory'] })
    return findRecordings(chosen.filePaths)
  },
  gather: paths => findRecordings(paths),
  async suggest(paths) {
    const found = await run<Suggestion>('suggest', { paths })
    if (found.ok) for (const file of found.value.files) listenable.add(resolve(file.path).toLowerCase())
    return found
  },
  async previewUrls(paths) {
    const one = async (path: string): Promise<Result<string>> => {
      const file = resolve(String(path)), folder = dirname(file)
      if (!listenable.has(file.toLowerCase()) && !(basename(folder) === 'Originals' && isOpen(dirname(folder)))) return notOpen
      const { mtimeMs, size } = statSync(file, { throwIfNoEntry: false }) ?? {}
      const key = createHash('sha256').update(`${file.toLowerCase()} ${mtimeMs} ${size}`).digest('hex').slice(0, 24)
      if (!previews.has(key)) {
        const ready = await engine.request<{ path: string }>('convert', { path: file, to: join(previewFolder, `${key}.wav`) }).done
        if (!ready.ok) return ready
        previews.set(key, ready.value.path)
      }
      return { ok: true, value: `media://recording/${key}/${encodeURIComponent(basename(file))}` }
    }
    const urls: string[] = []
    for (const ready of await Promise.all(paths.map(one))) {
      if (!ready.ok) return ready
      urls.push(ready.value)
    }
    return { ok: true, value: urls }
  },
  async create({ name, parts, style, delivery, request }) {
    const folder = newFolder(home, name)
    const made = await run('create', { folder, parts, style, delivery, request })
    if (made.ok) return openProject(folder)
    // This folder was created a moment ago and holds only our own copies. The user's files are elsewhere.
    if (!readdirSync(folder).some(name => /^v\d+$/.test(name))) rmSync(folder, { recursive: true, force: true })
    return made
  },
  listProjects: async () => recent.list(),
  openProject: folder => openProject(folder),
  async findProject() {
    const chosen = await dialog.showOpenDialog(window!, { title: 'Open a project folder', properties: ['openDirectory'], defaultPath: home })
    return chosen.filePaths[0] ? openProject(chosen.filePaths[0]) : null
  },
  report: async (folder, version) => isOpen(folder) ? engine.request<never>('report', { folder, version }).done : notOpen,
  checkRequest: async (folder, version, request) =>
    isOpen(folder) ? engine.request<never>('check_request', { folder, version, request }).done : notOpen,
  async revise(folder, version, request) {
    if (!isOpen(folder)) return notOpen
    const made = await run('revise', { folder, version, request })
    return made.ok ? openProject(folder) : made
  },
  arrangement: async (folder, version) => isOpen(folder) ? engine.request<never>('arrangement', { folder, version }).done : notOpen,
  async rearrange(folder, version, clips) {
    if (!isOpen(folder)) return notOpen
    const made = await run('rearrange', { folder, version, clips })
    return made.ok ? openProject(folder) : made
  },
  aiState: async () => assistant.state(),
  aiSetKey: key => assistant.setKey(String(key)),
  aiModels: () => assistant.models(),
  async aiSetModel(model) { assistant.setModel(String(model)); return assistant.state() },
  async aiForget() { assistant.forget(); return assistant.state() },
  async aiAgree() { assistant.agree() },
  async aiPropose(folder, version, request) {
    if (!isOpen(folder)) return notOpen
    const answer = await assistant.propose(folder, version, String(request).slice(0, 2000))
    window?.setProgressBar(-1)
    return answer
  },
  async aiApply(id) {
    const wanted = assistant.take(id)
    if (!wanted || !isOpen(wanted.folder)) return { ok: false, kind: 'problem', message: 'That suggestion is no longer available. Ask again.' }
    const made = await run('revise_assisted', wanted)
    return made.ok ? openProject(wanted.folder) : made
  },
  async exportFiles({ folder, version, items, bit_depth, sample_rate }) {
    if (!isOpen(folder)) return notOpen
    const destination = process.env.AIMIX_EXPORT_TO ?? (await dialog.showOpenDialog(window!, {
      title: 'Choose where to save', buttonLabel: 'Save here', properties: ['openDirectory', 'createDirectory'] })).filePaths[0]
    if (!destination) return null
    const made = await run<{ folder: string }>('export', { folder, version, destination, items, bit_depth, sample_rate })
    if (!made.ok) return made
    exported.add(resolve(made.value.folder))
    return { ok: true, value: made.value.folder }
  },
}
const exported = new Set<string>()

// Light or dark follows Windows until the user chooses.
const lookFile = join(app.getPath('userData'), 'look.json')
function setDark(dark: boolean): void {
  nativeTheme.themeSource = dark ? 'dark' : 'light'
  try { writeFileSync(lookFile, JSON.stringify({ dark })) } catch { /* then it only lasts until the app closes */ }
}
try { nativeTheme.themeSource = JSON.parse(readFileSync(lookFile, 'utf8')).dark ? 'dark' : 'light' } catch { /* never chosen */ }

function createWindow(): void {
  const room = screen.getPrimaryDisplay().workAreaSize
  window = new BrowserWindow({
    width: Math.min(1480, room.width), height: Math.min(920, room.height), minWidth: 860, minHeight: 620, show: false,
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#2a2d2e' : '#dfe5e8', title: 'AI Sound Engineering',
    webPreferences: { preload: join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false },
  })
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', event => event.preventDefault())
  window.once('ready-to-show', () => window?.show())
  window.on('closed', () => { window = null })
  void window.loadFile(join(__dirname, '../renderer/index.html'))
}

app.whenReady().then(() => {
  clearPreviews()
  Menu.setApplicationMenu(null)
  session.defaultSession.setPermissionRequestHandler((_contents, _permission, answer) => answer(false))
  // The app's pages never use the network. Only the AI code above may, and only to reach the chosen provider.
  const anywhere = { urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*'] }
  session.defaultSession.webRequest.onBeforeRequest(anywhere, (_details, answer) => answer({ cancel: true }))
  session.fromPartition('ai').webRequest.onBeforeRequest(anywhere, (details, answer) =>
    answer({ cancel: !provider.hosts.includes(new URL(details.url).host) }))
  protocol.handle('media', request => serveMedia(request, opened, previews))
  for (const [name, handler] of Object.entries(handlers)) {
    ipcMain.handle(name, async (_event, ...args) => {
      try { return await (handler as (...a: unknown[]) => unknown)(...args) } catch (error) {
        log(`${name}: ${String(error)}\n`)
        return { ok: false, kind: 'problem', message: error instanceof Error ? error.message : String(error) }
      }
    })
  }
  ipcMain.on('cancel', () => { assistant.stop(); if (job !== null) engine.cancel(job) })
  ipcMain.on('setDark', (_event, dark) => setDark(dark === true))
  ipcMain.on('openKeyPage', () => void shell.openExternal(provider.keyPage))
  ipcMain.on('showFolder', (_event, folder: string) => {
    if (isOpen(folder) || exported.has(resolve(folder))) void shell.openPath(resolve(folder))
  })
  ipcMain.on('openBlindTest', (_event, folder: string, version: number) => {
    if (isOpen(folder) && Number.isInteger(version)) {
      void shell.openPath(join(resolve(folder), `v${String(version).padStart(3, '0')}`, 'Blind test', 'Start blind test.html'))
    }
  })
  createWindow()
})
app.on('second-instance', () => { if (window?.isMinimized()) window.restore(); window?.focus() })
app.on('window-all-closed', () => app.quit())
app.on('will-quit', () => { engine.close(); clearPreviews() })
