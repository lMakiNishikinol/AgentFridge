import { useCallback, useEffect, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import UpdatesProvider from '@/app/providers/UpdatesProvider/UpdatesProvider'
import { useSession } from '@/features/session/hooks/useSession'
import { anonymousSession, getSession, type SessionView } from '@/features/session/api/sessionApi'
import { http } from '@/shared/api/http'
import { installSessionHttp } from '@/shared/api/sessionHttp'
import { queryKeys } from '@/shared/query/queryKeys'
import { resetSessionData } from '@/shared/query/resetSessionData'
import './SessionRuntime.module.css'

export default function SessionRuntime({ children }: { children: ReactNode }) {
  const { session } = useSession()
  const client = useQueryClient()
  useEffect(
    () =>
      installSessionHttp(http, {
        getCsrfToken: () => client.getQueryData<SessionView>(queryKeys.session)?.csrfToken ?? null,
        onUnauthorized: () => {
          if (client.getQueryData<SessionView>(queryKeys.session)?.authenticated)
            resetSessionData(client, anonymousSession)
        },
      }),
    [client],
  )
  const recheckSession = useCallback(() => {
    void client
      .fetchQuery({
        queryKey: queryKeys.session,
        queryFn: ({ signal }) => getSession(signal),
        staleTime: 0,
        retry: false,
      })
      .then((updated) => {
        if (!updated.authenticated) resetSessionData(client, anonymousSession)
      })
      .catch(() => {
        /* The session query retains this error for the UI; a network error is not logout. */
      })
  }, [client])
  return (
    <UpdatesProvider
      scopeId={session.authenticated && session.mode === 'api' ? 'household' : null}
      onConnectionIssue={recheckSession}
    >
      {children}
    </UpdatesProvider>
  )
}
