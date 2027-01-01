// Where everything on the money map goes. Pure arithmetic, apart from the drawing, so it can
// be tested. Money always runs left to right: an account stands one column after the last
// account that sent it stolen money. Inside a column, accounts of one bank share a box.

import type { MoneyEdge, MoneyMapData, MoneyNode } from '../../lib/types'

export const CARD_WIDTH = 204
const MIN_GAP = 112
const MAX_GAP = 240
const BOX_PAD = 8
const BOX_HEAD = 26
const BOX_GAP = 20
const PASSING_HEIGHT = 26
const CARD_BASE = 60
const ROW_HEIGHT = 22
/** Room beside and below the map for money that came back to an earlier account. */
const RETURN_SIDE = 24
const RETURN_BELOW = 56

/** What one account did with the stolen money, ready to be read as rows of text. */
export interface AccountCard {
  node: MoneyNode
  received: number
  sentOn: number
  cashedOut: number
  /** Stolen money that is in a suspect's account and not frozen. Always 0 for an honest one. */
  loose: number
}

export interface Placed {
  card: AccountCard
  x: number
  y: number
  height: number
}

export interface BankBox {
  bank: string | null
  x: number
  y: number
  width: number
  height: number
}

/** All money from one account to another: one line, however many transfers it took. */
export interface Flow {
  key: string
  from: string
  to: string
  stolen: number
  transfers: MoneyEdge[]
  /** True when the money went back to an earlier account. */
  isReturn: boolean
  path: string
  labelX: number
  labelY: number
}

export interface MapLayout {
  width: number
  height: number
  boxes: BankBox[]
  cards: Placed[]
  flows: Flow[]
}

/** True for the stand-in the server uses when money was taken out as cash. */
export function isCash(node: Pick<MoneyNode, 'id' | 'role' | 'bank'>): boolean {
  return [node.id, node.role, node.bank].includes('CASH')
}

/** How many lines of amounts a card shows, which decides its height. */
export function rowCount(card: AccountCard): number {
  return [card.received || card.sentOn, card.node.frozen, card.cashedOut, card.loose].filter(Boolean).length
}

interface Link {
  from: string
  to: string
  stolen: number
  transfers: MoneyEdge[]
}

/** Something that takes room in a column: an account, or a line passing through. */
interface Slot {
  key: string
  bank: string | null
  card: AccountCard | null
  before: string[] // keys of the slots to its left, used to keep lines short
}

/** The whole layout for a given width. Gaps stretch with the page; cards never shrink. */
export function layoutMoneyMap(data: MoneyMapData, available: number, nothingStolen = false): MapLayout {
  const cards = accountCards(data, nothingStolen)
  const links = joinTransfers(data, cards)
  const column = columnsOf([...cards.keys()], links)
  const columns = fillColumns(cards, links, column)
  const hasReturns = links.some((link) => goesBack(link, column))
  const side = hasReturns ? RETURN_SIDE : 0
  const spare = available - 2 * side - columns.length * boxWidth
  const gap = Math.min(MAX_GAP, Math.max(MIN_GAP, spare / Math.max(1, columns.length - 1)))
  const spots = place(columns, gap, side)
  return {
    width: 2 * side + columns.length * boxWidth + Math.max(0, columns.length - 1) * gap,
    height: spots.height + (hasReturns ? RETURN_BELOW : 0),
    boxes: spots.boxes,
    cards: spots.cards,
    flows: links.map((link) => route(link, column, spots)),
  }
}

const boxWidth = CARD_WIDTH + 2 * BOX_PAD

/** True when a link leads to the same or an earlier column. */
const goesBack = (link: Link, column: Map<string, number>) =>
  (column.get(link.to) ?? 0) <= (column.get(link.from) ?? 0)

/** Cash is not a place, so it is not a card: each account says what left it as cash. */
function accountCards(data: MoneyMapData, nothingStolen: boolean): Map<string, AccountCard> {
  const cash = new Set(data.nodes.filter(isCash).map((node) => node.id)).add('CASH')
  const cards = new Map<string, AccountCard>()
  for (const node of data.nodes) {
    if (cash.has(node.id)) continue
    /** The stolen part of several transfers together. */
    const total = (edges: MoneyEdge[]) => edges.reduce((sum, edge) => sum + edge.stolen_amount, 0)
    const out = data.edges.filter((edge) => edge.from === node.id)
    cards.set(node.id, {
      node,
      received: total(data.edges.filter((edge) => edge.to === node.id)),
      sentOn: total(out.filter((edge) => !cash.has(edge.to))),
      cashedOut: total(out.filter((edge) => cash.has(edge.to))),
      loose: node.role === 'INNOCENT' || nothingStolen ? 0 : Math.max(0, node.resting - node.frozen),
    })
  }
  return cards
}

