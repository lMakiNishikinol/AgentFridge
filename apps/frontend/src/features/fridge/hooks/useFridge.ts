import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendFridgeGateway } from '@/features/fridge/api/fridgeApi'
import type {
  FoodPatch,
  FoodRemoval,
  InventoryFilters,
} from '@/features/fridge/types/fridge'
import { queryKeys } from '@/shared/query/queryKeys'

export function useFridge(filters?: InventoryFilters) {
  const { session } = useSession()
  const preview = import.meta.env.DEV && session.mode === 'preview'
  const scope = preview ? 'preview' : 'household'
  const client = useQueryClient()
  const gateway = async () =>
    preview
      ? (await import('@/features/fridge/preview/previewFridge'))
          .previewFridgeGateway
      : backendFridgeGateway
  const inventory = useInfiniteQuery({
    // Filters are part of the key so a changed filter starts from the first page.
    queryKey: [
      ...queryKeys.inventory(scope),
      'pages',
      filters?.category ?? null,
      filters?.q ?? null,
    ],
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam, signal }) =>
      (await gateway()).list(pageParam, signal, filters),
    getNextPageParam: (page) => page.nextCursor ?? undefined,
    enabled: session.authenticated,
    // Keep the current list visible while a new filter result loads.
    placeholderData: keepPreviousData,
  })
  const update = useMutation({
    gcTime: 0,
    mutationFn: async (input: FoodPatch) => {
      // The loaded page holds the stored precision the dialog started from;
      // passing it lets the adapter submit only the facts the user changed.
      const baseline = (inventory.data?.pages ?? [])
        .flatMap((page) => page.items)
        .find((item) => item.id === input.id)
      return (await gateway()).update({ ...input, baseline })
    },
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.inventory(scope) }),
  })
  const remove = useMutation({
    mutationFn: async (input: FoodRemoval) => (await gateway()).remove(input),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.inventory(scope) }),
  })
  return { inventory, update, remove, preview }
}
