// The stolen sum as one bar, split into what happened to it. Every part has its amount and
// its words below; the bar only shows how the parts compare.

import { Icon, type IconName } from '../../components/Icon'
import { taka } from '../../lib/format'
import type { Tally } from './story'

interface Part {
  label: string
  amount: number
  icon: IconName
  fill: string
  ink: string
}

/** The bar is hidden from screen readers, because the list below says the same. */
export function MoneyBar({ tally }: { tally: Tally }) {
  const parts: Part[] = [
    { label: 'Frozen', amount: tally.frozen, icon: 'frozen', fill: 'bg-blue', ink: 'text-blue' },
    { label: 'Taken as cash', amount: tally.cashedOut, icon: 'cash', fill: 'bg-red', ink: 'text-red' },
    { label: tally.restLabel, amount: tally.rest, icon: 'moving', fill: 'bg-line-strong', ink: 'text-ink' },
  ]
  return (
    <div className="pt-1">
      <div aria-hidden="true" className="flex h-3 gap-0.5 overflow-hidden rounded-sm">
        {parts
          .filter((part) => part.amount > 0)
          .map((part) => (
            <div key={part.label} className={`min-w-1 ${part.fill}`} style={{ flexGrow: part.amount, flexBasis: 0 }} />
          ))}
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:flex sm:flex-wrap sm:gap-x-10">
        <div>
          <dt className="text-sm text-muted">Reported stolen</dt>
          <dd className="text-xl font-semibold">{taka(tally.stolen)}</dd>
        </div>
        {parts.map((part) => (
          <div key={part.label}>
            <dt className="flex items-center gap-1.5 text-sm text-muted">
              <Icon name={part.icon} className={part.amount > 0 ? part.ink : ''} />
              {part.label}
            </dt>
            <dd className={`text-xl font-semibold ${part.amount > 0 ? part.ink : 'text-muted'}`}>{taka(part.amount)}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
