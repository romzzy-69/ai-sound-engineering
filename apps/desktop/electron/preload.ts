import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { Api, Progress } from '../src/types'

const call = (name: string) => (...args: unknown[]) => ipcRenderer.invoke(name, ...args)

const api = {
  ...Object.fromEntries(['engineInfo', 'pickAudio', 'pickFolder', 'gather', 'suggest', 'create', 'listProjects', 'openProject', 'findProject', 'report',
    'checkRequest', 'revise', 'exportFiles', 'previewUrls', 'arrangement', 'rearrange',
    'aiState', 'aiSetKey', 'aiModels', 'aiSetModel', 'aiForget', 'aiAgree', 'aiPropose', 'aiApply'].map(name => [name, call(name)])),
  pathOf: (file: File) => webUtils.getPathForFile(file),
  setDark: (dark: boolean) => ipcRenderer.send('setDark', dark),
  cancel: () => ipcRenderer.send('cancel'),
  openKeyPage: () => ipcRenderer.send('openKeyPage'),
  showFolder: (folder: string) => ipcRenderer.send('showFolder', folder),
  openBlindTest: (folder: string, version: number) => ipcRenderer.send('openBlindTest', folder, version),
  onProgress(listener: (progress: Progress) => void) {
    const handler = (_event: unknown, progress: Progress) => listener(progress)
    ipcRenderer.on('progress', handler)
    return () => ipcRenderer.off('progress', handler)
  },
} as unknown as Api

contextBridge.exposeInMainWorld('api', api)
