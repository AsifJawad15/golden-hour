// The case step by step: when, what, why, on which documents and evidence, and with what
// result. The filter lives in the address, and steps that arrive while you watch are marked.

import { useParams, useSearchParams } from 'react-router'
import { Icon } from '../../components/Icon'
import { Empty } from '../../components/States'
import { Tag } from '../../components/Tag'
import { CityTime, Ref, Said, Sentence } from '../../components/Text'
import { bankName, STEP_KINDS, stepKind, stepResult, stepStatus } from '../../lib/labels'
import type { CaseStep, DocumentRef } from '../../lib/types'
import { useArrivals } from '../../lib/useArrivals'
import { DocumentLink } from '../documents/DocumentLink'

const PARAM = 'steps'
const LONG = 180

interface Filter {
  key: string
  label: string
  fits: (step: CaseStep) => boolean
}

/** True when the step, or anything in it, was not certain. */
const isUnsure = (step: CaseStep) => step.status === 'UNSURE' || step.unsure.length > 0

/** Only filters that would show something, in the order a case usually runs. */
function filtersFor(steps: CaseStep[]): Filter[] {
  const order = Object.keys(STEP_KINDS)
  /** The place of a kind in the filter row; kinds we don't know come last. */
  const rank = (kind: string) => (order.includes(kind) ? order.indexOf(kind) : order.length)
  const kinds = [...new Set(steps.map((step) => step.kind))].sort((a, b) => rank(a) - rank(b))
  return [
    { key: '', label: 'All steps', fits: () => true },
    { key: 'unsure', label: 'Not sure', fits: isUnsure },
    { key: 'failed', label: 'Failed', fits: (step: CaseStep) => step.status === 'FAILED' },
    ...kinds.map((kind) => ({ key: kind, label: stepKind(kind), fits: (step: CaseStep) => step.kind === kind })),
  ].filter((filter) => steps.some(filter.fits))
}

/** The filter buttons and the steps that fit the chosen one. */
export function Timeline({ steps }: { steps: CaseStep[] }) {
  const [params, setParams] = useSearchParams()
  const isNew = useArrivals(steps.map((step) => step.id))
  if (steps.length === 0) return <Empty title="No steps yet">The first step appears here in a moment.</Empty>

  const filters = filtersFor(steps)
  const chosen = filters.find((filter) => filter.key === (params.get(PARAM) ?? '')) ?? filters[0]
  const shown = steps.filter((step) => chosen?.fits(step))

  /** Puts the filter into the address without moving the page. */
  function choose(key: string) {
    setParams(
      (current) => {
        if (key) current.set(PARAM, key)
        else current.delete(PARAM)
        return current
      },
      { replace: true, preventScrollReset: true },
    )
  }

  return (
    <div>
      <div role="group" aria-label="Show only" className="mb-4 flex flex-wrap gap-1.5">
        {filters.map((filter) => (
          <button
            key={filter.key}
            type="button"
            aria-pressed={filter === chosen}
            onClick={() => choose(filter.key)}
            className="min-h-8 rounded-sm border border-line-strong bg-surface px-2.5 text-sm hover:bg-sunken aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-surface"
          >
            {filter.label} <span className="opacity-75">{steps.filter(filter.fits).length}</span>
          </button>
        ))}
      </div>
      <ol className="divide-y divide-line rounded-md border border-line bg-surface">
        {shown.map((step) => (
          <StepView key={step.id} step={step} isNew={isNew(step.id)} />
        ))}
      </ol>
    </div>
  )
}

/** One step. "Done" is not shown, so waiting, failed and unsure steps stand out. */
function StepView({ step, isNew }: { step: CaseStep; isNew: boolean }) {
  const status = stepStatus(step.status)
  return (
    <li className={`grid gap-x-5 gap-y-1 p-4 sm:grid-cols-[3.25rem_minmax(0,1fr)] sm:px-6 ${isNew ? 'just-arrived' : ''}`}>
      <div className="font-medium">
        <CityTime iso={step.city_at} />
        {isNew && <span className="ml-2 text-sm text-blue sm:ml-0 sm:block">New</span>}
      </div>
      <div className="min-w-0 space-y-1.5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h3 className="font-semibold wrap-anywhere">
            <Sentence text={step.title} />
          </h3>
          {step.status !== 'OK' && (
            <Tag
              label={status}
              {...(status.tone === 'amber' ? { icon: 'unsure' as const } : status.tone === 'red' ? { icon: 'alert' as const } : {})}
            />
          )}
          <span className="text-sm text-muted">
            {stepKind(step.kind)}
            {step.bank && `, ${bankName(step.bank)}`}
          </span>
        </div>
        {step.reason && <Line term="Why">{step.reason}</Line>}
        {step.result && <Line term="Result">{stepResult(step.result)}</Line>}
        {step.unsure.length > 0 && <Line term="Not sure">{step.unsure.join(' ')}</Line>}
        {step.documents.length > 0 && <Documents documents={step.documents} />}
        {step.evidence.length > 0 && (
          <div className="flex flex-wrap gap-x-3 text-sm text-muted">
            <span>Evidence</span>
            {step.evidence.map((id) => (
              <Ref key={id}>{id}</Ref>
            ))}
          </div>
        )}
        {step.detail && <Detail text={step.detail} />}
      </div>
    </li>
  )
}

/** A word such as "Why" and the sentence that answers it. */
function Line({ term, children }: { term: string; children: string }) {
  return (
    <div className="grid max-w-[85ch] gap-x-3 sm:grid-cols-[4.5rem_minmax(0,1fr)]">
      <span className="text-sm leading-[1.6] text-muted">{term}</span>
      <Said text={children} />
    </div>
  )
}

/** Short details stand open; long ones wait behind one line, so the steps stay scannable. */
function Detail({ text }: { text: string }) {
  if (text.length <= LONG) return <Said text={text} className="max-w-[85ch] text-muted" />
  return (
    <details className="group">
      <summary className="inline-flex items-center gap-1 text-sm font-medium">
        <Icon name="chevron" className="size-3.5! transition-transform group-open:rotate-90" />
        Details
      </summary>
      <Said text={text} className="mt-1 max-w-[85ch] text-muted" />
    </details>
  )
}

/** The bank documents a step rests on. */
function Documents({ documents }: { documents: DocumentRef[] }) {
  const { id: caseId = null } = useParams()
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1">
      {documents.map(({ id, title, can_open }) => (
        <li key={id} className="flex items-start gap-1.5">
          <Icon name="file" className="mt-1 text-muted" />
          <DocumentLink id={id} title={title} canOpen={can_open} caseId={caseId} />
        </li>
      ))}
    </ul>
  )
}
