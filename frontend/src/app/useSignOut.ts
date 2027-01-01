// Ends the session on the server, then forgets everything this browser had loaded.

import { useMutation } from '@tanstack/react-query'
import { api } from '../lib/api'
import { queryClient } from '../lib/queries'

/** Signs out. Loaded data goes too, because the next person here may be from another bank. */
export function useSignOut() {
  return useMutation({
    mutationFn: api.logout,
    onSettled: () => {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== 'me' })
      return queryClient.resetQueries({ queryKey: ['me'] })
    },
  })
}
