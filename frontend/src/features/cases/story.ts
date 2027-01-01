// The case in two sentences: where the money is, and how it ended. Written from the numbers,
// so the sentence and the money bar can never disagree.

import { taka } from '../../lib/format.ts'
import type { CaseRow, FreezeRow, MoneyMapData } from '../../lib/types'

export interface Tally {
  stolen: number
  frozen: number
  cashedOut: number
  /** Stolen money that is neither frozen nor cashed out. */
  rest: number
  /** What that rest means: still moving while the case is open, otherwise not recovered. */
  restLabel: string
}

type Money = Pick<CaseRow, 'kind' | 'status' | 'outcome' | 'stolen_amount' | 'frozen_amount' | 'cashed_out_amount'>

/** Splits the stolen sum into frozen, cashed out and the rest. */
export function tally(row: Money): Tally {
  const open = row.status !== 'CLOSED'
  return {
    stolen: row.stolen_amount,
    frozen: row.frozen_amount,
    cashedOut: row.cashed_out_amount,
    rest: Math.max(0, row.stolen_amount - row.frozen_amount - row.cashed_out_amount),
    restLabel: open ? 'Still moving' : 'Not recovered',
  }
}

/**
 * How much of the frozen money may still get away: a temporary freeze runs out, one under review
 * needs a new confirmation, and one that is starting holds nothing yet.
 */
export function heldForNow(row: Money, freezes: Pick<FreezeRow, 'amount' | 'kind' | 'status'>[]): number {
  const unsafe = freezes.filter(
    ({ kind, status }) =>
      status === 'STARTING' || status === 'UNDER_REVIEW' || (status === 'ACTIVE' && kind === 'TEMPORARY'),
  )
  return Math.min(
    row.frozen_amount,
    unsafe.reduce((sum, freeze) => sum + freeze.amount, 0),
  )
}

/** True when the report was not a theft, so no screen may call its money stolen. */
export const nothingStolen = (row: Pick<CaseRow, 'outcome'>): boolean => row.outcome === 'REJECTED'

/**
 * Whether to split the sum into frozen, cashed out and the rest. A rejected report lost
 * nothing, and the money of a duplicate is counted in the other case.
 */
export const hasLoss = (row: Money): boolean =>
  row.stolen_amount > 0 && !nothingStolen(row) && row.outcome !== 'DUPLICATE'

/**
 * How much of the followed money reached an account, or null when that can't be told: two
 * shortened account numbers of another bank can look the same.
 */
export function receivedBy(map: MoneyMapData, accountId: string): number | null {
  const nodes = map.nodes.filter((node) => node.label === accountId)
  const [only] = nodes
  if (!only || nodes.length > 1) return null
  return map.edges.filter((edge) => edge.to === only.id).reduce((sum, edge) => sum + edge.stolen_amount, 0)
}

/** The sentence under the title, for every kind and ending of a case. */
export function story(row: Money): string {
  if (row.kind === 'RELEASE') return releaseStory(row)
  const { stolen, frozen, cashedOut, rest } = tally(row)
  if (row.outcome === 'REJECTED') {
    const report = stolen > 0 ? `A report about ${taka(stolen)} was checked.` : 'The report was checked.'
    // A bank can refuse to lift a freeze. Then the page must not claim that nobody is frozen.
    const freeze =
      frozen > 0
        ? `${taka(frozen)} is still frozen by mistake, and an officer must release it.`
        : 'Nobody\u2019s money is frozen for it.'
    return `${report} The bank records do not support it. ${freeze}`
  }
  if (row.outcome === 'DUPLICATE') return 'Another case already covers this money.'
  if (stolen === 0) return row.status === 'CLOSED' ? 'No stolen money was found.' : 'No stolen money found so far.'

  const open = row.status !== 'CLOSED'
  const parts = [
    frozen > 0 ? `${taka(frozen)} is frozen` : open ? 'nothing is frozen yet' : 'nothing could be frozen',
    cashedOut > 0 && `${taka(cashedOut)} was taken out as cash`,
    rest > 0 && (open ? `${taka(rest)} is still moving` : `${taka(rest)} was not recovered`),
  ].filter((part) => part !== false)
  return `${taka(stolen)} was reported stolen. ${sentence(parts)}`
}

/** The sentence for a case about lifting a freeze, where "stolen" makes no sense. */
function releaseStory({ status, outcome, frozen_amount }: Money): string {
  const amount = frozen_amount > 0 ? taka(frozen_amount) : 'The money'
  if (outcome === 'RELEASED') return 'A customer asked for frozen money back. The freeze was wrong and has been released.'
  if (outcome === 'RELEASE_REFUSED') return `A customer asked for frozen money back. ${amount} stays frozen.`
  if (status === 'CLOSED') return 'A customer asked for frozen money back.'
  return 'A customer asks for frozen money back. The system is checking whether the freeze was right.'
}

/** ["a", "b", "c"] -> "A, b and c." */
function sentence(parts: string[]): string {
  const text = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : (parts[0] ?? '')
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`
}
