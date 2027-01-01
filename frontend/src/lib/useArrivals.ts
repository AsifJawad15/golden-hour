// Which items of a live list appeared after the page was opened, so they can be marked.

import { useState } from 'react'

/**
 * Remembers the keys from the first time it ran. The function it returns is true for every key
 * that came later.
 */
export function useArrivals(keys: (string | number)[]): (key: string | number) => boolean {
  const [known] = useState(() => new Set(keys))
  return (key) => !known.has(key)
}
