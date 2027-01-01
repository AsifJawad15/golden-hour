// A row of headline numbers. Each can be a link to the list behind the number, so no figure
// is a dead end.

import { Link } from 'react-router'
import type { Tone } from '../lib/labels'

export interface Figure {
  label: string
  value: string
  to?: string
  tone?: Tone
  note?: string
}

const INK: Record<Tone, string> = {
  plain: 'text-ink',
  blue: 'text-blue',
  red: 'text-red',
  amber: 'text-amber',
  green: 'text-green',
}

/** Shows the numbers in equal boxes that wrap on narrow screens. */
export function Figures({ items }: { items: Figure[] }) {
  return (
    <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-line bg-line sm:grid-cols-[repeat(auto-fit,minmax(10rem,1fr))]">
      {items.map((item) => (
        <div
          key={item.label}
          className="relative bg-surface px-4 py-3 last:odd:col-span-2 has-[a:hover]:bg-sunken sm:last:odd:col-span-1"
        >
          <dt className="text-sm text-muted">
            {item.to ? (
              <Link to={item.to} className="underline decoration-line-strong underline-offset-2 after:absolute after:inset-0">
                {item.label}
              </Link>
            ) : (
              item.label
            )}
          </dt>
          <dd className={`mt-0.5 text-2xl font-semibold ${INK[item.tone ?? 'plain']}`}>{item.value}</dd>
          {item.note && <dd className="text-sm text-muted">{item.note}</dd>}
        </div>
      ))}
    </dl>
  )
}
