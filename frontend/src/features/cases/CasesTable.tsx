// Cases as a table. The whole row leads to the case; the title is the real link, so it also
// works from the keyboard and in a new tab. On a phone the smaller columns move into the first.

import { Link } from 'react-router'
import { usePanel } from '../../app/panel'
import { Table, Td, Th } from '../../components/Table'
import { Tag } from '../../components/Tag'
import { CityTime, Sentence } from '../../components/Text'
import { taka, usd } from '../../lib/format'
import { bankName, caseKind, caseState, judgement } from '../../lib/labels'
import type { CaseRow } from '../../lib/types'
import { CaseFlags } from './CaseFlags'

/** One row per case. Admins also see what each case cost in model calls. */
export function CasesTable({ rows, label }: { rows: CaseRow[]; label: string }) {
  const { base, side } = usePanel()
  const showCost = side === 'admin'
  return (
    <Table
      label={label}
      head={
        <>
          <Th>Case</Th>
          <Th className="max-sm:hidden">State</Th>
          <Th className="hidden lg:table-cell">How sure</Th>
          <Th right>Reported</Th>
          <Th right className="max-sm:hidden">
            Frozen
          </Th>
          <Th className="hidden xl:table-cell">Banks</Th>
          <Th right className="hidden md:table-cell">
            Opened
          </Th>
          {showCost && (
            <Th right className="hidden md:table-cell">
              LLM cost
            </Th>
          )}
        </>
      }
    >
      {rows.map((row) => (
        <tr key={row.id} className="relative hover:bg-sunken">
          <Td className="w-full min-w-40">
            <Link
              to={`${base}/cases/${row.id}`}
              className="font-medium wrap-anywhere after:absolute after:inset-0 hover:underline"
            >
              <Sentence text={row.title || caseKind(row.kind)} />
            </Link>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted">
              {/* Every run starts again at K-1, so the run belongs to the number. */}
              <span className="font-mono">
                {row.run} {row.city_case_id}
              </span>
              <span>{caseKind(row.kind)}</span>
              {showCost && <span className="md:hidden">LLM cost {usd(row.llm_cost_usd)}</span>}
              <span className="sm:hidden">
                <Tag label={caseState(row)} />
              </span>
              <CaseFlags row={row} />
            </div>
          </Td>
          <Td className="max-sm:hidden">
            <Tag label={caseState(row)} />
          </Td>
          <Td className="hidden whitespace-nowrap lg:table-cell">{judgement(row).text}</Td>
          <Td right>
            {taka(row.stolen_amount)}
            {row.frozen_amount > 0 && (
              <span className="block text-sm font-medium text-blue sm:hidden">{taka(row.frozen_amount)} frozen</span>
            )}
          </Td>
          <Td right className={`max-sm:hidden ${row.frozen_amount > 0 ? 'font-medium text-blue' : 'text-muted'}`}>
            {taka(row.frozen_amount)}
          </Td>
          <Td className="hidden min-w-44 text-sm xl:table-cell">{row.banks.map(bankName).join(', ')}</Td>
          <Td right className="hidden md:table-cell">
            <CityTime iso={row.opened_at} withDay />
          </Td>
          {showCost && (
            <Td right className="hidden md:table-cell">
              {usd(row.llm_cost_usd)}
            </Td>
          )}
        </tr>
      ))}
    </Table>
  )
}
