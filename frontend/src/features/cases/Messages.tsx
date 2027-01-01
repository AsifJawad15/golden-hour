// What people wrote, what the system understood, and what it told them and the bank.

import { Icon } from '../../components/Icon'
import { Empty } from '../../components/States'
import { CityTime, Said } from '../../components/Text'
import { bankName, languageName } from '../../lib/labels'
import type { CaseDetail, CaseMessage } from '../../lib/types'

/** The callers' messages first, then our own answers. */
export function Messages({ detail }: { detail: CaseDetail }) {
  const answers = [
    { title: 'What the caller was told', text: detail.message_to_caller },
    { title: 'Report to the bank', text: detail.report_to_bank },
  ].filter((answer) => answer.text)
  if (detail.messages.length === 0 && answers.length === 0) return <Empty title="No messages in this case" />
  return (
    <div className="divide-y divide-line rounded-md border border-line bg-surface">
      {detail.messages.map((message) => (
        <MessageView key={message.id} message={message} />
      ))}
      {answers.map((answer) => (
        <article key={answer.title} className="p-4 sm:px-6">
          <h3 className="font-semibold">{answer.title}</h3>
          <Said text={answer.text ?? ''} className="mt-1 max-w-[80ch]" />
        </article>
      ))}
    </div>
  )
}

/** One message, or the reason why this reader can't see its words. */
function MessageView({ message }: { message: CaseMessage }) {
  const language = languageName(message.language)
  return (
    <article className="p-4 sm:px-6">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h3 className="font-semibold">{message.customer_name ?? 'Name hidden'}</h3>
        <span className="text-sm text-muted">
          <CityTime iso={message.at} />, customer of {bankName(message.bank)}
          {language && `, wrote in ${language}`}
        </span>
      </div>
      {message.text !== null ? (
        <Said text={message.text} className="mt-1 max-w-[80ch] border-l-2 border-line-strong pl-3" />
      ) : (
        <p className="mt-1 flex items-start gap-2 text-muted">
          <Icon name="hidden" className="mt-1" />
          {message.hidden_reason ?? 'The text of this message is hidden.'}
        </p>
      )}
      {message.claim_summary && (
        <p className="mt-2 max-w-[80ch]">
          <span className="text-sm text-muted">The system understood: </span>
          {message.claim_summary}
        </p>
      )}
      {message.files.length > 0 && (
        <p className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
          {message.files.map((file, index) => (
            <span key={`${file} ${index}`} className="inline-flex items-center gap-1.5 wrap-anywhere">
              <Icon name="file" className="text-muted" />
              {file}
            </span>
          ))}
        </p>
      )}
    </article>
  )
}
