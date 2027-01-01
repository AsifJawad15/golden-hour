// The officer's first page: what needs a look first, then the newest cases.

import { Link } from 'react-router'
import { Figures } from '../../components/Figures'
import { Page, Section } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { count, taka } from '../../lib/format'
import type { CaseRow } from '../../lib/types'
import { CasesTable } from './CasesTable'
import { useOverview } from './queries'

/** True for an open case where money may still move or something is missing. */
const needsLook = (row: CaseRow) => row.status !== 'CLOSED' && (row.urgent || row.unsure_count > 0)

/** Four numbers, the cases to look at first, then the other recent ones. */
export function OverviewPage() {
  const overview = useOverview()
  return (
    <Page
      title="Overview"
      intro="The system works on every case by itself. Nothing here waits for your click."
      live={overview}
    >
      <Loaded query={overview}>
        {(data) => {
          const first = data.recent.filter(needsLook)
          const others = data.recent.filter((row) => !needsLook(row))
          return (
            <div className="space-y-8">
              <Figures
                items={[
                  {
                    label: 'Urgent',
                    value: count(data.urgent_cases),
                    to: '/cases?attention=urgent',
                    tone: data.urgent_cases > 0 ? 'red' : 'plain',
                    note: 'Money may still move',
                  },
                  {
                    label: 'Not sure',
                    value: count(data.unsure_cases),
                    to: '/cases?attention=unsure',
                    tone: data.unsure_cases > 0 ? 'amber' : 'plain',
                    note: 'Something is missing',
                  },
                  { label: 'Open', value: count(data.open_cases), to: '/cases?status=OPEN', note: 'Being worked on' },
                  {
                    label: 'Money frozen',
                    value: taka(data.frozen_amount),
                    to: '/freezes',
                    tone: 'blue',
                    note: `${count(data.active_freezes)} in force, all runs`,
                  },
                ]}
              />
              {first.length > 0 && (
                <Section title="Look at these first">
                  <CasesTable rows={first} label="Cases that are urgent or unsure" />
                </Section>
              )}
              <Section
                title={first.length > 0 ? 'Other recent cases' : 'Recent cases'}
                aside={
                  <Link to="/cases" className="font-medium underline underline-offset-2">
                    All cases
                  </Link>
                }
              >
                {others.length > 0 ? (
                  <CasesTable rows={others} label="Recent cases" />
                ) : (
                  <Empty title={first.length > 0 ? 'No other recent cases' : 'No cases yet'}>
                    A case appears here by itself when a customer reports something.
                  </Empty>
                )}
              </Section>
            </div>
          )
        }}
      </Loaded>
    </Page>
  )
}
