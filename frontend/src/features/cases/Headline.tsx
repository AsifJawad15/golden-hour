// The first ten seconds of a case: what was reported, how it stands, where the money is and
// how sure the system was.

import type { ReactNode } from 'react'
import { Tag } from '../../components/Tag'
import { CityTime, Said, Sentence } from '../../components/Text'
import { duration, plural, taka, usd } from '../../lib/format'
import { bankName, caseKind, caseState, judgement, judgementPoints, judgementSentence } from '../../lib/labels'
import type { CaseDetail } from '../../lib/types'
import { MoneyBar } from './MoneyBar'
import { hasLoss, heldForNow, story, tally } from './story'

/** The top block of a case page, down to who may see what and the LLM cost. */
export function Headline({ detail }: { detail: CaseDetail }) {
  const money = tally(detail)
  const points = judgementPoints(detail)
  return (
    <header className="rounded-md border border-line bg-surface">
      <div className="space-y-3 p-4 sm:p-6">
        <div className="flex flex-wrap items-center gap-2">
          <Tag label={caseState(detail)} />
          {detail.urgent && <Tag label={{ text: 'Urgent', tone: 'red' }} icon="alert" />}
          <span className="text-sm text-muted">{caseKind(detail.kind)}</span>
        </div>
        <h1 className="max-w-[56ch] text-2xl leading-tight font-semibold wrap-anywhere sm:text-3xl">
          <Sentence text={detail.title} />
        </h1>
        <p className="max-w-[75ch] text-lg">{story(detail)}</p>
        {hasLoss(detail) ? (
          <MoneyBar tally={money} forNow={heldForNow(detail, detail.freezes)} />
        ) : (
          money.stolen > 0 && (
            <dl>
              <dt className="text-sm text-muted">Reported</dt>
              <dd className="text-xl font-semibold">{taka(money.stolen)}</dd>
            </dl>
          )
        )}
      </div>

      <dl className="grid gap-x-8 gap-y-4 border-t border-line p-4 sm:px-6 md:grid-cols-2 xl:grid-cols-[1.7fr_1fr_1.2fr_auto]">
        <Fact term="What was reported">
          <Said text={detail.summary || 'No summary yet.'} />
        </Fact>
        <Fact term="How sure the system was">
          <p className="flex flex-wrap items-center gap-2">
            <Tag label={judgement(detail)} {...(detail.band === 'MIDDLE' ? { icon: 'unsure' as const } : {})} />
            {points && <span>{points}</span>}
          </p>
          <p className="mt-1 text-sm text-muted">{judgementSentence(detail)}</p>
        </Fact>
        <Fact term="When and where">
          <p>
            Opened <CityTime iso={detail.opened_at} />
            {detail.closed_at ? (
              <>
                , closed <CityTime iso={detail.closed_at} /> after {duration(detail.opened_at, detail.closed_at)}
              </>
            ) : (
              ', still open'
            )}
          </p>
          <p className="mt-1 text-sm text-muted">
            {detail.caller_bank && `Reported to ${bankName(detail.caller_bank)}. `}
            Banks involved: {detail.banks.map(bankName).join(', ')}.
          </p>
        </Fact>
        <Fact term="LLM cost of this case">
          <p className="text-xl font-semibold">{usd(detail.llm_cost_usd)}</p>
          <p className="mt-1 text-sm text-muted">
            <a href="#cost" className="underline underline-offset-2">
              {plural(detail.llm.calls.length, 'model call')}
            </a>
          </p>
        </Fact>
      </dl>
      {detail.visibility_note && (
        <p className="border-t border-line px-4 py-3 text-sm text-muted sm:px-6">{detail.visibility_note}</p>
      )}
    </header>
  )
}

/** A small heading with its answer. */
function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt className="mb-1 text-sm text-muted">{term}</dt>
      <dd>{children}</dd>
    </div>
  )
}
