// The sentence an officer reads first must match the numbers.

import assert from 'node:assert/strict'
import { test } from 'node:test'
import { hasLoss, heldForNow, receivedBy, story, tally } from './story.ts'

const row = {
  kind: 'THEFT',
  status: 'CLOSED',
  outcome: 'PARTIAL',
  stolen_amount: 90_000,
  frozen_amount: 60_000,
  cashed_out_amount: 20_000,
}
/** Turns unbreakable spaces into ordinary ones, to compare sentences. */
const plain = (text: string) => text.replaceAll('\u00a0', ' ')

test('a closed case says what was not recovered', () => {
  assert.equal(
    plain(story(row)),
    '90,000 Tk was reported stolen. 60,000 Tk is frozen, 20,000 Tk was taken out as cash and 10,000 Tk was not recovered.',
  )
})

test('an open case says what is still moving', () => {
  const open = { ...row, status: 'OPEN', outcome: null, frozen_amount: 0, cashed_out_amount: 0 }
  assert.equal(plain(story(open)), '90,000 Tk was reported stolen. Nothing is frozen yet and 90,000 Tk is still moving.')
})

test('freezing more than was stolen never shows a negative rest', () => {
  assert.equal(tally({ ...row, frozen_amount: 95_000 }).rest, 0)
})

test('money that a bank may still let go is not called safe', () => {
  const good = { amount: 35_000, kind: 'PERMANENT', status: 'ACTIVE' }
  const short = { amount: 25_000, kind: 'TEMPORARY', status: 'ACTIVE' }
  assert.equal(heldForNow(row, [good, short]), 25_000)
  assert.equal(heldForNow(row, [good, { ...good, status: 'UNDER_REVIEW' }]), 35_000)
  assert.equal(heldForNow(row, [good, { ...short, status: 'LAPSED' }]), 0)
  assert.equal(heldForNow(row, [{ ...short, amount: 99_000 }]), 60_000, 'never more than what is frozen')
})

test('a refused release says the money stays frozen', () => {
  const refused = { ...row, kind: 'RELEASE', outcome: 'RELEASE_REFUSED', frozen_amount: 5_000 }
  assert.match(plain(story(refused)), /5,000 Tk stays frozen/)
})

test('a rejected report never speaks of stolen money', () => {
  const rejected = { ...row, outcome: 'REJECTED', frozen_amount: 0, cashed_out_amount: 0 }
  assert.doesNotMatch(story(rejected), /stolen|recovered/)
  assert.equal(hasLoss(rejected), false)
})

test('what an account received comes from the map, unless its shortened number is not unique', () => {
  /** An account on the map, as the server would send it. */
  const node = (id: string, label: string) => ({ id, label, bank: 'ONE', role: 'INNOCENT', resting: 0, frozen: 0 })
  const edge = { id: 'e', from: 'n1', to: 'n2', amount: 9, stolen_amount: 7, at: '2027-01-01T22:00:00+06:00' }
  assert.equal(receivedBy({ nodes: [node('n1', 'a'), node('n2', 'b')], edges: [edge] }, 'b'), 7)
  assert.equal(receivedBy({ nodes: [node('n1', 'b'), node('n2', 'b')], edges: [edge] }, 'b'), null)
})
