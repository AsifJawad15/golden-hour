// A plain, readable table. Columns that matter less are hidden on narrow screens by the
// page that uses it (`hidden md:table-cell`); what is left never needs sideways scrolling.

import type { ReactNode } from 'react'

/** The frame, the heading row and a hidden caption for screen readers. */
export function Table({ label, head, children }: { label: string; head: ReactNode; children: ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-md border border-line bg-surface">
      <table className="w-full border-collapse text-left">
        <caption className="sr-only">{label}</caption>
        <thead className="border-b border-line text-sm text-muted">
          <tr>{head}</tr>
        </thead>
        <tbody className="divide-y divide-line">{children}</tbody>
      </table>
    </div>
  )
}

interface CellProps {
  children?: ReactNode
  className?: string
  right?: boolean
}

/** A column heading. Amounts stand on the right. */
export function Th({ children, className = '', right = false }: CellProps) {
  return (
    <th scope="col" className={`px-3 py-2 font-medium whitespace-nowrap ${right ? 'text-right' : ''} ${className}`}>
      {children}
    </th>
  )
}

/** A cell. Right-hand cells never wrap, so amounts stay whole. */
export function Td({ children, className = '', right = false }: CellProps) {
  return (
    <td className={`px-3 py-2.5 align-top ${right ? 'text-right whitespace-nowrap' : ''} ${className}`}>
      {children}
    </td>
  )
}
