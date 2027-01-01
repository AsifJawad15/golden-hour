// Reads a text field out of a submitted form.

/** The text of one field, '' if the form has no such field. */
export function fieldText(form: FormData, name: string): string {
  const value = form.get(name)
  return typeof value === 'string' ? value : ''
}
