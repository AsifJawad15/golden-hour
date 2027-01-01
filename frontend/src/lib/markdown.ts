// Reads the small part of Markdown that bank documents use: headings, lists, tables, quotes,
// rules and bold. It returns plain data; components/Markdown.tsx turns that into elements, so
// nothing in a document can ever become markup of its own.

export interface ListItem {
  text: string
  children: Block[]
}

export type Block =
  | { type: 'heading'; level: number; text: string }
  | { type: 'paragraph'; text: string }
  | { type: 'quote'; text: string }
  | { type: 'list'; ordered: boolean; start: number; items: ListItem[] }
  | { type: 'table'; head: string[]; rows: string[][] }
  | { type: 'rule' }

const HEADING = /^(#{1,6})\s+(.*)$/
const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/
const ITEM = /^(\s*)(?:([-*+])|(\d+)[.)])\s+(.*)$/
const QUOTE = /^\s*>\s?(.*)$/
const TABLE_LINE = /^\s*\|.*\|\s*$/
const TABLE_DIVIDER = /^[\s|:-]+$/

/** The blocks of a document, in order. */
export function parseMarkdown(source: string): Block[] {
  return parseLines(source.replaceAll('\r\n', '\n').split('\n'))
}

/** Looks at the next line, decides what begins there, and lets that reader move on. */
function parseLines(lines: string[]): Block[] {
  const blocks: Block[] = []
  let at = 0
  while (at < lines.length) {
    const line = lines[at] ?? ''
    const heading = HEADING.exec(line)
    if (!line.trim()) {
      at += 1
    } else if (heading) {
      blocks.push({ type: 'heading', level: heading[1]?.length ?? 1, text: (heading[2] ?? '').trim() })
      at += 1
    } else if (RULE.test(line)) {
      blocks.push({ type: 'rule' })
      at += 1
    } else if (startsTable(lines, at)) {
      at = readTable(lines, at, blocks)
    } else if (QUOTE.test(line)) {
      at = readQuote(lines, at, blocks)
    } else if (ITEM.test(line)) {
      at = readList(lines, at, blocks)
    } else {
      at = readParagraph(lines, at, blocks)
    }
  }
  return blocks
}

/** A table is a line between bars with a line of dashes right below it. */
function startsTable(lines: string[], at: number): boolean {
  const divider = lines[at + 1] ?? ''
  return TABLE_LINE.test(lines[at] ?? '') && divider.includes('-') && TABLE_DIVIDER.test(divider)
}

/** The cells of one table line, without the outer bars. */
function cells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim())
}

/** Reads a table. This and the readers below return the first line they did not use. */
function readTable(lines: string[], start: number, out: Block[]): number {
  const head = cells(lines[start] ?? '')
  const rows: string[][] = []
  let at = start + 2
  for (; at < lines.length && TABLE_LINE.test(lines[at] ?? ''); at += 1) rows.push(cells(lines[at] ?? ''))
  out.push({ type: 'table', head, rows })
  return at
}

/** Joins the lines of a quote. */
function readQuote(lines: string[], start: number, out: Block[]): number {
  const text: string[] = []
  let at = start
  for (let match = QUOTE.exec(lines[at] ?? ''); match; match = QUOTE.exec(lines[at] ?? '')) {
    text.push(match[1] ?? '')
    at += 1
  }
  out.push({ type: 'quote', text: text.join('\n').trim() })
  return at
}

/** Joins lines until a blank one, or until something else begins. */
function readParagraph(lines: string[], start: number, out: Block[]): number {
  const text: string[] = []
  let at = start
  while (at < lines.length) {
    const line = lines[at] ?? ''
    const ends = !line.trim() || HEADING.test(line) || RULE.test(line) || ITEM.test(line) || QUOTE.test(line)
    if (at > start && (ends || startsTable(lines, at))) break
    text.push(line.trim())
    at += 1
  }
  out.push({ type: 'paragraph', text: text.join('\n') })
  return at
}

/** Lines indented deeper than the item's marker belong to that item, lists in lists included. */
function readList(lines: string[], start: number, out: Block[]): number {
  const first = ITEM.exec(lines[start] ?? '')
  const indent = first?.[1]?.length ?? 0
  const ordered = first?.[3] !== undefined
  const items: ListItem[] = []
  let inner: string[] = []
  let at = start

  /** Gives the lines collected so far to the item they belong to. */
  const closeItem = () => {
    const item = items.at(-1)
    if (item) item.children = parseLines(inner)
    inner = []
  }

  for (; at < lines.length; at += 1) {
    const line = lines[at] ?? ''
    const match = ITEM.exec(line)
    const depth = line.length - line.trimStart().length
    if (match && depth === indent && (match[3] !== undefined) === ordered) {
      closeItem()
      items.push({ text: (match[4] ?? '').trim(), children: [] })
    } else if (line.trim() && depth > indent) {
      inner.push(line.slice(Math.min(depth, indent + 2)))
    } else if (!line.trim() && continuesAfterBlank(lines, at, indent)) {
      inner.push('')
    } else {
      break
    }
  }
  closeItem()
  out.push({ type: 'list', ordered, start: Number(first?.[3] ?? 1), items })
  return at
}

/**
 * Whether a list goes on after a blank line: with another item, or with text indented under this
 * one.
 */
function continuesAfterBlank(lines: string[], at: number, indent: number): boolean {
  const next = lines.slice(at + 1).find((line) => line.trim())
  if (next === undefined) return false
  const depth = next.length - next.trimStart().length
  return depth > indent || (depth === indent && ITEM.test(next))
}

/** "pay **before** noon" -> plain and bold pieces, in order. */
export function splitBold(text: string): { text: string; bold: boolean }[] {
  return text
    .split(/(\*\*[^*]+?\*\*)/)
    .filter(Boolean)
    .map((part) =>
      part.length > 4 && part.startsWith('**') && part.endsWith('**')
        ? { text: part.slice(2, -2), bold: true }
        : { text: part, bold: false },
    )
}
