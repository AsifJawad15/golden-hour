// What the document reader must understand, and what it must leave alone.

import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseMarkdown, splitBold } from './markdown.ts'

test('headings, paragraphs and rules', () => {
  assert.deepEqual(parseMarkdown('# Title\n\nOne\ntwo\n\n---\n## Part'), [
    { type: 'heading', level: 1, text: 'Title' },
    { type: 'paragraph', text: 'One\ntwo' },
    { type: 'rule' },
    { type: 'heading', level: 2, text: 'Part' },
  ])
})

test('a table keeps its cells in order', () => {
  assert.deepEqual(parseMarkdown('| Day | Hours |\n|---|---|\n| Monday | 9 to 2 |'), [
    { type: 'table', head: ['Day', 'Hours'], rows: [['Monday', '9 to 2']] },
  ])
})

test('a list inside a list belongs to its item', () => {
  const [list] = parseMarkdown('1. First\n   - inner\n2. Second')
  assert.ok(list?.type === 'list' && list.ordered)
  assert.deepEqual(
    list.items.map((item) => [item.text, item.children.length]),
    [['First', 1], ['Second', 0]],
  )
})

test('blank lines between items do not split a list', () => {
  const blocks = parseMarkdown('- a\n\n- b\n\nAfter')
  assert.deepEqual(blocks.map((block) => block.type), ['list', 'paragraph'])
})

test('markup in a document stays text', () => {
  assert.deepEqual(parseMarkdown('<img src=x onerror=alert(1)>'), [
    { type: 'paragraph', text: '<img src=x onerror=alert(1)>' },
  ])
})

test('every text ends, even with stray marks', () => {
  for (const text of ['|', '| a |', '**', '- ', '>', '#', '   - a\n- b', '1) x\n- y\n  z']) parseMarkdown(text)
})

test('bold pieces', () => {
  assert.deepEqual(splitBold('pay **before** noon'), [
    { text: 'pay ', bold: false },
    { text: 'before', bold: true },
    { text: ' noon', bold: false },
  ])
})
