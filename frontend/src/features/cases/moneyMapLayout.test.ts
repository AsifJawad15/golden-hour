// The promises the money map makes, checked without drawing anything.

import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { MoneyEdge, MoneyNode } from '../../lib/types.ts'
import { layoutMoneyMap } from './moneyMapLayout.ts'

/** An account for a test, with only the fields that matter there. */
const node = (id: string, bank: string, more: Partial<MoneyNode> = {}): MoneyNode => ({
  id,
  label: id,
  bank,
  role: 'SUSPECT',
  resting: 0,
  frozen: 0,
  ...more,
})
/** A transfer for a test, all of it stolen money. */
const edge = (from: string, to: string, amount: number): MoneyEdge => ({
  id: `${from}-${to}-${amount}`,
  from,
  to,
  amount,
  stolen_amount: amount,
  at: '2027-01-01T22:00:00+06:00',
})

/** The column position of an account on the finished map. */
const x = (map: ReturnType<typeof layoutMoneyMap>, id: string) =>
  map.cards.find((placed) => placed.card.node.id === id)?.x ?? NaN

test('money runs left to right, and the last account comes after everyone who paid it', () => {
  const map = layoutMoneyMap(
    { nodes: ['a', 'b', 'c'].map((id) => node(id, 'ONE')), edges: [edge('a', 'b', 5), edge('a', 'c', 2), edge('b', 'c', 5)] },
    1000,
  )
  assert.ok(x(map, 'a') < x(map, 'b') && x(map, 'b') < x(map, 'c'))
})

test('cash is a line on the account, not a place on the map', () => {
  const map = layoutMoneyMap(
    { nodes: [node('a', 'ONE'), node('CASH', 'CASH')], edges: [edge('a', 'CASH', 7)] },
    1000,
  )
  assert.deepEqual(map.cards.map((placed) => placed.card.cashedOut), [7])
  assert.equal(map.flows.length, 0)
})

test('money that comes back does not hang or push its sender to the right', () => {
  const map = layoutMoneyMap(
    { nodes: [node('a', 'ONE'), node('b', 'TWO')], edges: [edge('a', 'b', 9), edge('b', 'a', 3)] },
    1000,
  )
  assert.ok(x(map, 'a') < x(map, 'b'))
  assert.deepEqual(map.flows.map((flow) => flow.isReturn), [false, true])
  // It goes around the accounts, so its amount stands below all of them and inside the map.
  const lowest = Math.max(...map.cards.map((placed) => placed.y + placed.height))
  const label = map.flows[1]?.labelY ?? 0
  assert.ok(label > lowest && label < map.height)
})

test('several transfers between two accounts are one line with their sum', () => {
  const map = layoutMoneyMap(
    { nodes: [node('a', 'ONE'), node('b', 'TWO')], edges: [edge('a', 'b', 9), edge('a', 'b', 3)] },
    1000,
  )
  assert.deepEqual(map.flows.map((flow) => [flow.stolen, flow.transfers.length]), [[12, 2]])
})

test('no two accounts overlap, and everything fits the map', () => {
  const nodes = ['a', 'b', 'c', 'd', 'e', 'f'].map((id, index) =>
    node(id, index % 2 ? 'ONE' : 'TWO', { resting: 9, frozen: 4 }),
  )
  const edges = ['b', 'c', 'd', 'e'].map((id) => edge('a', id, 4)).concat(edge('b', 'f', 2), edge('a', 'f', 1))
  const map = layoutMoneyMap({ nodes, edges }, 1000)
  for (const one of map.cards) {
    assert.ok(one.y >= 0 && one.y + one.height <= map.height)
    for (const other of map.cards) {
      if (one === other || one.x !== other.x) continue
      assert.ok(one.y + one.height <= other.y || other.y + other.height <= one.y)
    }
  }
})

test('an empty map is empty', () => {
  const map = layoutMoneyMap({ nodes: [], edges: [] }, 1000)
  assert.equal(map.cards.length, 0)
})