/** Merges transfers between the same two accounts into one link. */
function joinTransfers(data: MoneyMapData, cards: Map<string, AccountCard>): Link[] {
  const links = new Map<string, Link>()
  for (const edge of data.edges) {
    if (!cards.has(edge.from) || !cards.has(edge.to) || edge.from === edge.to) continue
    const key = `${edge.from} ${edge.to}`
    const link = links.get(key) ?? { from: edge.from, to: edge.to, stolen: 0, transfers: [] }
    link.stolen += edge.stolen_amount
    link.transfers.push(edge)
    links.set(key, link)
  }
  return [...links.values()]
}

/** Longest way from the start, leaving out links that would lead back to an earlier account. */
function columnsOf(ids: string[], links: Link[]): Map<string, number> {
  const onward = new Map<string, string[]>()
  const state = new Map<string, 'open' | 'done'>()
  const order: string[] = []
  /**
   * Walks onward from one account. An account still "open" is on the way here, so a link to it
   * would close a circle and is left out.
   */
  const visit = (id: string) => {
    state.set(id, 'open')
    for (const link of links) {
      if (link.from !== id || state.get(link.to) === 'open') continue
      onward.set(id, [...(onward.get(id) ?? []), link.to])
      if (!state.has(link.to)) visit(link.to)
    }
    state.set(id, 'done')
    order.unshift(id)
  }
  const reached = new Set(links.map((link) => link.to))
  const starts = [...ids.filter((id) => !reached.has(id)), ...ids]
  for (const id of starts) if (!state.has(id)) visit(id)

  const column = new Map(ids.map((id) => [id, 0]))
  for (const id of order) {
    for (const next of onward.get(id) ?? []) {
      column.set(next, Math.max(column.get(next) ?? 0, (column.get(id) ?? 0) + 1))
    }
  }
  return column
}

/** Puts every account into its column and notes which slots stand before it. */
function fillColumns(cards: Map<string, AccountCard>, links: Link[], column: Map<string, number>): Slot[][] {
  const size = Math.max(0, ...column.values()) + 1
  const columns: Slot[][] = Array.from({ length: size }, () => [])
  const slots = new Map<string, Slot>()
  for (const [id, card] of cards) {
    const slot: Slot = { key: id, bank: card.node.bank, card, before: [] }
    slots.set(id, slot)
    columns[column.get(id) ?? 0]?.push(slot)
  }
  // A line that skips columns gets a free lane in each, so it never runs behind an account.
  for (const link of links) {
    let previous = link.from
    for (let at = (column.get(link.from) ?? 0) + 1; at < (column.get(link.to) ?? 0); at += 1) {
      const key = passingKey(link, at)
      columns[at]?.push({ key, bank: null, card: null, before: [previous] })
      previous = key
    }
    if ((column.get(link.to) ?? 0) > (column.get(link.from) ?? 0)) slots.get(link.to)?.before.push(previous)
  }
  return sortColumns(columns)
}

/** Names the free lane of a link in one of the columns it skips. */
const passingKey = (link: Pick<Link, 'from' | 'to'>, at: number) => `${link.from} ${link.to} ${at}`

/** Keep each account near the accounts that paid it, and accounts of one bank together. */
function sortColumns(columns: Slot[][]): Slot[][] {
  const rank = new Map<string, number>()
  return columns.map((slots) => {
    /** Where a slot would like to stand: the average height of what comes before it. */
    const wish = (slot: Slot) => {
      const ranks = slot.before.map((key) => rank.get(key) ?? 0.5)
      return ranks.length ? ranks.reduce((sum, value) => sum + value, 0) / ranks.length : 0.5
    }
    /** Accounts of one bank form a group; a passing line stands alone. */
    const groupOf = (slot: Slot) => (slot.card ? `bank ${slot.bank}` : slot.key)
    const groups = new Map<string, Slot[]>()
    for (const slot of slots) groups.set(groupOf(slot), [...(groups.get(groupOf(slot)) ?? []), slot])
    /** The average wish of a group, used to order the groups. */
    const mean = (group: Slot[]) => group.reduce((sum, slot) => sum + wish(slot), 0) / group.length
    const sorted = [...groups.values()]
      .sort((a, b) => mean(a) - mean(b))
      .flatMap((group) => group.sort((a, b) => wish(a) - wish(b)))
    sorted.forEach((slot, index) => rank.set(slot.key, (index + 0.5) / sorted.length))
    return sorted
  })
}

interface Spot {
  left: number
  right: number
  y: number
}

interface Spots {
  height: number
  boxes: BankBox[]
  cards: Placed[]
  /** Left edge, right edge and middle height of every slot. */
  at: Map<string, Spot>
}

