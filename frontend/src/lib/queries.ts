// How pages stay live: they ask again every few seconds while the tab is visible.
// React Query stops the timer by itself when the tab is hidden, and keeps the last good
// answer when a later one fails, so a page never goes blank in the middle of a case.

import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query'
import { ApiError } from './api'

/** Open case pages and overviews follow the night closely. */
export const LIVE_MS = 3_000
/** Lists that change a few times a night. */
export const SLOW_MS = 15_000

/** The session ended, or access changed while a page was open: ask who we are again. */
function onError(error: Error): void {
  if (!(error instanceof ApiError)) return
  const signedOut = error.status === 401 && error.code !== 'BAD_LOGIN'
  const accessChanged = error.status === 403 && error.code.startsWith('ACCESS_')
  if (signedOut || accessChanged) void queryClient.invalidateQueries({ queryKey: ['me'] })
}

/** The app's one store of server data: what was asked, when, and how often to try again. */
export const queryClient: QueryClient = new QueryClient({
  queryCache: new QueryCache({
    onError: (error, query) => {
      if (query.queryKey[0] !== 'me') onError(error)
    },
  }),
  mutationCache: new MutationCache({ onError }),
  defaultOptions: {
    queries: {
      staleTime: 1_000,
      // A refusal (4xx) will not change by asking again; a lost connection may.
      retry: (failures, error) =>
        failures < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      retryDelay: (attempt) => Math.min(1_000 * 2 ** attempt, 4_000),
    },
  },
})
