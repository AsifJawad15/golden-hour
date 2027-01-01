// What the language models cost for one case: one number, and the calls behind it.

import { Icon } from '../../components/Icon'
import { Table, Td, Th } from '../../components/Table'
import { CityTime } from '../../components/Text'
import { plural, usd } from '../../lib/format'
import { llmPurpose } from '../../lib/labels'
import type { CaseDetail } from '../../lib/types'

/** The sum in large type; the single calls open on demand. */
export function CaseCost({ llm }: { llm: CaseDetail['llm'] }) {
  const failed = llm.calls.filter((call) => !call.ok).length
  return (
    <div className="space-y-2">
      <p className="text-2xl font-semibold">{usd(llm.cost_usd)}</p>
      {llm.calls.length === 0 ? (
        <p className="text-muted">No language model was needed for this case.</p>
      ) : (
        <details className="group">
          <summary className="inline-flex items-center gap-1.5 py-1 font-medium">
            <Icon name="chevron" className="transition-transform group-open:rotate-90" />
            {plural(llm.calls.length, 'call')}
            {failed > 0 && `, ${failed} failed`}
          </summary>
          <div className="mt-2">
            <Table
              label="Language model calls in this case"
              head={
                <>
                  <Th>Purpose</Th>
                  <Th className="max-sm:hidden">Model</Th>
                  <Th right className="max-sm:hidden">
                    Took
                  </Th>
                  <Th>Result</Th>
                  <Th right className="max-sm:hidden">
                    Time
                  </Th>
                  <Th right>Cost</Th>
                </>
              }
            >
              {llm.calls.map((call, index) => (
                <tr key={index}>
                  <Td>{llmPurpose(call.purpose)}</Td>
                  <Td className="text-muted max-sm:hidden">{call.model}</Td>
                  <Td right className="max-sm:hidden">
                    {(call.latency_ms / 1000).toFixed(1)} s
                  </Td>
                  <Td className={call.ok ? '' : 'font-medium text-red'}>{call.ok ? 'Answered' : 'Failed'}</Td>
                  <Td right className="max-sm:hidden">
                    <CityTime iso={call.at} ours />
                  </Td>
                  <Td right>{usd(call.cost_usd)}</Td>
                </tr>
              ))}
            </Table>
          </div>
        </details>
      )}
    </div>
  )
}
