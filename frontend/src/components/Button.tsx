// Buttons and button-like links, in three weights. `busy` keeps the size and says so.

import type { ButtonHTMLAttributes } from 'react'

type Look = 'main' | 'quiet' | 'danger'

const BASE =
  'inline-flex min-h-10 items-center justify-center gap-1.5 rounded-sm px-3.5 font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-60'

const LOOKS: Record<Look, string> = {
  main: 'bg-ink text-surface hover:bg-ink/85',
  quiet: 'border border-line-strong bg-surface text-ink hover:bg-sunken',
  danger: 'bg-red text-surface hover:bg-red/85',
}

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  look?: Look
  busy?: boolean
}

/** A button. While `busy` it can't be pressed again, so nothing is sent twice. */
export function Button({ look = 'main', busy = false, className = '', disabled, children, ...rest }: Props) {
  return (
    <button
      type="button"
      {...rest}
      disabled={disabled || busy}
      aria-busy={busy}
      className={`${BASE} ${LOOKS[look]} ${className}`}
    >
      {children}
    </button>
  )
}
