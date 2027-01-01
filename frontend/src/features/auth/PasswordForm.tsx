// Changing one's own password, in a dialog that opens from the top bar.

import { useMutation } from '@tanstack/react-query'
import { useState, type SubmitEvent } from 'react'
import { Button } from '../../components/Button'
import { Field, FormError } from '../../components/Field'
import { Modal } from '../../components/Modal'
import { api } from '../../lib/api'
import { fieldText } from '../../lib/form'
import type { Me } from '../../lib/types'

/** Asks for the old password once and the new one twice, then says what has changed. */
export function PasswordForm({ me, onClose }: { me: Me; onClose: () => void }) {
  const [mismatch, setMismatch] = useState(false)
  const change = useMutation({ mutationFn: api.changePassword })

  /** Compares the two new passwords here, so a typing error never reaches the server. */
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const next = fieldText(form, 'new')
    const same = next === fieldText(form, 'repeat')
    setMismatch(!same)
    if (same) change.mutate({ current: fieldText(form, 'current'), new: next })
  }

  if (change.isSuccess) {
    return (
      <Modal title="Password changed" onClose={onClose}>
        <p role="status">Use the new password from now on. All your other browsers were signed out.</p>
        <div className="mt-5 flex justify-end">
          <Button onClick={onClose}>Done</Button>
        </div>
      </Modal>
    )
  }

  return (
    <Modal title="Change password" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <p className="text-muted">
          For {me.name}, <span className="wrap-anywhere">{me.email}</span>
        </p>
        {/* Lets a password manager know which account this is. */}
        <input type="text" name="username" autoComplete="username" value={me.email} readOnly hidden />
        <Field label="Current password">
          <input name="current" type="password" autoComplete="current-password" required maxLength={128} autoFocus />
        </Field>
        <Field label="New password" hint="At least 10 characters.">
          <input name="new" type="password" autoComplete="new-password" required minLength={10} maxLength={128} />
        </Field>
        <Field label="Repeat new password" error={mismatch ? 'The two new passwords are not the same.' : null}>
          <input
            name="repeat"
            type="password"
            autoComplete="new-password"
            required
            maxLength={128}
            onChange={() => setMismatch(false)}
          />
        </Field>
        <FormError message={change.error?.message} />
        <div className="flex justify-end gap-2">
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={change.isPending}>
            {change.isPending ? 'Saving' : 'Change password'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
