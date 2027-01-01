// The admin's first page: the state of the whole service, what failed, and what the system is
// doing at every bank right now.

import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { Figures } from '../../components/Figures'
import { Page, Section } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { Table, Td, Th } from '../../components/Table'
import { Tag } from '../../components/Tag'
import { CityTime } from '../../components/Text'
import { api } from '../../lib/api'
import { count, plural, taka, usd } from '../../lib/format'
import { accessLabel, bankName, runStatus } from '../../lib/labels'
import { LIVE_MS } from '../../lib/queries'
import type { AdminOverview, RunRow } from '../../lib/types'
import { Activity } from './Activity'
import { FailuresTable } from './FailuresTable'
import { useFailures } from './useFailures'

const RUNS_SHOWN = 5
const FAILURES_SHOWN = 3

/** Totals on top, then the live activity beside what failed, the banks and the runs. */
export function AdminOverviewPage() {
  const overview = useQuery({
    queryKey: ['admin-overview'],
    queryFn: ({ signal }) => api.adminOverview(signal),
    refetchInterval: LIVE_MS,
  })
  return (
    <Page title="Overview" intro="All five banks together. Customers' names and messages are hidden here." live={overview}>
      <Loaded query={overview} lines={8}>
        {(data) => (
          <div className="space-y-10">
            <Totals totals={data.totals} />
            <div className="grid gap-10 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
              <div className="min-w-0 xl:order-2 space-y-10">
                <OpenFailures />
                <Section id="by-bank" title="Bank by bank" note="Banks without a portal are protected all the same.">
                  <ByBank rows={data.by_bank} />
                </Section>
                <Section id="runs" title="Latest runs">
                  {data.runs.length > 0 ? (
                    <Runs rows={data.runs.slice(0, RUNS_SHOWN)} />
                  ) : (
                    <Empty title="No run yet">A run appears here when the city connects to this service.</Empty>
                  )}
                </Section>
              </div>
              <Activity />
            </div>
          </div>
        )}
      </Loaded>
    </Page>
  )
}

/** The newest failures that no later try has settled, or a word that there are none. */
function OpenFailures() {
  const failures = useFailures()
  return (
    <Section
      id="failed"
      title="What failed"
      aside={
        <Link to="/admin/failures" className="font-medium underline underline-offset-2">
          All failures
        </Link>
      }
    >
      <Loaded query={failures} lines={2}>
        {({ items }) => {
          const open = items.filter((failure) => !failure.resolved)
          if (open.length === 0) return <p className="text-muted">Everything that failed has been settled by another try.</p>
          return <FailuresTable rows={open.slice(0, FAILURES_SHOWN)} label="Newest failures that are not settled" />
        }}
      </Loaded>
    </Section>
  )
}

/** The service in six numbers, most of them a link to what is behind them. */
function Totals({ totals }: { totals: AdminOverview['totals'] }) {
  return (
    <Figures
      items={[
        { label: 'Open cases', value: count(totals.open_cases), to: '/admin/cases?status=OPEN' },
        { label: 'All cases', value: count(totals.cases), to: '/admin/cases' },
        { label: 'Messages read', value: count(totals.messages) },
        { label: 'Money frozen', value: taka(totals.frozen_amount), tone: 'blue', note: 'In all runs so far' },
        {
          label: 'Failures',
          value: count(totals.failures),
          to: '/admin/failures',
          tone: totals.failures > 0 ? 'red' : 'plain',
        },
        { label: 'LLM cost', value: usd(totals.llm_cost_usd), to: '/admin/costs' },
      ]}
    />
  )
}

/** Each bank's portal state, its cases and the money frozen there. */
function ByBank({ rows }: { rows: AdminOverview['by_bank'] }) {
  return (
    <Table
      label="Cases and frozen money by bank"
      head={
        <>
          <Th>Bank</Th>
          <Th className="max-sm:hidden">Portal</Th>
          <Th right>Cases</Th>
          <Th right>Frozen, all runs</Th>
        </>
      }
    >
      {rows.map((row) => (
        <tr key={row.bank}>
          <Td>
            <Link to={`/admin/cases?bank=${row.bank}`} className="font-medium underline underline-offset-2">
              {row.name}
            </Link>
            <span className="mt-1 block sm:hidden">
              <Tag label={accessLabel(row.status)} />
            </span>
          </Td>
          <Td className="max-sm:hidden">
            <Tag label={accessLabel(row.status)} />
          </Td>
          <Td right>{count(row.cases)}</Td>
          <Td right className={row.frozen_amount > 0 ? 'font-medium text-blue' : 'text-muted'}>
            {taka(row.frozen_amount)}
          </Td>
        </tr>
      ))}
    </Table>
  )
}

/** The newest runs, with what arrived and which banks joined. */
function Runs({ rows }: { rows: RunRow[] }) {
  return (
    <ul className="divide-y divide-line rounded-md border border-line bg-surface">
      {rows.map((run) => (
        <li key={run.id} className="px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
            <span className="font-medium">
              <Link to={`/admin/cases?q=${encodeURIComponent(run.run)}`} className="font-mono underline underline-offset-2">
                {run.run}
              </Link>{' '}
              <span className="text-sm font-normal text-muted">
                seen <CityTime iso={run.created_at} withDay ours />
              </span>
            </span>
            <Tag label={runStatus(run.status)} />
          </div>
          <p className="mt-1 text-sm text-muted">
            {plural(run.messages, 'message')}, {plural(run.cases, 'case')}, {count(run.open_cases)} still open,{' '}
            {taka(run.frozen_amount)} of stolen money frozen
            {run.starts_at && run.ends_at && (
              <>
                {'. City time '}
                <CityTime iso={run.starts_at} /> to <CityTime iso={run.ends_at} />
              </>
            )}
            {'. '}
            {run.connected_banks.length > 0
              ? `Connected: ${run.connected_banks.map(bankName).join(', ')}.`
              : 'No bank connected yet.'}
          </p>
        </li>
      ))}
    </ul>
  )
}
