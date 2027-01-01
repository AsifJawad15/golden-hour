// A document named in a case. It is a link only when this reader may open it: another bank's
// rules stay with that bank, and the admin panel has no library. So no link ever leads nowhere.

import { Link } from 'react-router'
import { usePanel } from '../../app/panel'
import { Ref } from '../../components/Text'

interface Props {
  id: string
  title: string | null
  canOpen: boolean
  /** The case it was used in. The link then shows the version that counted that night. */
  caseId: string | null
}

/** The document's number and title, as a link if it can be opened. */
export function DocumentLink({ id, title, canOpen, caseId }: Props) {
  const { side } = usePanel()
  const name = (
    <>
      <Ref>{id}</Ref> {title !== id && title}
    </>
  )
  if (!canOpen || side !== 'portal') {
    return <span title="Only the bank that issued this document can open it">{name}</span>
  }
  const version = caseId ? `?case=${encodeURIComponent(caseId)}` : ''
  return (
    <Link to={`/documents/${encodeURIComponent(id)}${version}`} className="underline underline-offset-2">
      {name}
    </Link>
  )
}
