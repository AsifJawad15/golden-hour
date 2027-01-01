// Switches between light and dark.

import { Icon } from '../components/Icon'
import { useTheme } from './theme'

/** One button that offers the theme you are not in. */
export function ThemeToggle() {
  const [theme, setTheme] = useTheme()
  const next = theme === 'dark' ? 'light' : 'dark'
  return (
    <button
      type="button"
      onClick={() => setTheme(next)}
      aria-label={`Switch to ${next} colours`}
      title={`Switch to ${next} colours`}
      className="grid size-10 shrink-0 place-items-center rounded-sm text-muted hover:bg-sunken hover:text-ink"
    >
      <Icon name={theme === 'dark' ? 'sun' : 'moon'} className="size-5!" />
    </button>
  )
}
