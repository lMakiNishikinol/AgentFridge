import { useMutation, useQueryClient } from '@tanstack/react-query'
import { anonymousSession, loginSession, logoutSession } from '@/features/session/api/sessionApi'
import { useSession } from '@/features/session/hooks/useSession'
import { usePreviewSessionStore } from '@/features/session/stores/usePreviewSessionStore'
import { queryKeys } from '@/shared/query/queryKeys'
import { resetSessionData } from '@/shared/query/resetSessionData'
import { clearPreviewWorkspace } from '@/shared/utils/previewStorage'

export function useSessionActions() {
  const client = useQueryClient()
  const { session } = useSession()
  const setPreview = usePreviewSessionStore((state) => state.setActive)
  const login = useMutation({
    gcTime: 0,
    mutationFn: loginSession,
    onMutate: () => client.cancelQueries({ queryKey: queryKeys.session }),
    onSuccess: (data) => {
      setPreview(false)
      client.setQueryData(queryKeys.session, data)
    },
  })
  const logout = useMutation({
    mutationFn: () =>
      session.mode === 'preview' ? Promise.resolve() : logoutSession(session.csrfToken),
    onSuccess: async () => {
      await client.cancelQueries()
      clearPreviewWorkspace()
      resetSessionData(client, anonymousSession)
      setPreview(false)
    },
  })
  const enterPreview = async () => {
    await client.cancelQueries()
    client.removeQueries({ predicate: (query) => query.queryKey[0] !== queryKeys.session[0] })
    setPreview(true)
  }
  return { login, logout, enterPreview }
}
