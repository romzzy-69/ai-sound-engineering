import '@fontsource/barlow/latin-400.css'
import '@fontsource/barlow/latin-500.css'
import '@fontsource/barlow/latin-600.css'
import '@fontsource/barlow-semi-condensed/latin-600.css'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import './style.css'
import './studio.css'
import type { Api } from './types'

declare global { interface Window { api: Api } }

createRoot(document.getElementById('root')!).render(<App />)
