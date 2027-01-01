// The two things that should catch an officer's eye in any list of cases.

import { Tag } from '../../components/Tag'
import { plural } from '../../lib/format'
import type { CaseRow } from '../../lib/types'

/** Shows nothing for an ordinary case, so the marked ones stand out. */
export function CaseFlags({ row }: { row: Pick<CaseRow, 'urgent' | 'unsure_count'> }) {
  if (!row.urgent && row.unsure_count === 0) return null
  return (
    <span className="inline-flex flex-wrap gap-1.5">
      {row.urgent && <Tag label={{ text: 'Urgent', tone: 'red' }} icon="alert" />}
      {row.unsure_count > 0 && (
        <Tag label={{ text: `Unsure about ${plural(row.unsure_count, 'thing')}`, tone: 'amber' }} icon="unsure" />
      )}
    </span>
  )
}
