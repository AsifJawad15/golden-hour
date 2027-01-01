// An officer asks for access to their bank's portal. Nothing opens until an admin approves.

import { useMutation } from '@tanstack/react-query'
import type { SubmitEvent } from 'react'
import { Link } from 'react-router'
import { Button } from '../../components/Button'
import { Field, FormError } from '../../components/Field'
import { api } from '../../lib/api'
import { fieldText } from '../../lib/form'
import { BANKS, bankName } from '../../lib/labels'
import { AuthFrame } from './AuthFrame'

/** The request form, and after sending it what happens next. */
export function SignUpPage() {
  const signUp = useMutation({ mutationFn: api.signup })

  /** Sends the request. The password is not trimmed, because spaces in it count. */
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    signUp.mutate({
      bank: fieldText(form, 'bank'),
      name: fieldText(form, 'name').trim(),
      email: fieldText(form, 'email').trim(),
      password: fieldText(form, 'password'),
    })
  }

  if (signUp.isSuccess) {
    return (
      <AuthFrame title="Request sent">
        <div role="status" className="space-y-3">
          <p>
            An administrator now checks that you work at {bankName(signUp.variables.bank)}. Until then you cannot see
            any case.
          </p>
          <p className="text-muted">
            Sign in with {signUp.variables.email}. The portal opens by itself once you are approved.
          </p>
        </div>
        <Link
          to="/"
          className="mt-5 inline-flex min-h-10 items-center rounded-sm bg-ink px-3.5 font-medium text-surface hover:bg-ink/85"
        >
          Go to sign in
        </Link>
      </AuthFrame>
    )
  }

  return (
    <AuthFrame title="Ask for access">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Your bank">
          <select name="bank" required defaultValue="">
            <option value="" disabled>
              Choose your bank
            </option>
            {BANKS.map((bank) => (
              <option key={bank.code} value={bank.code}>
                {bank.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Your name">
          <input name="name" autoComplete="name" required maxLength={80} />
        </Field>
        <Field label="Work email">
          <input name="email" type="email" autoComplete="username" required />
        </Field>
        <Field label="Password" hint="At least 10 characters.">
          <input name="password" type="password" autoComplete="new-password" required minLength={10} maxLength={128} />
        </Field>
        <FormError message={signUp.error?.message} />
        <Button type="submit" busy={signUp.isPending} className="w-full">
          {signUp.isPending ? 'Sending' : 'Send request'}
        </Button>
      </form>
      <p className="mt-5 text-muted">
        Already approved?{' '}
        <Link to="/" className="font-medium text-ink underline underline-offset-2">
          Sign in
        </Link>
      </p>
    </AuthFrame>
  )
}
