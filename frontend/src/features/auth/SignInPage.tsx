// Sign in, for officers and admins alike. The address stays the same, so after signing in
// the page somebody wanted to open is the page they get.

import { useMutation } from '@tanstack/react-query'
import type { SubmitEvent } from 'react'
import { Link } from 'react-router'
import { Button } from '../../components/Button'
import { Field, FormError } from '../../components/Field'
import { api } from '../../lib/api'
import { fieldText } from '../../lib/form'
import { queryClient } from '../../lib/queries'
import { AuthFrame } from './AuthFrame'

/** The sign-in form. A good answer already says who signed in, so no second request is needed. */
export function SignInPage() {
  const signIn = useMutation({
    mutationFn: (form: { email: string; password: string }) => api.login(form.email, form.password),
    onSuccess: (me) => {
      queryClient.setQueryData(['me'], me)
    },
  })

  /** Sends the form without reloading the page. */
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    signIn.mutate({ email: fieldText(form, 'email'), password: fieldText(form, 'password') })
  }

  return (
    <AuthFrame title="Sign in">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Email">
          <input name="email" type="email" autoComplete="username" required autoFocus />
        </Field>
        <Field label="Password">
          <input name="password" type="password" autoComplete="current-password" required />
        </Field>
        <FormError message={signIn.error?.message} />
        <Button type="submit" busy={signIn.isPending} className="w-full">
          {signIn.isPending ? 'Signing in' : 'Sign in'}
        </Button>
      </form>
      <details className="mt-5 text-muted">
        <summary className="cursor-pointer font-medium text-ink">Forgot your password?</summary>
        <p className="mt-1">
          Call the Golden Hour administrator. Once they know it is you, they give you a new one. We send no reset links,
          because anybody could ask for one.
        </p>
      </details>
      <p className="mt-3 text-muted">
        New bank officer?{' '}
        <Link to="/signup" className="font-medium text-ink underline underline-offset-2">
          Ask for access
        </Link>
      </p>
    </AuthFrame>
  )
}
