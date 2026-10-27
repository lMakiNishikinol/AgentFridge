import { parseUpdatesEvent, updatesEventNames, type UpdatesEvent } from './updatesEvents.ts'

export type UpdatesConnectionStatus = 'connecting' | 'open' | 'reconnecting' | 'closed'
export type EventSourceFactory = (url: string, options: EventSourceInit) => EventSource

interface ConnectUpdatesOptions {
  url: string
  onEvent: (event: UpdatesEvent) => void
  onOpen?: () => void
  onStatusChange?: (status: UpdatesConnectionStatus) => void
  onInvalidMessage?: () => void
  onConnectionIssue?: () => void
  createEventSource?: EventSourceFactory
}

/** W13 carries notifications; business requests and result reads remain Axios calls. */
export function connectUpdates({
  url,
  onEvent,
  onOpen,
  onStatusChange,
  onInvalidMessage,
  onConnectionIssue,
  createEventSource = (address, options) => new EventSource(address, options),
}: ConnectUpdatesOptions): () => void {
  onStatusChange?.('connecting')
  const source = createEventSource(url, { withCredentials: true })
  let closed = false

  const handleOpen = () => {
    if (closed) return
    onStatusChange?.('open')
    onOpen?.()
  }
  const handleError = () => {
    if (closed) return
    onStatusChange?.(source.readyState === 2 ? 'closed' : 'reconnecting')
    onConnectionIssue?.()
    // EventSource owns reconnection. Never start a parallel connection here.
  }
  const listeners = updatesEventNames.map((type) => {
    const listener = (event: Event) => {
      if (closed) return
      const update =
        'data' in event && typeof event.data === 'string'
          ? parseUpdatesEvent(type, event.data)
          : null
      if (update) onEvent(update)
      else onInvalidMessage?.()
    }
    source.addEventListener(type, listener)
    return { type, listener }
  })

  source.addEventListener('open', handleOpen)
  source.addEventListener('error', handleError)

  return () => {
    if (closed) return
    closed = true
    source.removeEventListener('open', handleOpen)
    source.removeEventListener('error', handleError)
    for (const { type, listener } of listeners) source.removeEventListener(type, listener)
    source.close()
    onStatusChange?.('closed')
  }
}
