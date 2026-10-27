import type { QueryClient } from '@tanstack/react-query'
import { queryKeys } from './queryKeys.ts'

/** Preserve the active session Query object so auth observers receive logout. */
export function resetSessionData<T>(client: QueryClient, session: T): void {
  client.removeQueries({ predicate: (query) => query.queryKey[0] !== queryKeys.session[0] })
  client.setQueryData(queryKeys.session, session)
}
