// The name and mark. The mark is a clock with its first quarter filled: the time that counts.

import { Link } from 'react-router'

/** The product's name, and under it which bank or panel this is. */
export function Brand({ side }: { side?: string }) {
  return (
    <Link to="/" className="flex min-w-0 items-center gap-2.5 py-1">
      <svg viewBox="0 0 24 24" aria-hidden="true" className="size-7 shrink-0">
        <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" strokeWidth="2" />
        <path d="M12 12V2a10 10 0 0 1 10 10z" className="fill-blue" />
      </svg>
      <span className="min-w-0 leading-tight">
        <span className="block font-semibold whitespace-nowrap">Golden Hour</span>
        {side && <span className="block truncate text-sm text-muted">{side}</span>}
      </span>
    </Link>
  )
}
