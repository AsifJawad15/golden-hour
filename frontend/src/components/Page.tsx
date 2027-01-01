// The frame of a page and of a section in it, so headings and spacing agree everywhere.

import type { UseQueryResult } from '@tanstack/react-query'
import { useEffect, type ReactNode } from 'react'
import { LiveStatus } from './States'

interface PageProps {
  title: string
  intro?: ReactNode
  actions?: ReactNode
  live?: UseQueryResult<unknown, Error>
  children: ReactNode
}

/** A page with its title, a sentence about it, and whether it is up to date. */
export function Page({ title, intro, actions, live, children }: PageProps) {
  usePageTitle(title)
  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold">{title}</h1>
          {intro && <div className="mt-1 max-w-[70ch] text-muted">{intro}</div>}
        </div>
        <div className="flex items-center gap-4">
          {live && <LiveStatus query={live} />}
          {actions}
        </div>
      </header>
      {children}
    </div>
  )
}

/** Names the browser tab after the page, so several open cases can be told apart. */
export function usePageTitle(title: string): void {
  useEffect(() => {
    document.title = `${title} | Golden Hour`
  }, [title])
}

interface SectionProps {
  id?: string
  title: string
  note?: ReactNode
  aside?: ReactNode
  children: ReactNode
}

/** A titled part of a page. Its `id` is what links inside the page jump to. */
export function Section({ id, title, note, aside, children }: SectionProps) {
  const heading = id ? `${id}-heading` : undefined
  return (
    <section id={id} aria-labelledby={heading}>
      <div className="mb-3 flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <div>
          <h2 id={heading} className="text-lg font-semibold">
            {title}
          </h2>
          {note && <p className="max-w-[70ch] text-sm text-muted">{note}</p>}
        </div>
        {aside}
      </div>
      {children}
    </section>
  )
}
