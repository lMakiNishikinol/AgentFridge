import { useQuery } from '@tanstack/react-query'
import { queryKeys } from '@/shared/query/queryKeys'
import { anonymousSession, getSession, previewSession } from '@/features/session/api/sessionApi'
import { usePreviewSessionStore } from '@/features/session/stores/usePreviewSessionStore'

export function useSession() {
  const preview = usePreviewSessionStore((state) => state.active)
  const query = useQuery({
    queryKey: queryKeys.session,
    queryFn: ({ signal }) => getSession(signal),
    enabled: !preview,
    retry: false,
  })
  return {
    session: preview ? previewSession : (query.data ?? anonymousSession),
    checking: !preview && query.isPending,
    error: preview ? null : query.error,
  }
}
