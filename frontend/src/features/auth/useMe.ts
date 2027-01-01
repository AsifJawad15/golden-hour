// Who is signed in. Everything else in the app follows from this one answer.

import { useQuery } from '@tanstack/react-query'
import { api } from '../../lib/api'

/** Asks the server who is signed in. An error 401 means nobody is. */
export function useMe() {
  return useQuery({
    queryKey: ['me'],
    queryFn: api.me,
    staleTime: 60_000,
    // An officer who waits for approval gets in as soon as the admin says yes.
    refetchInterval: (query) => (query.state.data && query.state.data.access !== 'ACTIVE' ? 5_000 : false),
  })
}
