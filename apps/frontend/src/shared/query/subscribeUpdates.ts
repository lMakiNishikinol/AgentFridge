import type { QueryClient } from '@tanstack/react-query'
import { connectUpdates, type EventSourceFactory } from '../api/connectUpdates.ts'
import { invalidateUpdates } from './invalidateUpdates.ts'
import { queryKeys } from './queryKeys.ts'

interface SubscribeUpdatesOptions {
  client: QueryClient
  scopeId: string
  url: string
  createEventSource?: EventSourceFactory
}

export function subscribeUpdates({ client, scopeId, url, createEventSource }: SubscribeUpdatesOptions): () => void {
  const queryKey = queryKeys.scope(scopeId)
  const refresh = () => { void client.invalidateQueries({ queryKey }) }
  const close = connectUpdates({
    url,
    createEventSource,
    onOpen: refresh,
    onEvent: (event) => { void invalidateUpdates(client, scopeId, event) },
    // Recover malformed notifications through ordinary, authorized API reads.
    onInvalidMessage: refresh,
  })

  return () => {
    close()
    void client.cancelQueries({ queryKey })
    client.removeQueries({ queryKey })
  }
}
