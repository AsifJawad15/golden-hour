// A document named in a case. It is a link only when this reader may open it: another bank's
// rules stay with that bank, and the admin panel has no library. So no link ever leads nowhere.

import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { usePanel } from '../../app/panel'
import { Ref } from '../../components/Text'
import { api } from '../../lib/api'

const FIVE_MINUTES = 5 * 60_000

/** The ids of all documents this officer can open. One request serves every link on a page. */
function useReadableDocuments(): Set<string> {
  const { side } = usePanel()
  const documents = useQuery({
    queryKey: ['documents', ''],
    queryFn: ({ signal }) => api.documents(null, signal),
    enabled: side === 'portal',
    staleTime: FIVE_MINUTES,
  })
  return new Set(documents.data?.items.map((document) => document.document_id))
}

/** The document's number and title, as a link if it can be opened. */
export function DocumentLink({ id, title }: { id: string; title: string | null }) {
  const readable = useReadableDocuments()
  const name = (
    <>
      <Ref>{id}</Ref> {title !== id && title}
    </>
  )
  if (!readable.has(id)) return <span title="Only the bank that issued this document can open it">{name}</span>
  return (
    <Link to={`/documents/${encodeURIComponent(id)}`} className="underline underline-offset-2">
      {name}
    </Link>
  )
}
