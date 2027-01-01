// The states every page goes through: loading, failed, empty, and live or out of date.
// `Loaded` picks the right one, so a page only describes what it does with its data.

import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { ApiError } from '../lib/api'
import { cityTime } from '../lib/format'
import { Button } from './Button'

/** Grey lines where the content will be. */
export function Loading({ lines = 6, label = 'Loading' }: { lines?: number; label?: string }) {
  return (
    <div role="status" className="slow-appear space-y-3 py-2">
      <span className="sr-only">{label}</span>
      {Array.from({ length: lines }, (_, index) => (
        <div key={index} className="h-9 rounded-sm bg-sunken" style={{ width: `${100 - (index % 3) * 12}%` }} />
      ))}
    </div>
  )
}

/** Says what went wrong, and offers another try where that can help. */
export function Failed({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  const gone = error instanceof ApiError && error.status === 404
  return (
    <div role="alert" className="rounded-md border border-line bg-surface p-5">
      <p className="font-medium">{gone ? 'Nothing to show here' : 'This did not load'}</p>
      <p className="mt-1 text-muted">{error.message}</p>
      {onRetry && !gone && (
        <Button look="quiet" className="mt-4" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  )
}

/** Says that a list is empty and, if useful, when something will appear. */
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-md border border-dashed border-line-strong px-5 py-8 text-center">
      <p className="font-medium">{title}</p>
      {children && <div className="mx-auto mt-1 max-w-prose text-muted">{children}</div>}
    </div>
  )
}

interface LoadedProps<T> {
  query: UseQueryResult<T, Error>
  lines?: number
  children: (data: T) => ReactNode
}

/** Shows data as soon as there is any, and keeps it when a later refresh fails. */
export function Loaded<T>({ query, lines, children }: LoadedProps<T>) {
  if (query.data !== undefined) return <>{children(query.data)}</>
  if (query.error) return <Failed error={query.error} onRetry={() => void query.refetch()} />
  return <Loading {...(lines === undefined ? {} : { lines })} />
}

/** One line in the page header: whether what you see is current. Keeps its height. */
export function LiveStatus({ query }: { query: UseQueryResult<unknown, Error> }) {
  const stale = query.isError && query.data !== undefined
  const at = query.dataUpdatedAt ? cityTime(new Date(query.dataUpdatedAt).toISOString()) : null
  return (
    <p role="status" className={`min-h-6 text-sm ${stale ? 'font-medium text-red' : 'text-muted'}`}>
      {stale ? `Connection lost. Showing what we had at ${at}. Trying again.` : at ? 'Updates by itself' : ''}
    </p>
  )
}