/** Gives every slot its position. Each column is centred on the tallest one. */
function place(columns: Slot[][], gap: number, side: number): Spots {
  const spots: Spots = { height: 0, boxes: [], cards: [], at: new Map() }
  const heights = columns.map(columnHeight)
  spots.height = Math.max(0, ...heights)
  columns.forEach((slots, index) => {
    const x = side + index * (boxWidth + gap)
    let y = (spots.height - (heights[index] ?? 0)) / 2
    let box: BankBox | null = null
    slots.forEach((slot, position) => {
      const startsBox = slot.card !== null && !sameBox(slots[position - 1], slot)
      if (position > 0) y += startsBox || !slot.card ? BOX_GAP : BOX_PAD
      if (!slot.card) {
        spots.at.set(slot.key, { left: x, right: x + boxWidth, y: y + PASSING_HEIGHT / 2 })
        y += PASSING_HEIGHT
        box = null
        return
      }
      if (startsBox || !box) {
        box = { bank: slot.bank, x, y, width: boxWidth, height: BOX_HEAD }
        spots.boxes.push(box)
        y += BOX_HEAD
      }
      const height = cardHeight(slot.card)
      spots.cards.push({ card: slot.card, x: x + BOX_PAD, y, height })
      spots.at.set(slot.key, { left: x + BOX_PAD, right: x + BOX_PAD + CARD_WIDTH, y: y + height / 2 })
      y += height
      box.height = y + BOX_PAD - box.y
      if (!sameBox(slot, slots[position + 1])) y += BOX_PAD
    })
  })
  return spots
}

/** The height of a card: its two fixed lines and one per amount. */
const cardHeight = (card: AccountCard) => CARD_BASE + ROW_HEIGHT * rowCount(card)

/** True when two neighbours share a bank box. */
const sameBox = (a: Slot | undefined, b: Slot | undefined) => Boolean(a?.card && b?.card && a.bank === b.bank)

/** The height a column will need. Adds the same spaces as `place` does. */
function columnHeight(slots: Slot[]): number {
  return slots.reduce((height, slot, position) => {
    const startsBox = slot.card !== null && !sameBox(slots[position - 1], slot)
    const space = position === 0 ? 0 : startsBox || !slot.card ? BOX_GAP : BOX_PAD
    const frame = (startsBox ? BOX_HEAD : 0) + (slot.card && !sameBox(slot, slots[position + 1]) ? BOX_PAD : 0)
    return height + space + frame + (slot.card ? cardHeight(slot.card) : PASSING_HEIGHT)
  }, 0)
}

/** Draws one link as a curve, through the free lanes of any columns it skips. */
function route(link: Link, column: Map<string, number>, spots: Spots): Flow {
  const from = spots.at.get(link.from)
  const to = spots.at.get(link.to)
  const flow: Flow = { key: `${link.from} ${link.to}`, ...link, isReturn: false, path: '', labelX: 0, labelY: 0 }
  if (!from || !to) return flow
  if (goesBack(link, column)) return { ...flow, isReturn: true, ...returnPath(from, to, spots.height) }

  const stops = [from]
  for (let at = (column.get(link.from) ?? 0) + 1; at < (column.get(link.to) ?? 0); at += 1) {
    const lane = spots.at.get(passingKey(link, at))
    if (lane) stops.push(lane)
  }
  // The line ends just before the card, so the arrow's tip touches it.
  stops.push({ ...to, left: to.left - 3 })
  stops.slice(1).forEach((stop, index) => {
    const start = stops[index] ?? from
    const middle = (start.right + stop.left) / 2
    flow.path += `${index === 0 ? 'M' : 'L'}${start.right} ${start.y} C${middle} ${start.y} ${middle} ${stop.y} ${stop.left} ${stop.y} `
  })
  // The label sits on the last stretch, next to the account the money reached.
  const before = stops.at(-2) ?? from
  return { ...flow, labelX: (before.right + to.left) / 2, labelY: (before.y + to.y) / 2 }
}

/** Leads money back around the map: down beside the sender, along the bottom, up beside the receiver. */
function returnPath(from: Spot, to: Spot, mapHeight: number): Pick<Flow, 'path' | 'labelX' | 'labelY'> {
  const bend = 10
  const right = from.right + BOX_PAD + bend
  const left = to.left - BOX_PAD - bend
  const low = mapHeight + RETURN_BELOW / 2
  const path = [
    `M${from.right} ${from.y} H${right - bend} Q${right} ${from.y} ${right} ${from.y + bend}`,
    `V${low - bend} Q${right} ${low} ${right - bend} ${low}`,
    `H${left + bend} Q${left} ${low} ${left} ${low - bend}`,
    `V${to.y + bend} Q${left} ${to.y} ${left + bend} ${to.y} H${to.left - 3}`,
  ].join(' ')
  return { path, labelX: (left + right) / 2, labelY: low }
}
