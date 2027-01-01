// The way the stolen money took, drawn by hand in SVG. Accounts are real links on top of the
// drawing, so they can be read, focused and followed to the evidence below.
// The same transfers also stand in a table, for small screens and for screen readers.

import { useMemo } from 'react'
import { Icon, type IconName } from '../../components/Icon'
import { Empty } from '../../components/States'
import { Table, Td, Th } from '../../components/Table'
import { CityTime, Ref } from '../../components/Text'
import { cityTime, plural, taka } from '../../lib/format'
import { bankName, roleLabel } from '../../lib/labels'
import type { CaseAccount, MoneyMapData } from '../../lib/types'
import { useWidth } from '../../lib/useWidth'
import { accountAnchor } from './accountAnchor'
import { CARD_WIDTH, isCash, layoutMoneyMap, type AccountCard, type Flow, type MapLayout } from './moneyMapLayout'

interface Props {
  data: MoneyMapData
  accounts: CaseAccount[]
  closed: boolean
  /** The report was not a theft: the same map, without the word stolen. */
  nothingStolen: boolean
}

/** Measures the page, lays the map out for that width and draws it. */
export function MoneyMap({ data, accounts, closed, nothingStolen }: Props) {
  const [frame, width] = useWidth<HTMLDivElement>()
  const layout = useMemo(() => layoutMoneyMap(data, width - 2, nothingStolen), [data, width, nothingStolen])
  const judged = useMemo(() => new Set(accounts.map((account) => account.account_id)), [accounts])

  if (layout.cards.length === 0) {
    return (
      <div ref={frame}>
        <Empty title="No stolen money to follow">
          {closed ? 'The system found no transfer that carried stolen money.' : 'The map appears once a transfer is found.'}
        </Empty>
      </div>
    )
  }
  return (
    <div className="space-y-3">
      {layout.width > width && width > 0 && (
        <p className="text-sm text-muted">The map is wider than the screen. Move it sideways to follow the money.</p>
      )}
      <div ref={frame} className="overflow-x-auto rounded-md" tabIndex={0} role="group" aria-label="Map of the money">
        <div className="relative" style={{ width: layout.width, height: layout.height }}>
          {layout.boxes.map((box) => (
            <div
              key={`${box.bank} ${box.x} ${box.y}`}
              className="absolute rounded-md bg-sunken px-2 pt-1 text-sm font-medium text-muted"
              style={{ left: box.x, top: box.y, width: box.width, height: box.height }}
            >
              {bankName(box.bank)}
            </div>
          ))}
          <Lines layout={layout} />
          {layout.cards.map(({ card, x, y, height }) => (
            <CardView
              key={card.node.id}
              card={card}
              closed={closed}
              nothingStolen={nothingStolen}
              linked={judged.has(card.node.label)}
              style={{ left: x, top: y, width: CARD_WIDTH, height }}
            />
          ))}
        </div>
      </div>
      <Transfers data={data} nothingStolen={nothingStolen} />
    </div>
  )
}

/** The flows between accounts. Labels come after all lines, so no line crosses a number. */
function Lines({ layout }: { layout: MapLayout }) {
  const largest = Math.max(1, ...layout.flows.map((flow) => flow.stolen))
  return (
    <svg
      aria-hidden="true"
      width={layout.width}
      height={layout.height}
      className="pointer-events-none absolute inset-0 overflow-visible"
    >
      <defs>
        <marker id="arrow" viewBox="0 0 8 8" refX="5" refY="4" markerWidth="11" markerHeight="11" markerUnits="userSpaceOnUse" orient="auto">
          <path d="M0 0 8 4 0 8z" className="fill-ink" />
        </marker>
      </defs>
      {layout.flows.map((flow) => (
        <path
          key={flow.key}
          d={flow.path}
          className="fill-none stroke-ink"
          // Thicker lines carried more of the money; the thinnest still has to be seen.
          strokeWidth={1.25 + 2.75 * (flow.stolen / largest)}
          markerEnd="url(#arrow)"
          // Dashes set apart money that went back to an earlier account.
          strokeDasharray={flow.isReturn ? '6 4' : undefined}
        />
      ))}
      {layout.flows.map((flow) => (
        <FlowLabel key={flow.key} flow={flow} />
      ))}
    </svg>
  )
}

