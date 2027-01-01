// Add a notice, or change one.

import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { SubmitEvent } from 'react'
import { Button } from '../../components/Button'
import { Field, FormError } from '../../components/Field'
import { Modal } from '../../components/Modal'
import { api } from '../../lib/api'
import { fieldText } from '../../lib/form'
import type { Notice } from '../../lib/types'

/** The same form for both. With a `notice` it changes that one, without it adds. */
export function NoticeForm({ notice, onClose }: { notice?: Notice; onClose: () => void }) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (form: { title: string; body: string }) =>
      notice ? api.editNotice(notice.id, form) : api.addNotice(form),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['notices'] })
      onClose()
    },
  })

  /** Sends the notice without spaces around it. */
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    save.mutate({ title: fieldText(form, 'title').trim(), body: fieldText(form, 'body').trim() })
  }

  return (
    <Modal title={notice ? 'Edit notice' : 'Add notice'} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Title">
          <input name="title" required maxLength={120} defaultValue={notice?.title} autoFocus />
        </Field>
        <Field label="Text" hint="Write it as you would tell a customer. Bangla and English both work.">
          <textarea name="body" required maxLength={2000} rows={6} defaultValue={notice?.body} />
        </Field>
        <FormError message={save.error?.message} />
        <div className="flex justify-end gap-2">
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={save.isPending}>
            {save.isPending ? 'Saving' : notice ? 'Save changes' : 'Add notice'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
