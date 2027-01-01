// Packages the Python engine into dist/engine/aimix, so users need no Python.
import { execFileSync } from 'node:child_process'
import { resolve } from 'node:path'

const engine = resolve(import.meta.dirname, '../../../audio-engine')
const out = resolve(import.meta.dirname, '../dist/engine')
execFileSync(resolve(engine, '.venv/Scripts/python.exe'), ['-m', 'PyInstaller', '--noconfirm', '--log-level', 'WARN',
  '--onedir', '--console', '--name', 'aimix', '--distpath', out, '--workpath', resolve(out, '../engine-work'), '--specpath', resolve(out, '../engine-work'),
  '--paths', resolve(engine, 'src'),
  '--add-data', `${resolve(engine, '../profiles')};profiles`,
  '--add-data', `${resolve(engine, 'src/aimix_engine/blindtest.html')};aimix_engine`,
  ...['pytest', 'pyloudnorm', 'tkinter', 'matplotlib', 'PIL', 'IPython'].flatMap(name => ['--exclude-module', name]),
  resolve(engine, 'packaged.py')], { stdio: 'inherit' })
execFileSync(resolve(engine, '.venv/Scripts/python.exe'), [resolve(import.meta.dirname, 'licences.py'), resolve(out, '../licences')], { stdio: 'inherit' })