/** How much flowed, and when, or how many transfers it took. */
function FlowLabel({ flow }: { flow: Flow }) {
  const [first] = flow.transfers
  const when = flow.transfers.length > 1 ? plural(flow.transfers.length, 'transfer') : first ? cityTime(first.at) : ''
  return (
    <g transform={`translate(${flow.labelX} ${flow.labelY})`} textAnchor="middle" className="fill-ink">
      {/* A halo in the page colour keeps the words readable on top of the line. */}
      <g className="stroke-bg" strokeWidth="6" strokeLinejoin="round" style={{ paintOrder: 'stroke' }}>
        <text y="-7" fontSize="14" fontWeight="600">
          {taka(flow.stolen)}
        </text>
        <text y="17" fontSize="13">
          {when}
        </text>
      </g>
    </g>
  )
}

interface CardProps {
  card: AccountCard
  closed: boolean
  nothingStolen: boolean
  linked: boolean
  style: { left: number; top: number; width: number; height: number }
}

/** One account on the map: what came in, what is frozen, what left. A link if we judged it. */
function CardView({ card, closed, nothingStolen, linked, style }: CardProps) {
  const { node } = card
  const role = roleLabel(node.role, nothingStolen)
  const body = (
    <>
      <span className="flex h-6 items-center font-mono text-[0.9375rem] font-medium">{node.label}</span>
      <span className={`flex h-5 items-center text-sm ${role.tone === 'red' ? 'text-red' : role.tone === 'green' ? 'text-green' : 'text-muted'}`}>
        {role.text}
      </span>
      {/* One line for the sum that came in, or that was taken from the victim. */}
      {card.received > 0 ? (
        <Row label="Received" amount={card.received} />
      ) : (
        card.sentOn > 0 && <Row label="Sent" amount={card.sentOn} />
      )}
      {node.frozen > 0 && <Row icon="frozen" label="Frozen" amount={node.frozen} ink="font-medium text-blue" />}
      {card.cashedOut > 0 && <Row icon="cash" label="Taken as cash" amount={card.cashedOut} ink="font-medium text-red" />}
      {card.loose > 0 && <Row icon="moving" label={closed ? 'Left here' : 'Not frozen'} amount={card.loose} ink="font-medium" />}
    </>
  )
  const look = `absolute block rounded-sm border bg-surface px-2.5 py-1.5 ${node.frozen > 0 ? 'border-blue' : 'border-line-strong'}`
  return linked ? (
    <a href={`#${accountAnchor(node.label)}`} className={`${look} hover:bg-blue-soft`} style={style}>
      {body}
    </a>
  ) : (
    <div className={look} style={style}>
      {body}
    </div>
  )
}

interface RowProps {
  label: string
  amount: number
  icon?: IconName
  ink?: string
}

/** One line on a card: words on the left, the amount on the right. */
function Row({ label, amount, icon, ink = '' }: RowProps) {
  return (
    <span className={`flex h-[22px] items-center justify-between text-sm ${ink}`}>
      <span className="flex items-center gap-1">
        {icon && <Icon name={icon} className="size-3.5!" />}
        {label}
      </span>
      <span>{taka(amount)}</span>
    </span>
  )
}

/** The same transfers as a table, in the order they happened. */
function Transfers({ data, nothingStolen }: { data: MoneyMapData; nothingStolen: boolean }) {
  const nodes = new Map(data.nodes.map((node) => [node.id, node]))
  /** An account with its bank, or the word Cash. */
  const place = (id: string) => {
    const node = nodes.get(id)
    if (!node || isCash(node)) return 'Cash'
    return (
      <>
        <Ref>{node.label}</Ref> <span className="text-sm text-muted max-sm:block">{bankName(node.bank)}</span>
      </>
    )
  }
  const edges = [...data.edges].sort((a, b) => a.at.localeCompare(b.at))
  return (
    <details className="group">
      <summary className="inline-flex items-center gap-1.5 py-1 font-medium">
        <Icon name="chevron" className="transition-transform group-open:rotate-90" />
        {edges.length === 1 ? 'The transfer as a table' : `All ${edges.length} transfers as a table`}
      </summary>
      <div className="mt-2">
        <Table
          label={nothingStolen ? 'The reported transfers, in order' : 'Transfers that carried stolen money, in order'}
          head={
            <>
              <Th>Time</Th>
              <Th>From</Th>
              <Th>To</Th>
              <Th right>{nothingStolen ? 'Reported part' : 'Stolen part'}</Th>
              <Th right className="max-sm:hidden">
                Whole transfer
              </Th>
            </>
          }
        >
          {edges.map((edge) => (
            <tr key={edge.id}>
              <Td>
                <CityTime iso={edge.at} />
              </Td>
              <Td>{place(edge.from)}</Td>
              <Td>{place(edge.to)}</Td>
              <Td right className="font-medium">
                {taka(edge.stolen_amount)}
              </Td>
              <Td right className="max-sm:hidden">
                {taka(edge.amount)}
              </Td>
            </tr>
          ))}
        </Table>
      </div>
    </details>
  )
}
