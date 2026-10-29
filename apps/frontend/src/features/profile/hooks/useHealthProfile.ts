import { useQuery } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { getProfile } from '@/features/profile/api/profileApi'
import { adaptHealthProfile } from '@/features/profile/utils/healthView'
import { useHealthPreviewStore } from '@/features/profile/stores/useHealthPreviewStore'
import { getPreviewGeneration } from '@/shared/utils/previewStorage'
import { queryKeys } from '@/shared/query/queryKeys'

export function useHealthProfile() {
  const { session } = useSession()
  const preview = import.meta.env.DEV && session.mode === 'preview'
  const scenario = useHealthPreviewStore((state) =>
    state.generation === getPreviewGeneration() ? state.scenario : 'default',
  )
  const setScenario = useHealthPreviewStore((state) => state.setScenario)
  const profile = useQuery({
    queryKey: [
      ...queryKeys.profile(preview ? 'preview' : 'household'),
      'view',
      preview ? scenario : 'api',
    ],
    queryFn: async ({ signal }) => {
      if (preview)
        return (await import('@/features/profile/preview/previewProfile')).makePreviewProfile(
          scenario,
        )
      return adaptHealthProfile(await getProfile(signal))
    },
    enabled: session.authenticated,
    retry: false,
  })
  return { profile, preview, scenario, setScenario }
}
