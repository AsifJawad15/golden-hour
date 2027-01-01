// Light or dark. Follows the computer until somebody chooses; the choice is the only thing
// this app keeps in the browser's storage.

import { useSyncExternalStore } from 'react'

export type Theme = 'light' | 'dark'

const KEY = 'theme'
const systemDark = window.matchMedia('(prefers-color-scheme: dark)')
const listeners = new Set<() => void>()

/** What somebody chose earlier on this computer, if anything. */
function saved(): Theme | null {
  const value = localStorage.getItem(KEY)
  return value === 'light' || value === 'dark' ? value : null
}

/** The theme to show now: the choice, or else what the computer uses. */
function current(): Theme {
  return saved() ?? (systemDark.matches ? 'dark' : 'light')
}

/** Runs before the first paint, so a page never flashes in the other theme. */
export function applySavedTheme(): void {
  const theme = saved()
  if (theme) document.documentElement.dataset.theme = theme
}

/** Remembers a choice, applies it and tells every component that shows it. */
function setTheme(theme: Theme): void {
  localStorage.setItem(KEY, theme)
  document.documentElement.dataset.theme = theme
  for (const listener of listeners) listener()
}

/** Lets React hear about our own changes and about the computer switching at dusk. */
function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  systemDark.addEventListener('change', listener)
  return () => {
    listeners.delete(listener)
    systemDark.removeEventListener('change', listener)
  }
}

/** The theme in use, and a function to change it. */
export function useTheme(): [Theme, (theme: Theme) => void] {
  return [useSyncExternalStore(subscribe, current), setTheme]
}
