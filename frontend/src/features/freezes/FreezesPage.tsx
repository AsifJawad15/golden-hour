// Every freeze at the officer's own bank: how much is held, until when and by which document.

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { Page } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { api } from '../../lib/api'
import { plural, taka } from '../../lib/format'
import { FREEZE_STATUS, HOLDING } from '../../lib/labels'
import { LIVE_MS } from '../../lib/queries'
import { FreezesTable } from './FreezesTable'

/** The state filter, the sum still held, and the table. */
export function FreezesPage() {
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const freezes = useQuery({
    queryKey: ['freezes', status],
    queryFn: ({ signal }) => api.freezes(status, signal),
    refetchInterval: LIVE_MS,
    placeholderData: keepPreviousData,
  })

  return (
    <Page
      title="Freezes"
      intro="Money held at your bank. Each freeze rests on one bank document, and the system releases it when it was wrong."
      live={freezes}
    >
      <label className="inline-block text-sm text-muted">
        State
        <select
          value={status}
          onChange={(event) => setParams(event.target.value ? { status: event.target.value } : {}, { replace: true })}
          className="mt-1 block h-10 rounded-sm border border-line-strong bg-surface px-2.5 text-[0.9375rem] text-ink"
        >
          <option value="">All freezes</option>
          {Object.entries(FREEZE_STATUS).map(([code, label]) => (
            <option key={code} value={code}>
              {label.text}
            </option>
          ))}
        </select>
      </label>
      <Loaded query={freezes}>
        {({ items }) => {
          const held = items.filter((freeze) => HOLDING.has(freeze.status))
          if (items.length === 0) {
            return status ? (
              <Empty title="No freeze is in this state" />
            ) : (
              <Empty title="Nothing is frozen at your bank">
                A freeze appears here as soon as the system holds stolen money in one of your accounts.
              </Empty>
            )
          }
          return (
            <div className="space-y-3">
              {held.length > 0 && (
                <p>
                  <strong className="text-blue">{taka(held.reduce((sum, freeze) => sum + freeze.amount, 0))}</strong> held
                  by {plural(held.length, 'freeze')} shown here.
                </p>
              )}
              <FreezesTable rows={items} linkToCase />
            </div>
          )
        }}
      </Loaded>
    </Page>
  )
}
