// One bank document, as its bank wrote it, with a plain statement of whether it counts.

import { useQuery } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router'
import { Markdown } from '../../components/Markdown'
import { usePageTitle } from '../../components/Page'
import { Loaded } from '../../components/States'
import { Tag } from '../../components/Tag'
import { Ref } from '../../components/Text'
import { api } from '../../lib/api'
import { bankName } from '../../lib/labels'
import { SLOW_MS } from '../../lib/queries'

/** Loads one document and shows its state above its text. */
export function DocumentPage() {
  const { id = '' } = useParams()
  const caseId = useSearchParams()[0].get('case')
  const document = useQuery({
    queryKey: ['document', id, caseId],
    queryFn: ({ signal }) => api.document(id, caseId, signal),
    refetchInterval: SLOW_MS,
  })
  usePageTitle(document.data?.title ?? 'Bank document')
  return (
    <div className="space-y-5">
      <nav aria-label="Where you are" className="text-sm">
        <Link to="/documents" className="text-muted underline underline-offset-2 hover:text-ink">
          All bank documents
        </Link>
        {caseId && (
          <>
            {' / '}
            <Link to={`/cases/${caseId}`} className="text-muted underline underline-offset-2 hover:text-ink">
              Back to the case
            </Link>
          </>
        )}
      </nav>
      <Loaded query={document} lines={10}>
        {(data) => (
          <>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <Ref>{data.document_id}</Ref>
              <span className="text-muted">{bankName(data.issuer)}</span>
              <Tag label={data.in_force ? { text: 'In force', tone: 'green' } : { text: 'Not in force', tone: 'amber' }} />
              <span>{data.note}</span>
            </div>
            <article className="rounded-md border border-line bg-surface p-5 sm:p-8">
              {/* Most documents open with their own title; the others get it from the list. */}
              {!data.body.trimStart().startsWith('# ') && <h1 className="mb-4 text-xl font-semibold">{data.title}</h1>}
              {data.body.trim() ? (
                <Markdown source={data.body} />
              ) : (
                <p className="text-muted">The text of this document could not be read.</p>
              )}
            </article>
          </>
        )}
      </Loaded>
    </div>
  )
}
