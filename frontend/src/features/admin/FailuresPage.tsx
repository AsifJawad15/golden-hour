// What went wrong in the service, and whether it has been settled since. Most failures settle
// themselves: a bank was down, and the next try worked.

import { Page, Section } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { count } from '../../lib/format'
import { FailuresTable } from './FailuresTable'
import { useFailures } from './useFailures'

/** Splits failures into those that still need a person and those already settled. */
export function FailuresPage() {
  const failures = useFailures()
  return (
    <Page
      title="Failures"
      intro="The system tries again by itself when a bank, the city or a language model does not answer."
      live={failures}
    >
      <Loaded query={failures}>
        {({ items }) => {
          const open = items.filter((failure) => !failure.resolved)
          const settled = items.filter((failure) => failure.resolved)
          return (
            <div className="space-y-8">
              <Section id="open" title={`Not settled (${count(open.length)})`}>
                {open.length > 0 ? (
                  <FailuresTable rows={open} label="Failures that are not settled" />
                ) : (
                  <Empty title="Nothing is broken right now" />
                )}
              </Section>
              {settled.length > 0 && (
                <Section
                  id="settled"
                  title={`Settled by another try (${count(settled.length)})`}
                  note="Kept so you can see which bank or service was unreliable."
                >
                  <FailuresTable rows={settled} label="Failures that were settled" />
                </Section>
              )}
            </div>
          )
        }}
      </Loaded>
    </Page>
  )
}
