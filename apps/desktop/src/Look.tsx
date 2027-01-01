import { useSyncExternalStore } from 'react'
import { Icon } from './Icon'

const query = window.matchMedia('(prefers-color-scheme: dark)')
const watch = (changed: () => void) => { query.addEventListener('change', changed); return () => query.removeEventListener('change', changed) }

/** Follows Windows until the user chooses. The choice is kept by the main process, which also colours the window's title bar. */
export const useDark = () => useSyncExternalStore(watch, () => query.matches)

export function LookButton() {
  const dark = useDark(), does = dark ? 'Use light mode' : 'Use dark mode'
  return <button className="look" aria-label={does} title={does} onClick={() => window.api.setDark(!dark)}><Icon name={dark ? 'sun' : 'moon'} /></button>
}
