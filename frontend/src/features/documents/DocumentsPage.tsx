// The rules the system works by: the bank's own documents and the city's. Read-only, and each
// one says whether it is in force and why, because that decides which freezes are allowed.

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useDeferredValue } from 'react'
import { Link, useSearchParams } from 'react-router'
import { Page, Section } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { Ref } from '../../components/Text'
import { api } from '../../lib/api'
import { isBangla } from '../../lib/format'
import { bankName } from '../../lib/labels'
import { SLOW_MS } from '../../lib/queries'
import type { BankDocument } from '../../lib/types'

/** The search field, then documents in force before those set aside. */
export function DocumentsPage() {
  const [params, setParams] = useSearchParams()
  const text = params.get('q') ?? ''
  const q = useDeferredValue(text.trim())
  const documents = useQuery({
    queryKey: ['documents', q],
    queryFn: ({ signal }) => api.documents(q, signal),
    refetchInterval: SLOW_MS,
    placeholderData: keepPreviousData,
  })

  return (
    <Page
      title="Bank documents"
      intro="The rules the system follows at your bank. It reads them itself and only uses the ones in force."
      live={documents}
    >
      <label className="block max-w-sm text-sm text-muted">
        Contains
        <input
          type="search"
          value={text}
          onChange={(event) => setParams(event.target.value ? { q: event.target.value } : {}, { replace: true })}
          placeholder="Title, number or words in the text"
          className="mt-1 block h-10 w-full rounded-sm border border-line-strong bg-surface px-3 text-[0.9375rem] text-ink"
        />
      </label>
      <Loaded query={documents}>
        {({ items }) => {
          if (items.length === 0) {
            return text ? (
              <Empty title="No document contains these words" />
            ) : (
              <Empty title="No documents yet">They appear here once the system has read the city&apos;s library.</Empty>
            )
          }
          const inForce = items.filter((document) => document.in_force)
          const setAside = items.filter((document) => !document.in_force)
          return (
            <div className="space-y-8">
              <Section id="in-force" title={`In force (${inForce.length})`}>
                {inForce.length > 0 ? <List documents={inForce} /> : <Empty title="None of these is in force" />}
              </Section>
              {setAside.length > 0 && (
                <Section
                  id="set-aside"
                  title={`Not in force (${setAside.length})`}
                  note="The system never freezes money under one of these. The reason stands beside each."
                >
                  <List documents={setAside} />
                </Section>
              )}
            </div>
          )
        }}
      </Loaded>
    </Page>
  )
}

/** Documents with their number, title and the reason for their state. */
function List({ documents }: { documents: BankDocument[] }) {
  return (
    <ul className="divide-y divide-line rounded-md border border-line bg-surface">
      {documents.map((document) => (
        <li
          key={document.document_id}
          className="relative grid gap-x-6 px-4 py-3 hover:bg-sunken md:grid-cols-[6.5rem_minmax(0,1.4fr)_minmax(0,1fr)]"
        >
          <span className="text-muted">
            <Ref>{document.document_id}</Ref>
          </span>
          <span>
            <Link
              to={`/documents/${encodeURIComponent(document.document_id)}`}
              lang={isBangla(document.title) ? 'bn' : undefined}
              className="font-medium after:absolute after:inset-0 hover:underline"
            >
              {document.title}
            </Link>
            <span className="block text-sm text-muted">{bankName(document.issuer)}</span>
          </span>
          <span className={document.in_force ? 'text-sm text-muted' : 'text-sm'}>{document.note}</span>
        </li>
      ))}
    </ul>
  )
}
