// All cases, filtered. The filters live in the address, so a view can be shared, bookmarked
// and reached from the numbers on the overview.

import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { usePanel } from '../../app/panel'
import { Button } from '../../components/Button'
import { Page } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { BANKS, OUTCOMES } from '../../lib/labels'
import { CasesTable } from './CasesTable'
import { useCases } from './queries'

const BANK_FILTER = {
  key: 'bank',
  label: 'Bank',
  options: [['', 'All banks'], ...BANKS.map(({ code, name }) => [code, name])],
} as const

const FILTERS = [
  {
    key: 'attention',
    label: 'Attention',
    options: [
      ['', 'All cases'],
      ['urgent', 'Urgent'],
      ['unsure', 'Not sure'],
    ],
  },
  {
    key: 'status',
    label: 'Status',
    options: [
      ['', 'Open and closed'],
      ['OPEN', 'Open'],
      ['CLOSED', 'Closed'],
    ],
  },
  {
    key: 'outcome',
    label: 'Outcome',
    options: [['', 'Any outcome'], ...Object.entries(OUTCOMES).map(([code, label]) => [code, label.text])],
  },
] as const

/** The filters, the table and a button for older cases. Admins can also choose a bank. */
export function CasesPage() {
  const { side } = usePanel()
  const filters = side === 'admin' ? [BANK_FILTER, ...FILTERS] : FILTERS
  const [params, setParams] = useSearchParams()
  /** The current value of a filter, '' when it is not set. */
  const value = (key: string) => params.get(key) ?? ''
  const cases = useCases({
    status: value('status'),
    attention: value('attention'),
    outcome: value('outcome'),
    bank: side === 'admin' ? value('bank') : '',
    q: value('q'),
  })
  const filtered = [...filters.map((filter) => filter.key), 'q'].some((key) => value(key))

  /**
   * Sets one filter. Replaces the address, so "back" leaves the page instead of undoing filters.
   */
  function change(key: string, next: string) {
    setParams(
      (current) => {
        if (next) current.set(key, next)
        else current.delete(key)
        return current
      },
      { replace: true },
    )
  }

  return (
    <Page title="Cases" live={cases}>
      <div role="search" aria-label="Filter cases" className="flex flex-wrap items-end gap-3">
        <TextFilter value={value('q')} onChange={(q) => change('q', q)} />
        {filters.map((filter) => (
          <label key={filter.key} className="text-sm text-muted max-sm:min-w-[45%] max-sm:flex-1">
            {filter.label}
            <select
              value={value(filter.key)}
              onChange={(event) => change(filter.key, event.target.value)}
              className="mt-1 block h-10 w-full rounded-sm border border-line-strong bg-surface px-2.5 text-[0.9375rem] text-ink"
            >
              {filter.options.map(([code, text]) => (
                <option key={code} value={code}>
                  {text}
                </option>
              ))}
            </select>
          </label>
        ))}
        {filtered && (
          <Button look="quiet" onClick={() => setParams({}, { replace: true })}>
            Clear filters
          </Button>
        )}
      </div>

      <Loaded query={cases} lines={8}>
        {({ pages }) => {
          const rows = pages.flatMap((page) => page.items)
          if (rows.length === 0) {
            return filtered ? (
              <Empty title="No case fits these filters" />
            ) : (
              <Empty title="No cases yet">A case appears here by itself when a customer reports something.</Empty>
            )
          }
          return (
            <div className={cases.isPlaceholderData ? 'opacity-60' : undefined}>
              <CasesTable rows={rows} label="Cases" />
              {cases.hasNextPage && (
                <div className="mt-4 text-center">
                  <Button look="quiet" busy={cases.isFetchingNextPage} onClick={() => void cases.fetchNextPage()}>
                    Show more cases
                  </Button>
                </div>
              )}
            </div>
          )
        }}
      </Loaded>
    </Page>
  )
}

/** Waits for a pause in the typing before it asks the server. */
function TextFilter({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [text, setText] = useState(value)
  const [applied, setApplied] = useState(value)
  if (value !== applied) {
    // The address changed: by our own typing, or from outside, such as "Clear filters".
    setApplied(value)
    if (value !== text.trim()) setText(value)
  }
  useEffect(() => {
    if (text.trim() === value) return
    const timer = setTimeout(() => onChange(text.trim()), 300)
    return () => clearTimeout(timer)
  }, [text, value, onChange])
  return (
    <label className="text-sm text-muted max-sm:w-full sm:max-w-80 sm:grow">
      Contains
      <input
        type="search"
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="Account, transaction or words"
        className="mt-1 block h-10 w-full rounded-sm border border-line-strong bg-surface px-3 text-[0.9375rem] text-ink"
      />
    </label>
  )
}
