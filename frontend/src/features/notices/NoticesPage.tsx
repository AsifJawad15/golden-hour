// The bank's own short notices. Officers add, change and remove them, and the AI uses them in
// its very next answer.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '../../components/Button'
import { FormError } from '../../components/Field'
import { Icon } from '../../components/Icon'
import { Modal } from '../../components/Modal'
import { Page } from '../../components/Page'
import { Empty, Loaded } from '../../components/States'
import { CityTime, Said } from '../../components/Text'
import { api } from '../../lib/api'
import { SLOW_MS } from '../../lib/queries'
import type { Notice } from '../../lib/types'
import { NoticeForm } from './NoticeForm'

type Open = { kind: 'add' } | { kind: 'edit'; notice: Notice } | { kind: 'remove'; notice: Notice } | null

/** The list, and the one dialog that is open, if any. */
export function NoticesPage() {
  const [open, setOpen] = useState<Open>(null)
  const notices = useQuery({
    queryKey: ['notices'],
    queryFn: ({ signal }) => api.notices(signal),
    refetchInterval: SLOW_MS,
  })
  /** Closes whichever dialog is open. */
  const close = () => setOpen(null)

  return (
    <Page
      title="Notices"
      intro="The AI uses these at once to answer customers' questions, for example about new opening hours. A notice can never allow a freeze; only a bank document can."
      live={notices}
      actions={
        <Button onClick={() => setOpen({ kind: 'add' })}>
          <Icon name="plus" />
          Add notice
        </Button>
      }
    >
      <Loaded query={notices}>
        {({ items }) =>
          items.length === 0 ? (
            <Empty title="No notices yet">
              Add one when something changes that customers ask about, such as opening hours or a closed branch.
            </Empty>
          ) : (
            <ul className="divide-y divide-line rounded-md border border-line bg-surface">
              {items.map((notice) => (
                <li key={notice.id} id={notice.id} className="p-4 target:bg-blue-soft sm:px-6">
                  <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
                    <h2 className="font-semibold wrap-anywhere">{notice.title}</h2>
                    <div className="flex gap-2">
                      <Button look="quiet" aria-label={`Edit ${notice.title}`} onClick={() => setOpen({ kind: 'edit', notice })}>
                        Edit
                      </Button>
                      <Button
                        look="quiet"
                        aria-label={`Remove ${notice.title}`}
                        onClick={() => setOpen({ kind: 'remove', notice })}
                      >
                        Remove
                      </Button>
                    </div>
                  </div>
                  <Said text={notice.body} className="mt-1 max-w-[80ch]" />
                  <p className="mt-2 text-sm text-muted">
                    {notice.updated_at === notice.created_at ? 'Added' : 'Changed'}{' '}
                    <CityTime iso={notice.updated_at} withDay ours />, by {notice.by}
                  </p>
                </li>
              ))}
            </ul>
          )
        }
      </Loaded>
      {open?.kind === 'add' && <NoticeForm onClose={close} />}
      {open?.kind === 'edit' && <NoticeForm notice={open.notice} onClose={close} />}
      {open?.kind === 'remove' && <RemoveNotice notice={open.notice} onClose={close} />}
    </Page>
  )
}

/** Asks before removing, and says what removing does to the AI's answers. */
function RemoveNotice({ notice, onClose }: { notice: Notice; onClose: () => void }) {
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: () => api.removeNotice(notice.id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['notices'] })
      onClose()
    },
  })
  return (
    <Modal title="Remove this notice?" onClose={onClose}>
      <p>
        The AI stops using &ldquo;{notice.title}&rdquo; in its answers at once. Answers it already gave stay as they are.
      </p>
      <div className="mt-4">
        <FormError message={remove.error?.message} />
      </div>
      <div className="mt-4 flex justify-end gap-2">
        <Button look="quiet" onClick={onClose} autoFocus>
          Keep it
        </Button>
        <Button look="danger" busy={remove.isPending} onClick={() => remove.mutate()}>
          {remove.isPending ? 'Removing' : 'Remove notice'}
        </Button>
      </div>
    </Modal>
  )
}
