// One case, from the headline to the smallest detail. The order follows an officer's
// questions: what happened, where is the money, how sure was the system and why, and what
// exactly did it do.

import { Link, useParams } from 'react-router'
import { usePanel } from '../../app/panel'
import { Section, usePageTitle } from '../../components/Page'
import { Empty, LiveStatus, Loaded } from '../../components/States'
import { plural } from '../../lib/format'
import type { CaseDetail } from '../../lib/types'
import { Accounts } from './Accounts'
import { CaseCost } from './CaseCost'
import { Corrections } from './Corrections'
import { Headline } from './Headline'
import { LinkedCases } from './LinkedCases'
import { Messages } from './Messages'
import { MoneyMap } from './MoneyMap'
import { useCase } from './queries'
import { FreezesTable } from '../freezes/FreezesTable'
import { SectionLinks } from './SectionLinks'
import { nothingStolen } from './story'
import { Timeline } from './Timeline'
import { Unsure } from './Unsure'

/** Loads a case and keeps it live. */
export function CasePage() {
  const { id = '' } = useParams()
  const { base } = usePanel()
  const query = useCase(id)
  usePageTitle(query.data?.title || 'Case')
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-6">
        <nav aria-label="Where you are" className="text-sm">
          <Link to={`${base}/cases`} className="text-muted underline underline-offset-2 hover:text-ink">
            All cases
          </Link>
          {query.data && (
            <span className="text-muted">
              {' / '}
              <Link
                to={`${base}/cases?q=${encodeURIComponent(query.data.run)}`}
                className="underline underline-offset-2 hover:text-ink"
                title="All cases of this run"
              >
                {query.data.run}
              </Link>
              {query.data.city_case_id && ` / ${query.data.city_case_id}`}
            </span>
          )}
        </nav>
        <LiveStatus query={query} />
      </div>
      {/* The key resets "new step" marks and open details when moving between linked cases. */}
      <Loaded query={query} lines={10}>
        {(detail) => <CaseView key={detail.id} detail={detail} />}
      </Loaded>
    </div>
  )
}

/** Lays out the sections of a loaded case and the links between them. */
function CaseView({ detail }: { detail: CaseDetail }) {
  const { side } = usePanel()
  // A request to lift a freeze moves no money of its own, so an empty map would only confuse.
  const showMap = detail.money_map.edges.length > 0 || detail.kind === 'THEFT'
  const corrections = detail.corrections.length + detail.corrections_used.length
  const sections = [
    ...(showMap ? [{ id: 'money', label: 'Where the money went' }] : []),
    { id: 'accounts', label: 'Accounts judged', count: detail.accounts.length },
    { id: 'steps', label: 'Every step', count: detail.steps.length },
    { id: 'messages', label: 'Messages', count: detail.messages.length },
    { id: 'freezes', label: 'Freezes', count: detail.freezes.length },
    ...(detail.links.length > 0 ? [{ id: 'linked', label: 'Linked cases', count: detail.links.length }] : []),
    { id: 'corrections', label: 'Corrections', count: corrections },
    { id: 'cost', label: 'LLM cost' },
  ]
  return (
    <div className="space-y-6">
      <Headline detail={detail} />
      <Unsure points={detail.unsure} />
      {/* The map gets the full width, so four steps of money fit on a projector without scrolling. */}
      {showMap && (
        <Section
          id="money"
          title="Where the money went"
          note={`Read from left to right. ${nothingStolen(detail) ? 'This is the payment that was reported.' : 'Only stolen money is shown.'}`}
        >
          <MoneyMap
            data={detail.money_map}
            accounts={detail.accounts}
            closed={detail.status === 'CLOSED'}
            nothingStolen={nothingStolen(detail)}
          />
        </Section>
      )}
      <div className="gap-10 pt-4 xl:grid xl:grid-cols-[minmax(0,1fr)_13rem]">
        <div className="min-w-0 space-y-10">
          <Section
            id="accounts"
            title="Accounts judged"
            note="Each sign counts for or against theft. Together they decide how sure the system is."
          >
            <Accounts detail={detail} />
          </Section>
          <Section id="steps" title="Every step" note="In the order it happened, in city time.">
            <Timeline steps={detail.steps} />
          </Section>
          <Section id="messages" title="Messages">
            <Messages detail={detail} />
          </Section>
          <Section
            id="freezes"
            title="Freezes"
            note={detail.freezes.length > 0 ? `${plural(detail.freezes.length, 'freeze')} in this case.` : undefined}
          >
            {detail.freezes.length > 0 ? (
              <FreezesTable rows={detail.freezes} linkToCase={false} />
            ) : (
              <Empty title="No freeze was made in this case">
                {detail.kind === 'RELEASE' && 'The freeze the customer asks about was made in an earlier case.'}
              </Empty>
            )}
          </Section>
          {detail.links.length > 0 && (
            <Section id="linked" title="Linked cases" note="Stolen money from these cases reached the same account.">
              <LinkedCases links={detail.links} />
            </Section>
          )}
          <Corrections detail={detail} canCorrect={side === 'portal'} />
          <Section id="cost" title="LLM cost" note="What the language models cost for this case, estimated from list prices.">
            <CaseCost llm={detail.llm} />
          </Section>
        </div>
        <SectionLinks sections={sections} />
      </div>
    </div>
  )
}
