// Freezes as a table, used on the freezes page and inside a case.

import { Link } from 'react-router'
import { usePanel } from '../../app/panel'
import { Table, Td, Th } from '../../components/Table'
import { Tag } from '../../components/Tag'
import { CityTime, Ref } from '../../components/Text'
import { taka } from '../../lib/format'
import { bankName, freezeKind, freezeStatus, HOLDING } from '../../lib/labels'
import type { FreezeRow } from '../../lib/types'
import { DocumentLink } from '../documents/DocumentLink'

/** One row per freeze. Inside a case the link to that case is left out. */
export function FreezesTable({ rows, linkToCase }: { rows: FreezeRow[]; linkToCase: boolean }) {
  const { base } = usePanel()
  return (
    <Table
      label="Freezes"
      head={
        <>
          <Th>Account</Th>
          <Th right>Amount</Th>
          <Th>State</Th>
          <Th className="hidden md:table-cell">Allowed by</Th>
          <Th right className="hidden sm:table-cell">
            Since
          </Th>
          {linkToCase && <Th className="max-sm:hidden">Case</Th>}
        </>
      }
    >
      {rows.map((freeze) => (
        <tr key={`${freeze.case_id} ${freeze.freeze_id}`}>
          <Td>
            <span className="font-medium">
              <Ref>{freeze.account_id}</Ref>
            </span>
            <span className="block text-sm text-muted">{bankName(freeze.bank)}</span>
            {linkToCase && (
              <Link to={`${base}/cases/${freeze.case_id}`} className="text-sm underline underline-offset-2 sm:hidden">
                Open case
              </Link>
            )}
          </Td>
          <Td right className={HOLDING.has(freeze.status) ? 'font-medium text-blue' : 'text-muted'}>
            {taka(freeze.amount)}
          </Td>
          <Td>
            <Tag label={freezeStatus(freeze.status)} />
            <span className="mt-1 block text-sm">
              <Ending freeze={freeze} />
            </span>
          </Td>
          <Td className="hidden md:table-cell">
            {freeze.basis ? (
              <DocumentLink
                id={freeze.basis}
                title={freeze.basis_title}
                canOpen={freeze.basis_can_open}
                caseId={freeze.case_id}
              />
            ) : (
              <span className="text-muted">Not recorded</span>
            )}
          </Td>
          <Td right className="hidden sm:table-cell">
            <CityTime iso={freeze.created_at} />
          </Td>
          {linkToCase && (
            <Td className="max-sm:hidden">
              <Link to={`${base}/cases/${freeze.case_id}`} className="whitespace-nowrap underline underline-offset-2">
                Open case
              </Link>
            </Td>
          )}
        </tr>
      ))}
    </Table>
  )
}

/** The kind of freeze and when it ends. Money under a temporary one is free again after that. */
function Ending({ freeze }: { freeze: FreezeRow }) {
  const kind = freezeKind(freeze.kind)
  if (freeze.status === 'RELEASED') return kind
  if (!freeze.expires_at) return freeze.kind === 'PERMANENT' ? `${kind}, no end` : kind
  return (
    <>
      {kind}, {HOLDING.has(freeze.status) ? 'ends' : 'ended'}{' '}
      <strong className="whitespace-nowrap">
        <CityTime iso={freeze.expires_at} withDay />
      </strong>
    </>
  )
}
