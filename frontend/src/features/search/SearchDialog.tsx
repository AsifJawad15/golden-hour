// Search from anywhere ("/"). Results are grouped by what they are; the arrow keys move
// through all of them and Enter opens one.

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { usePanel } from '../../app/panel'
import { Icon } from '../../components/Icon'
import { Failed } from '../../components/States'
import { CityTime, Ref } from '../../components/Text'
import { api } from '../../lib/api'
import { isBangla, plural, taka } from '../../lib/format'
import { bankName, caseState } from '../../lib/labels'
import type { SearchResults } from '../../lib/types'

const SHORTEST = 2

/** The search field and its results in a dialog near the top of the page. */
export function SearchDialog({ onClose }: { onClose: () => void }) {
  const { side } = usePanel()
  const dialog = useRef<HTMLDialogElement>(null)
  const [text, setText] = useState('')
  const q = useSettled(text.trim())
  const ready = q.length >= SHORTEST
  const results = useQuery({
    queryKey: ['search', side, q],
    queryFn: ({ signal }) => api.search(side, q, signal),
    enabled: ready,
    placeholderData: keepPreviousData,
  })

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  /** Arrow up and down step through the field and all results as one list. */
  function moveFocus(event: KeyboardEvent) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const stops = [...(dialog.current?.querySelectorAll<HTMLElement>('input, [data-result]') ?? [])]
    const at = stops.indexOf(document.activeElement as HTMLElement)
    const next = stops[at + (event.key === 'ArrowDown' ? 1 : -1)]
    if (!next) return
    event.preventDefault()
    next.focus()
  }

  return (
    <dialog
      ref={dialog}
      aria-label="Search"
      onKeyDown={moveFocus}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        // A click on the backdrop, or on a result, ends the search.
        const target = event.target as HTMLElement
        if (target === dialog.current || target.closest('[data-result]')) onClose()
      }}
      className="mt-[10vh] w-[min(44rem,calc(100vw-2rem))] rounded-md border border-line bg-surface p-0"
    >
      <div className="flex max-h-[75vh] flex-col">
        <label className="flex items-center gap-3 border-b border-line px-4">
          <Icon name="search" className="text-muted" />
          <span className="sr-only">Search cases, accounts, messages, documents and notices</span>
          <input
            type="search"
            autoFocus
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder="Account, transaction, name or words"
            className="h-14 min-w-0 flex-1 bg-transparent text-lg outline-none"
          />
          <button type="button" onClick={onClose} className="h-10 text-sm text-muted hover:text-ink">
            Close
          </button>
        </label>
        <div className="overflow-y-auto p-2" aria-live="polite" aria-busy={results.isFetching}>
          {!ready ? (
            <Hint>Type at least {SHORTEST} letters or digits.</Hint>
          ) : results.data ? (
            <Groups results={results.data} q={q} />
          ) : results.error ? (
            <Failed error={results.error} onRetry={() => void results.refetch()} />
          ) : (
            <Hint>Searching</Hint>
          )}
        </div>
      </div>
    </dialog>
  )
}

/** The text once nobody has typed for a moment. */
function useSettled(text: string): string {
  const [settled, setSettled] = useState(text)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(text), 200)
    return () => clearTimeout(timer)
  }, [text])
  return settled
}

/** The results by kind. Admins have no document library, so those are not links there. */
function Groups({ results, q }: { results: SearchResults; q: string }) {
  const { base, side } = usePanel()
  const empty = Object.values(results).every((list: unknown[]) => list.length === 0)
  if (empty) return <Hint>Nothing found for &ldquo;{q}&rdquo;.</Hint>
  return (
    <>
      <Group title="Cases">
        {results.cases.map((row) => (
          <Result key={row.id} to={`${base}/cases/${row.id}`} text={row.title} note={`${caseState(row).text}, ${taka(row.stolen_amount)} reported`} />
        ))}
      </Group>
      <Group title="Accounts">
        {results.accounts.map((account) => (
          <Result
            key={account.account_id}
            to={`${base}/cases?q=${encodeURIComponent(account.account_id)}`}
            text={<Ref>{account.account_id}</Ref>}
            note={`${bankName(account.bank)}, in ${plural(account.cases, 'case')}`}
          />
        ))}
      </Group>
      <Group title="Messages">
        {results.messages.map((message, index) =>
          message.case_id ? (
            <Result
              key={index}
              to={`${base}/cases/${message.case_id}#messages`}
              text={message.snippet}
              note={<CityTime iso={message.at} withDay />}
            />
          ) : (
            <li key={index} className="px-3 py-2">
              <span lang={isBangla(message.snippet) ? 'bn' : undefined} className="block">
                {message.snippet}
              </span>
              <span className="text-sm text-muted">
                <CityTime iso={message.at} withDay />, a question that needed no case
              </span>
            </li>
          ),
        )}
      </Group>
      <Group title="Bank documents">
        {results.documents.map((document) =>
          side === 'portal' ? (
            <Result
              key={document.document_id}
              to={`/documents/${encodeURIComponent(document.document_id)}`}
              text={document.title}
              note={`${document.document_id}, ${document.in_force ? 'in force' : 'not in force'}`}
            />
          ) : (
            <li key={document.document_id} className="px-3 py-2">
              <span className="block">{document.title}</span>
              <span className="text-sm text-muted">
                {document.document_id}, {bankName(document.issuer)}
              </span>
            </li>
          ),
        )}
      </Group>
      <Group title="Notices">
        {results.notices.map((notice) =>
          side === 'portal' ? (
            <Result key={notice.id} to={`/notices#${notice.id}`} text={notice.title} note={notice.body} />
          ) : (
            <li key={notice.id} className="px-3 py-2">
              <span className="block">{notice.title}</span>
              <span className="text-sm text-muted">{notice.body}</span>
            </li>
          ),
        )}
      </Group>
    </>
  )
}

/** One kind of result; left out when it found nothing. */
function Group({ title, children }: { title: string; children: ReactNode[] }) {
  if (children.length === 0) return null
  return (
    <section className="pb-2">
      <h2 className="px-3 pt-2 pb-1 text-sm font-medium text-muted">{title}</h2>
      <ul>{children}</ul>
    </section>
  )
}

/** One result that can be opened by click, or with the arrows and Enter. */
function Result({ to, text, note }: { to: string; text: ReactNode; note: ReactNode }) {
  return (
    <li>
      <Link data-result to={to} className="block rounded-sm px-3 py-2 -outline-offset-2 hover:bg-sunken focus:bg-sunken">
        <span lang={typeof text === 'string' && isBangla(text) ? 'bn' : undefined} className="line-clamp-2 font-medium">
          {text}
        </span>
        <span className="line-clamp-1 text-sm text-muted">{note}</span>
      </Link>
    </li>
  )
}

/** A quiet line in place of results. */
const Hint = ({ children }: { children: ReactNode }) => <p className="px-3 py-6 text-center text-muted">{children}</p>
