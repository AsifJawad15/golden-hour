// A labelled form control with room for a hint and an error, wired up for screen readers.

import { useId, type ReactElement, cloneElement } from 'react'

const CONTROL =
  'w-full rounded-sm border border-line-strong bg-surface px-3 py-2 text-ink aria-invalid:border-red'

interface ControlProps {
  id?: string
  className?: string
  'aria-describedby'?: string | undefined
  'aria-invalid'?: boolean | undefined
}

interface Props {
  label: string
  hint?: string
  error?: string | null
  children: ReactElement<ControlProps>
}

/** Puts a label, a hint and an error around one control and links them by id. */
export function Field({ label, hint, error, children }: Props) {
  const id = useId()
  const notes = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(' ')
  return (
    <div>
      <label htmlFor={id} className="mb-1 block font-medium">
        {label}
      </label>
      {cloneElement(children, {
        id,
        className: `${CONTROL} ${children.props.className ?? ''}`,
        'aria-describedby': notes || undefined,
        'aria-invalid': error ? true : undefined,
      })}
      {hint && (
        <p id={`${id}-hint`} className="mt-1 text-sm text-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="mt-1 text-sm text-red">
          {error}
        </p>
      )}
    </div>
  )
}

/** What went wrong with a whole form, announced when it appears. */
export function FormError({ message }: { message: string | null | undefined }) {
  return (
    <div role="alert">
      {message && <p className="rounded-sm bg-red-soft px-3 py-2 text-red">{message}</p>}
    </div>
  )
}
