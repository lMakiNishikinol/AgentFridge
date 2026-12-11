import { http } from '@/shared/api/http'
import { newOperationKey } from '@/shared/api/operationKey'
import {
  foodEventListParams,
  foodListConfirmationPayload,
  readFoodEvent,
  readFoodEventPage,
  readFoodListAccepted,
  readPendingFoodList,
  resolvePayload,
} from '@/features/foodEvents/api/foodEventsProtocol'
import type {
  FoodEvent,
  FoodEventListQuery,
  FoodEventPage,
  FoodListAccepted,
  FoodListConfirmationInput,
  PendingFoodList,
  ResolveInput,
} from '@/features/foodEvents/types/foodEvents'

// 写操作沿用既有约定：一次用户动作一个稳定 Key，重试同一动作复用同一个 Key。
function writeHeaders() {
  return { 'Idempotency-Key': newOperationKey() }
}

function eventPath(eventId: string): string {
  return `/food-events/${encodeURIComponent(eventId)}`
}

/** 事件裁图的浏览器地址：后端按 Cookie 会话从 /api/v1/media/{photo_id} 读图。 */
export function foodEventImageUrl(mediaRef: string): string {
  const base = (http.defaults.baseURL ?? '/api/v1').replace(/\/+$/, '')
  return `${base}/media/${encodeURIComponent(mediaRef)}`
}

export async function getFoodEvent(
  eventId: string,
  signal?: AbortSignal,
): Promise<FoodEvent> {
  const response = await http.get<unknown>(eventPath(eventId), { signal })
  return readFoodEvent(response.data)
}

/** GET /food-events：状态过滤与分页都由服务端做，页内顺序按 received_at 倒序。 */
export async function listFoodEvents(
  query: FoodEventListQuery = {},
  signal?: AbortSignal,
): Promise<FoodEventPage> {
  const response = await http.get<unknown>('/food-events', {
    params: foodEventListParams(query),
    signal,
  })
  return readFoodEventPage(response.data)
}

/** 读当前待确认的食物名清单；没有待确认观测时后端会返回错误码。 */
export async function getFoodListConfirmation(
  eventId: string,
  signal?: AbortSignal,
): Promise<PendingFoodList> {
  const response = await http.get<unknown>(
    `${eventPath(eventId)}/food-list-confirmation`,
    { signal },
  )
  return readPendingFoodList(response.data)
}

/** 提交食物名清单：binding 与 food_indices 都按 openapi 原样发送。 */
export async function submitFoodListConfirmation(
  eventId: string,
  pending: PendingFoodList,
  selected: number[],
): Promise<FoodListAccepted> {
  const payload: FoodListConfirmationInput = foodListConfirmationPayload(
    pending,
    selected,
  )
  const response = await http.post<unknown>(
    `${eventPath(eventId)}/food-list-confirmation`,
    payload,
    { headers: writeHeaders() },
  )
  return readFoodListAccepted(response.data)
}

/** 标记解决：返回解决后的事件（state 会变成 resolved）。 */
export async function resolveFoodEvent(
  eventId: string,
  input: ResolveInput,
): Promise<FoodEvent> {
  const response = await http.post<unknown>(
    `${eventPath(eventId)}/resolve`,
    resolvePayload(input),
    { headers: writeHeaders() },
  )
  return readFoodEvent(response.data)
}
