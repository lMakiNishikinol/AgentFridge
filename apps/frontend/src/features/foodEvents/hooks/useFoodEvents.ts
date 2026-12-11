import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import {
  getFoodEvent,
  getFoodListConfirmation,
  listFoodEvents,
  resolveFoodEvent,
  submitFoodListConfirmation,
} from '@/features/foodEvents/api/foodEventsApi'
import {
  foodEventPageSize,
  nextFoodEventOffset,
} from '@/features/foodEvents/api/foodEventsProtocol'
import type {
  FoodEventState,
  PendingFoodList,
  ResolveInput,
} from '@/features/foodEvents/types/foodEvents'
import { queryKeys } from '@/shared/query/queryKeys'

// 预览模式不读写真实设备事件；与 recipes/proposals 使用同一 scope 约定。
function useFoodEventsScope() {
  const { session } = useSession()
  return {
    scope: session.mode === 'preview' ? 'preview' : 'household',
    available: session.mode === 'api' && session.authenticated,
  }
}

/**
 * 事件列表：limit 固定 20，offset 由已取到的条数推进。
 * state 既是服务端筛选参数也进 queryKey，换筛选就是新查询、offset 回到 0。
 */
export function useFoodEvents(state: FoodEventState | 'all') {
  const { scope, available } = useFoodEventsScope()
  const query = useInfiniteQuery({
    queryKey: queryKeys.foodEventList(scope, state),
    queryFn: ({ pageParam, signal }) =>
      listFoodEvents(
        {
          state: state === 'all' ? undefined : state,
          limit: foodEventPageSize,
          offset: pageParam,
        },
        signal,
      ),
    initialPageParam: 0,
    getNextPageParam: (_lastPage, allPages) => nextFoodEventOffset(allPages),
    enabled: available,
    retry: false,
  })
  return { query, available }
}

/** 单个事件详情；eventId 为空时不发请求。 */
export function useFoodEvent(eventId: string | null) {
  const { scope, available } = useFoodEventsScope()
  return useQuery({
    queryKey: queryKeys.foodEvent(scope, eventId ?? ''),
    queryFn: ({ signal }) => getFoodEvent(eventId ?? '', signal),
    enabled: available && Boolean(eventId),
    retry: false,
  })
}

/**
 * 待确认的食物名清单。只有在用户点“载入清单”后才请求：
 * 没有待确认观测时后端会返回错误码，不该在打开抽屉时就撞一次。
 */
export function usePendingFoodList(eventId: string, enabled: boolean) {
  const { scope, available } = useFoodEventsScope()
  return useQuery({
    queryKey: queryKeys.foodEventPendingList(scope, eventId),
    queryFn: ({ signal }) => getFoodListConfirmation(eventId, signal),
    enabled: available && enabled,
    retry: false,
    gcTime: 0,
  })
}

/** 两个写操作：提交食物名清单、标记解决；成功后失效整个 foodEvents 前缀。 */
export function useFoodEventActions() {
  const { scope } = useFoodEventsScope()
  const client = useQueryClient()
  const refresh = () =>
    client.invalidateQueries({ queryKey: queryKeys.foodEvents(scope) })
  const confirmFoodList = useMutation({
    gcTime: 0,
    mutationFn: ({
      eventId,
      pending,
      selected,
    }: {
      eventId: string
      pending: PendingFoodList
      selected: number[]
    }) => submitFoodListConfirmation(eventId, pending, selected),
    onSuccess: refresh,
  })
  const resolve = useMutation({
    gcTime: 0,
    mutationFn: ({
      eventId,
      input,
    }: {
      eventId: string
      input: ResolveInput
    }) => resolveFoodEvent(eventId, input),
    onSuccess: refresh,
  })
  return { confirmFoodList, resolve }
}
