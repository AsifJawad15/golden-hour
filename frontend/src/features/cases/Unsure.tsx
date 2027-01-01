// What the system could not establish. Said openly and early, because these are the points
// where an officer's knowledge helps most.

import { Icon } from '../../components/Icon'
import { Said } from '../../components/Text'

/** The open points, or nothing when the system was sure of everything. */
export function Unsure({ points }: { points: string[] }) {
  if (points.length === 0) return null
  return (
    <section aria-labelledby="unsure-heading" className="rounded-md bg-amber-soft p-4 sm:px-6">
      <h2 id="unsure-heading" className="flex items-center gap-2 font-semibold text-amber">
        <Icon name="unsure" />
        Unsure about
      </h2>
      <ul className="mt-2 max-w-[80ch] list-disc space-y-1 pl-5">
        {points.map((point) => (
          <li key={point}>
            <Said text={point} />
          </li>
        ))}
      </ul>
    </section>
  )
}
