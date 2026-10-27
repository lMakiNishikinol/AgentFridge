import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { http } from '@/shared/api/http'
import { subscribeUpdates } from '@/shared/query/subscribeUpdates'

/** Mount once below QueryClientProvider, after W02 has established the identity. */
export function useUpdatesStream(scopeId: string | null): void {
  const queryClient = useQueryClient()

  useEffect(() => {
    if (!scopeId) return
    const baseUrl = (http.defaults.baseURL || '/api/v1').replace(/\/+$/, '')
    return subscribeUpdates({
      client: queryClient,
      scopeId,
      url: `${baseUrl}/updates`,
    })
  }, [queryClient, scopeId])
}
