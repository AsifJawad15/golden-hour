// Small pieces of text that need care everywhere: city times, ids, Bangla.

import { Fragment } from 'react'
import { cityDay, cityTime, fullMoment, isBangla } from '../lib/format'

interface TimeProps {
  iso: string
  withDay?: boolean
  /** The moment our own server noted, not one on the city's clock, which runs faster. */
  ours?: boolean
}

/** HH:MM; the date shows on hover, or beside it where days can differ. */
export function CityTime({ iso, withDay = false, ours = false }: TimeProps) {
  return (
    <time
      dateTime={iso}
      title={`${fullMoment(iso)} ${ours ? 'on our own clock' : 'city time'}`}
      className="whitespace-nowrap"
    >
      {withDay && <span className="text-muted">{cityDay(iso)}, </span>}
      {cityTime(iso)}
    </time>
  )
}

/** An account, document or evidence id. Ids are compared letter by letter, so fixed width. */
export function Ref({ children }: { children: string }) {
  return <span className="font-mono text-[0.875em] whitespace-nowrap">{children}</span>
}

/** Two or three capitals, a dash and a number, also with digits hidden behind dots. */
const ID_IN_TEXT = /(\b[A-Z]{1,3}-[\w\u2022]+)/

/** A sentence whose ids never break over two lines, where they would be hard to compare. */
export function Sentence({ text }: { text: string }) {
  return text.split(ID_IN_TEXT).map((part, index) =>
    index % 2 ? (
      <span key={index} className="whitespace-nowrap">
        {part}
      </span>
    ) : (
      <Fragment key={index}>{part}</Fragment>
    ),
  )
}

/** Text from people or documents. Marks Bangla, so fonts and screen readers treat it right. */
export function Said({ text, className = '' }: { text: string; className?: string }) {
  return (
    <p lang={isBangla(text) ? 'bn' : undefined} className={`wrap-anywhere whitespace-pre-line ${className}`}>
      <Sentence text={text} />
    </p>
  )
}
