// Other cases whose stolen money reached the same account. Some belong to other banks only.

import { Link } from 'react-router'
import { usePanel } from '../../app/panel'
import { Icon } from '../../components/Icon'
import { Ref } from '../../components/Text'
import type { CaseLink } from '../../lib/types'

/** Lists them. A case of another bank is counted but not named and not linked. */
export function LinkedCases({ links }: { links: CaseLink[] }) {
  const { base } = usePanel()
  return (
    <ul className="divide-y divide-line rounded-md border border-line bg-surface">
      {links.map((link, index) => (
        <li key={link.case_id ?? index} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-4 py-3 sm:px-6">
          {link.visible && link.case_id ? (
            <Link to={`${base}/cases/${link.case_id}`} className="font-medium underline underline-offset-2">
              {link.title}
            </Link>
          ) : (
            <span className="flex items-center gap-2 text-muted">
              <Icon name="hidden" />
              {link.title}
            </span>
          )}
          <span className="text-sm text-muted">
            Same account: <Ref>{link.account_id}</Ref>
          </span>
        </li>
      ))}
    </ul>
  )
}
