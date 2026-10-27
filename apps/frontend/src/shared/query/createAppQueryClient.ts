import { QueryClient } from '@tanstack/react-query'
import axios from 'axios'

export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (failureCount >= 2 || axios.isCancel(error) || !axios.isAxiosError(error)) return false
  const status = error.response?.status
  return status === undefined || status >= 500
}

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        retry: shouldRetryQuery,
        retryDelay: (attempt) => Math.min(1_000 * 2 ** attempt, 10_000),
        refetchOnWindowFocus: true,
        refetchOnReconnect: true,
        throwOnError: false,
      },
      mutations: { retry: false, throwOnError: false },
    },
  })
}
