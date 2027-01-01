// An officer says which decision was wrong, and why. It changes nothing in this case; the
// system uses it when it judges similar accounts later.

import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { SubmitEvent } from 'react'
import { Button } from '../../components/Button'
import { Field, FormError } from '../../components/Field'
import { Modal } from '../../components/Modal'
import { api } from '../../lib/api'
import { fieldText } from '../../lib/form'
import { roleLabel, verdictLabel } from '../../lib/labels'
import type { CaseDetail, Verdict } from '../../lib/types'
import { useMe } from '../auth/useMe'
import { nothingStolen } from './story'

const VERDICTS: Verdict[] = ['SHOULD_NOT_FREEZE', 'SHOULD_FREEZE']

/** The form in a dialog. It closes once the case page shows the new correction. */
export function CorrectionForm({ detail, onClose }: { detail: CaseDetail; onClose: () => void }) {
  const bank = useMe().data?.bank
  const queryClient = useQueryClient()
  // Other banks' accounts are shortened here, and judging them is for their own officers.
  const accounts = detail.accounts.filter((account) => account.bank === bank && account.role !== 'VICTIM')
  const save = useMutation({
    mutationFn: (form: { account_id: string | null; verdict: Verdict; reason: string }) => api.correct(detail.id, form),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['case', 'portal', detail.id] })
      onClose()
    },
  })

  /** Sends the correction. An empty account means the whole case. */
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    save.mutate({
      account_id: fieldText(form, 'account') || null,
      verdict: fieldText(form, 'verdict') as Verdict,
      reason: fieldText(form, 'reason').trim(),
    })
  }

  return (
    <Modal title="Correct a decision" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Which account" hint="You can correct decisions about your own bank's accounts, or about the case.">
          <select name="account" defaultValue={accounts[0]?.account_id ?? ''}>
            {accounts.map((account) => (
              <option key={account.account_id} value={account.account_id}>
                {account.account_id} ({roleLabel(account.role, nothingStolen(detail)).text.toLowerCase()})
              </option>
            ))}
            <option value="">The whole case</option>
          </select>
        </Field>
        <fieldset>
          <legend className="mb-1 font-medium">What was right</legend>
          {VERDICTS.map((verdict) => (
            <label key={verdict} className="flex min-h-9 items-center gap-2.5">
              <input type="radio" name="verdict" value={verdict} required className="size-4 accent-ink" />
              {verdictLabel(verdict)}
            </label>
          ))}
        </fieldset>
        <Field label="Why" hint="Name what you know and the system could not see. Later cases rest on this sentence.">
          <textarea name="reason" required minLength={5} maxLength={1000} rows={4} />
        </Field>
        <FormError message={save.error?.message} />
        <div className="flex justify-end gap-2">
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={save.isPending}>
            {save.isPending ? 'Saving' : 'Save correction'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
