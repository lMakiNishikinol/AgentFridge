import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendFridgeGateway } from '@/features/fridge/api/fridgeApi'
import type { FoodPatch } from '@/features/fridge/types/fridge'
import { queryKeys } from '@/shared/query/queryKeys'

export function useFridge() {
  const { session } = useSession()
  const preview = import.meta.env.DEV && session.mode === 'preview'
  const scope = preview ? 'preview' : 'household'
  const client = useQueryClient()
  const gateway = async () =>
    preview
      ? (await import('@/features/fridge/preview/previewFridge')).previewFridgeGateway
      : backendFridgeGateway
  const inventory = useInfiniteQuery({
    queryKey: [...queryKeys.inventory(scope), 'pages'],
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam, signal }) => (await gateway()).list(pageParam, signal),
    getNextPageParam: (page) => page.nextCursor ?? undefined,
    enabled: session.authenticated,
  })
  const update = useMutation({
    gcTime: 0,
    mutationFn: async (input: FoodPatch) => (await gateway()).update(input),
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.inventory(scope) }),
  })
  return { inventory, update, preview }
}
