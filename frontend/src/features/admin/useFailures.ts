// What failed, for both places that show it. They share one request.

import { useQuery } from '@tanstack/react-query'
import { api } from '../../lib/api'
import { LIVE_MS } from '../../lib/queries'

/** All failures, settled ones included, newest first. */
export function useFailures() {
  return useQuery({
    queryKey: ['failures'],
    queryFn: ({ signal }) => api.failures(signal),
    refetchInterval: LIVE_MS,
  })
}
