// What the language models cost: in total, by model, by kind of work and by case.

import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { Figures } from '../../components/Figures'
import { Page, Section } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { Table, Td, Th } from '../../components/Table'
import { api } from '../../lib/api'
import { count, usd } from '../../lib/format'
import { llmPurpose } from '../../lib/labels'
import { SLOW_MS } from '../../lib/queries'
import type { CostLine, Costs } from '../../lib/types'

/** The total, then the same money split three ways. */
export function CostsPage() {
  const costs = useQuery({
    queryKey: ['costs'],
    queryFn: ({ signal }) => api.costs(signal),
    refetchInterval: SLOW_MS,
  })
  return (
    <Page
      title="LLM cost"
      intro="Estimated from the tokens each call used and the list price of its model."
      live={costs}
    >
      <Loaded query={costs}>
        {(data) =>
          data.calls === 0 ? (
            <Empty title="No language model has been used yet" />
          ) : (
            <div className="space-y-10">
              <Totals costs={data} />
              <div className="grid gap-10 lg:grid-cols-2">
                <Section id="by-model" title="By model">
                  <Lines
                    label="Cost by model"
                    first="Model"
                    rows={data.by_model.map((line) => ({
                      ...line,
                      key: line.model,
                      name: line.model,
                      note: `${count(line.input_tokens)} tokens in, ${count(line.output_tokens)} out${line.failed ? `, ${count(line.failed)} failed` : ''}`,
                    }))}
                  />
                </Section>
                <Section id="by-purpose" title="By kind of work">
                  <Lines
                    label="Cost by kind of work"
                    first="Work"
                    rows={data.by_purpose.map((line) => ({ ...line, key: line.purpose, name: llmPurpose(line.purpose) }))}
                  />
                </Section>
              </div>
              <Section id="by-case" title="By case" note="The most expensive cases first.">
                {data.by_case.length > 0 ? (
                  <Lines
                    label="Cost by case"
                    first="Case"
                    rows={data.by_case.map((line) => ({
                      ...line,
                      key: line.case_id,
                      name: (
                        <Link to={`/admin/cases/${line.case_id}`} className="underline underline-offset-2">
                          {line.title}
                        </Link>
                      ),
                    }))}
                  />
                ) : (
                  <Empty title="No case has used a language model yet" />
                )}
              </Section>
            </div>
          )
        }
      </Loaded>
    </Page>
  )
}

/** What was spent on cases, and what belongs to no single case. */
function Totals({ costs }: { costs: Costs }) {
  const cases = costs.by_case.length
  const inCases = costs.total_usd - costs.shared_usd
  return (
    <Figures
      items={[
        { label: 'Total', value: usd(costs.total_usd), note: `${count(costs.calls)} calls` },
        { label: 'For cases', value: usd(inCases), note: `${count(cases)} cases used a model` },
        {
          label: 'Shared by all cases',
          value: usd(costs.shared_usd),
          note: 'Bank documents and questions without a case',
        },
      ]}
    />
  )
}

interface Line extends CostLine {
  key: string
  name: ReactNode
  note?: string
}

/** One of the splits as a table. */
function Lines({ label, first, rows }: { label: string; first: string; rows: Line[] }) {
  return (
    <Table
      label={label}
      head={
        <>
          <Th>{first}</Th>
          <Th right>Calls</Th>
          <Th right>Cost</Th>
        </>
      }
    >
      {rows.map((row) => (
        <tr key={row.key}>
          <Td className="w-full wrap-anywhere">
            {row.name}
            {row.note && <span className="block text-sm text-muted">{row.note}</span>}
          </Td>
          <Td right>{count(row.calls)}</Td>
          <Td right className="font-medium">
            {usd(row.cost_usd)}
          </Td>
        </tr>
      ))}
    </Table>
  )
}
