// Shows a bank document. Builds React elements from parsed data, so text stays text.

import { Fragment, useMemo, type ReactNode } from 'react'
import { isBangla } from '../lib/format'
import { parseMarkdown, splitBold, type Block } from '../lib/markdown'

/** Shows a whole document. Parsing is remembered, because the page refreshes often. */
export function Markdown({ source }: { source: string }) {
  const blocks = useMemo(() => parseMarkdown(source), [source])
  return <div className="max-w-[72ch] space-y-4">{renderAll(blocks)}</div>
}

/** The language to announce for a piece of text. Documents mix Bangla and English. */
const lang = (text: string) => (isBangla(text) ? 'bn' : undefined)

/** Turns a list of blocks into elements, also inside list items. */
function renderAll(blocks: Block[]): ReactNode {
  return blocks.map((block, index) => <BlockView key={index} block={block} />)
}

/** Picks the element for one block. */
function BlockView({ block }: { block: Block }) {
  switch (block.type) {
    case 'heading':
      return <Heading level={block.level} text={block.text} />
    case 'paragraph':
      return (
        <p lang={lang(block.text)} className="whitespace-pre-line">
          <Inline text={block.text} />
        </p>
      )
    case 'quote':
      return (
        <blockquote lang={lang(block.text)} className="border-l-2 border-line-strong pl-4 whitespace-pre-line text-muted">
          <Inline text={block.text} />
        </blockquote>
      )
    case 'rule':
      return <hr className="border-line" />
    case 'list':
      return <ListView block={block} />
    case 'table':
      return <TableView block={block} />
  }
}

/** The page already has an h1, so a document's own headings start one level lower. */
function Heading({ level, text }: { level: number; text: string }) {
  const Tag = level === 1 ? 'h2' : level === 2 ? 'h3' : 'h4'
  const size = level === 1 ? 'text-xl' : level === 2 ? 'pt-3 text-lg' : 'pt-1'
  return (
    <Tag lang={lang(text)} className={`font-semibold ${size}`}>
      <Inline text={text} />
    </Tag>
  )
}

/** A numbered or plain list. Numbered ones keep the number they started with. */
function ListView({ block }: { block: Extract<Block, { type: 'list' }> }) {
  const items = block.items.map((item, index) => (
    <li key={index} lang={lang(item.text)} className="pl-1">
      <Inline text={item.text} />
      {item.children.length > 0 && <div className="mt-1.5 space-y-1.5">{renderAll(item.children)}</div>}
    </li>
  ))
  return block.ordered ? (
    <ol start={block.start} className="list-decimal space-y-1.5 pl-6">
      {items}
    </ol>
  ) : (
    <ul className="list-disc space-y-1.5 pl-5">{items}</ul>
  )
}

/** A table that scrolls by itself when it is wider than the page. */
function TableView({ block }: { block: Extract<Block, { type: 'table' }> }) {
  return (
    <div className="overflow-x-auto">
      <table className="border-collapse text-left">
        <thead>
          <tr>
            {block.head.map((cell, index) => (
              <th key={index} scope="col" lang={lang(cell)} className="border border-line bg-sunken px-3 py-1.5 font-medium">
                <Inline text={cell} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, index) => (
            <tr key={index}>
              {row.map((cell, column) => (
                <td key={column} lang={lang(cell)} className="border border-line px-3 py-1.5 align-top">
                  <Inline text={cell} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** One line of text with its bold parts. */
function Inline({ text }: { text: string }) {
  return splitBold(text).map((part, index) =>
    part.bold ? <strong key={index}>{part.text}</strong> : <Fragment key={index}>{part.text}</Fragment>,
  )
}
