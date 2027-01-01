// What the case screens ask the server for, and how often.

import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { usePanel } from '../../app/panel'
import { api, type CaseFilter } from '../../lib/api'
import { LIVE_MS } from '../../lib/queries'

/** One case, asked for again every few seconds. */
export function useCase(id: string) {
  const { side } = usePanel()
  return useQuery({
    queryKey: ['case', side, id],
    queryFn: ({ signal }) => api.case(side, id, signal),
    refetchInterval: LIVE_MS,
  })
}

/** The filtered list, page after page. Every loaded page is refreshed. */
export function useCases(filter: CaseFilter) {
  const { side } = usePanel()
  return useInfiniteQuery({
    queryKey: ['cases', side, filter],
    queryFn: ({ pageParam, signal }) => api.cases(side, filter, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next,
    refetchInterval: LIVE_MS,
    // While a new filter loads, the old rows stay, so the table does not jump.
    placeholderData: keepPreviousData,
  })
}

/** The numbers and newest cases of the officer's own bank. */
export function useOverview() {
  return useQuery({
    queryKey: ['overview'],
    queryFn: ({ signal }) => api.overview(signal),
    refetchInterval: LIVE_MS,
  })
}
