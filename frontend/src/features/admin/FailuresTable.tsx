// Failures as a table, used on the failures page and, shortened, on the admin overview.

import { Table, Td, Th } from '../../components/Table'
import { CityTime } from '../../components/Text'
import { count } from '../../lib/format'
import { failurePlace, withoutCodes } from '../../lib/labels'
import type { FailureRow } from '../../lib/types'

/** One row per failure. Inner codes are turned into words on the way. */
export function FailuresTable({ rows, label }: { rows: FailureRow[]; label: string }) {
  return (
    <Table
      label={label}
      head={
        <>
          <Th>When</Th>
          <Th>What failed</Th>
          <Th className="hidden sm:table-cell">Run</Th>
          <Th right>Tries</Th>
        </>
      }
    >
      {rows.map((failure, index) => (
        <tr key={index}>
          <Td>
            <CityTime iso={failure.at} withDay ours />
          </Td>
          <Td className="w-full wrap-anywhere">
            <span className="block font-medium">{failurePlace(failure.where)}</span>
            {withoutCodes(failure.what)}
          </Td>
          <Td className="hidden font-mono whitespace-nowrap text-muted sm:table-cell">{failure.run ?? 'None'}</Td>
          <Td right>{count(failure.attempts)}</Td>
        </tr>
      ))}
    </Table>
  )
}
