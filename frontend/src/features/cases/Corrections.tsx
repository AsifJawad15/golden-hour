// Where people teach the system: corrections officers made in this case, and earlier ones
// that changed how this case was judged.

import { useState } from 'react'
import { Link } from 'react-router'
import { usePanel } from '../../app/panel'
import { Button } from '../../components/Button'
import { Section } from '../../components/Page'
import { Empty } from '../../components/States'
import { CityTime, Ref, Said } from '../../components/Text'
import { verdictLabel } from '../../lib/labels'
import type { CaseDetail } from '../../lib/types'
import { CorrectionForm } from './CorrectionForm'

/** Both lists, and for officers the button that opens the form. */
export function Corrections({ detail, canCorrect }: { detail: CaseDetail; canCorrect: boolean }) {
  const { base } = usePanel()
  const [writing, setWriting] = useState(false)
  const nothing = detail.corrections.length === 0 && detail.corrections_used.length === 0
  return (
    <Section
      id="corrections"
      title="Corrections"
      note="When an officer says a decision was wrong, the system weighs similar cases differently from then on."
      aside={
        canCorrect && (
          <Button look="quiet" onClick={() => setWriting(true)}>
            Correct a decision
          </Button>
        )
      }
    >
      {nothing && <Empty title="No corrections in this case" />}
      <div className="space-y-4">
        {detail.corrections.length > 0 && (
          <ul className="divide-y divide-line rounded-md border border-line bg-surface">
            {detail.corrections.map((correction) => (
              <li key={correction.id} className="px-4 py-3 sm:px-6">
                <p className="font-medium">
                  {correction.account_id ? <Ref>{correction.account_id}</Ref> : 'The whole case'}
                  {': '}
                  {verdictLabel(correction.verdict).toLowerCase()}
                </p>
                <Said text={correction.reason} className="max-w-[80ch]" />
                <p className="mt-1 text-sm text-muted">
                  {correction.by}, <CityTime iso={correction.at} withDay ours />
                </p>
              </li>
            ))}
          </ul>
        )}
        {detail.corrections_used.length > 0 && (
          <div>
            <h3 className="mb-2 font-medium">Earlier corrections used here</h3>
            <ul className="divide-y divide-line rounded-md border border-line bg-surface">
              {detail.corrections_used.map((used, index) => (
                <li key={index} className="px-4 py-3 sm:px-6">
                  <Said text={used.reason} className="max-w-[80ch]" />
                  <p className="text-sm text-muted">
                    {verdictLabel(used.verdict)}. Effect here: {used.effect}{' '}
                    {used.from_case && (
                      <Link to={`${base}/cases/${used.from_case}`} className="underline underline-offset-2">
                        Open the earlier case
                      </Link>
                    )}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
      {writing && <CorrectionForm detail={detail} onClose={() => setWriting(false)} />}
    </Section>
  )
}
