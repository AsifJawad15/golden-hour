// Every recorded step of every case, newest first, live. Can be narrowed to one bank.

import { keepPreviousData, useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { Button } from '../../components/Button'
import { Section } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { Tag } from '../../components/Tag'
import { CityTime, Sentence } from '../../components/Text'
import { api } from '../../lib/api'
import { BANKS, bankName, stepStatus } from '../../lib/labels'
import { LIVE_MS } from '../../lib/queries'
import type { ActivityRow } from '../../lib/types'

/** The list with its bank filter and a button for older steps. */
export function Activity() {
  const [bank, setBank] = useState('')
  const activity = useInfiniteQuery({
    queryKey: ['activity', bank],
    queryFn: ({ pageParam, signal }) => api.activity(bank, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next,
    refetchInterval: LIVE_MS,
    placeholderData: keepPreviousData,
  })
  return (
    <Section
      id="activity"
      title="What the system is doing"
      note="Every step of every case, newest first."
      aside={
        <label className="text-sm text-muted">
          <span className="sr-only">Show steps about</span>
          <select
            value={bank}
            onChange={(event) => setBank(event.target.value)}
            className="h-10 rounded-sm border border-line-strong bg-surface px-2.5 text-[0.9375rem] text-ink"
          >
            <option value="">All banks</option>
            {BANKS.map(({ code, name }) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
          </select>
        </label>
      }
    >
      <Loaded query={activity}>
        {({ pages }) => {
          const rows = pages.flatMap((page) => page.items)
          if (rows.length === 0) return <Empty title="No steps recorded yet" />
          return (
            <>
              <ol className="divide-y divide-line rounded-md border border-line bg-surface">
                {rows.map((row, index) => (
                  <Row key={`${row.at} ${row.case_id} ${rows.length - index}`} row={row} />
                ))}
              </ol>
              {activity.hasNextPage && (
                <div className="mt-4 text-center">
                  <Button look="quiet" busy={activity.isFetchingNextPage} onClick={() => void activity.fetchNextPage()}>
                    Show earlier steps
                  </Button>
                </div>
              )}
            </>
          )
        }}
      </Loaded>
    </Section>
  )
}

/** One step: when, what, and the case it belongs to. */
function Row({ row }: { row: ActivityRow }) {
  return (
    <li className="relative grid grid-cols-[3.25rem_minmax(0,1fr)] gap-x-3 px-4 py-2.5 hover:bg-sunken">
      <span className="text-muted">
        <CityTime iso={row.at} ours />
      </span>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {row.case_id ? (
          <Link
            to={`/admin/cases/${row.case_id}`}
            className="wrap-anywhere after:absolute after:inset-0 hover:underline"
          >
            <Sentence text={row.title} />
          </Link>
        ) : (
          <span className="wrap-anywhere">{row.title}</span>
        )}
        {row.status !== 'OK' && <Tag label={stepStatus(row.status)} />}
        {row.bank && <span className="text-sm text-muted">{bankName(row.bank)}</span>}
      </div>
    </li>
  )
}
