import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import type {
  FoodEvent,
  FoodEventIngredient,
  FoodEventPage,
  FoodEventSummary,
  FoodListAccepted,
  FoodListConfirmationInput,
  PendingFoodList,
  ResolveInput,
  ResolvableDirection,
} from '../types/foodEvents.ts'

// 形状对齐 app/devices/contracts.py 与 docs/openapi_v0.1.json 的
// FoodEvent / PendingFoodList / FoodListAccepted；多出的字段由 zod 丢弃。
export const foodEventIdentifierPattern = /^[A-Za-z0-9_.:-]{1,64}$/
// 数量按字符串十进制传输（Ingredient.quantity 的 pattern）。
export const foodQuantityPattern = /^[0-9]{1,14}(?:\.[0-9]{1,4})?$/

const identifier = z.string().regex(foodEventIdentifierPattern)

const ingredientSchema = z.object({
  name: z.string().min(1).max(255),
  quantity: z.string().nullable().optional().default(null),
  unit: z.string().max(32).nullable().optional().default(null),
  lot_id: z.string().nullable().optional().default(null),
})

const imageSchema = z.object({
  frame_id: identifier,
  media_ref: identifier,
  sha256: z.string().regex(/^[0-9a-f]{64}$/),
})

const questionSchema = z.object({
  field: z.string().min(1).max(255),
  question: z.string().min(1).max(255),
  choices: z.array(z.string().min(1).max(255)).default([]),
})

const eventSchema = z.object({
  event_id: identifier,
  event_version: z.number().int().nonnegative(),
  state: z.enum(['queued', 'recognizing', 'waiting_user', 'resolved', 'rejected']),
  direction: z.enum(['in', 'out', 'ambiguous']),
  questions: z.array(questionSchema).default([]),
  items: z.array(ingredientSchema).default([]),
  inference_run_id: z.string().nullable(),
  resolution_source: z.enum(['vision', 'manual']).nullable(),
  // openapi 里 images 可选：历史事件可能没有裁图。
  images: z.array(imageSchema).default([]),
})

const bindingSchema = z.object({
  event_id: identifier,
  observed_event_version: z.number().int().nonnegative(),
  inference_run_id: identifier,
  observation_ref: identifier,
  observation_version: z.number().int().nonnegative(),
  observation_sha256: z.string().regex(/^[0-9a-f]{64}$/),
})

const pendingListSchema = z.object({
  binding: bindingSchema,
  items: z.array(
    z.object({
      food_index: z.number().int().nonnegative(),
      name: z.string().nullable(),
      alternatives: z.array(z.string()).default([]),
    }),
  ),
})

const acceptedSchema = z.object({ task_id: identifier })

// 列表项形状对齐 openapi FoodEventSummary；正文由单条详情接口读取。
const summarySchema = z.object({
  event_id: identifier,
  event_version: z.number().int().nonnegative(),
  state: z.enum(['queued', 'recognizing', 'waiting_user', 'resolved', 'rejected']),
  direction: z.enum(['in', 'out', 'ambiguous']),
  item_count: z.number().int().nonnegative().max(100),
  received_at: z.string(),
  images: z.array(imageSchema).max(1).default([]),
})

const pageSchema = z.object({
  items: z.array(summarySchema).max(100),
  total: z.number().int().nonnegative(),
})

/** 默认页大小：与后端 GET /food-events 的 limit 默认值一致。 */
export const foodEventPageSize = 20

export function readFoodEvent(body: unknown): FoodEvent {
  return readApiData(body, eventSchema)
}

export function readFoodEventPage(body: unknown): FoodEventPage {
  return readApiData(body, pageSchema)
}

export function readPendingFoodList(body: unknown): PendingFoodList {
  return readApiData(body, pendingListSchema)
}

export function readFoodListAccepted(body: unknown): FoodListAccepted {
  return readApiData(body, acceptedSchema)
}

/** GET /food-events 的查询参数；state 为空表示不筛选。 */
export function foodEventListParams(query: {
  state?: string
  limit?: number
  offset?: number
}): Record<string, string | number> {
  const { state, limit = foodEventPageSize, offset = 0 } = query
  const params: Record<string, string | number> = { limit, offset }
  if (state && state !== 'all') params.state = state
  return params
}

/**
 * 多页合并：按 event_id 去重并保留首次出现的顺序。
 * 翻页期间若有新事件插到最前，服务端 offset 会重复给出同一项，
 * 去重后 React key 与计数都不会重复；total 仍取服务端第一页的值。
 */
export function mergeFoodEventPages(pages: FoodEventPage[]): {
  items: FoodEventSummary[]
  total: number
} {
  const seen = new Set<string>()
  const items: FoodEventSummary[] = []
  for (const page of pages) {
    for (const item of page.items) {
      if (seen.has(item.event_id)) continue
      seen.add(item.event_id)
      items.push(item)
    }
  }
  return { items, total: pages[0]?.total ?? 0 }
}

/**
 * “加载更多”的下一页 offset：按实际取到的条数推进（不是去重后的条数），
 * 读满 total 或某页空着时返回 undefined 结束。
 */
export function nextFoodEventOffset(
  pages: FoodEventPage[],
): number | undefined {
  const first = pages[0]
  const last = pages.at(-1)
  if (!first || !last) return undefined
  if (last.items.length === 0) return undefined
  const fetched = pages.reduce((count, page) => count + page.items.length, 0)
  return fetched >= first.total ? undefined : fetched
}

/** 事件编号就是 URL 段；不符合 openapi pattern 的一律不发请求。 */
export function foodEventIdError(value: string): string | null {
  const trimmed = value.trim()
  if (!trimmed) return '请填写事件编号'
  if (!foodEventIdentifierPattern.test(trimmed)) {
    return '事件编号只能包含字母、数字、下划线、点、冒号和短横线'
  }
  return null
}

/** 已解决或已拒绝的事件不再接受新的解决动作，页面不再给表单。 */
export function isFoodEventActionable(event: FoodEvent): boolean {
  return event.state !== 'resolved' && event.state !== 'rejected'
}

/**
 * 食物名清单确认：至少两项（openapi food_indices minItems=2）。
 * 返回中文错误；null 表示可以提交。
 */
export function foodListSelectionError(
  pending: PendingFoodList,
  selected: number[],
): string | null {
  const unique = [...new Set(selected)]
  const known = new Set(pending.items.map((item) => item.food_index))
  if (unique.some((index) => !known.has(index))) {
    return '所选食物不在这次待确认清单里，请重新载入。'
  }
  if (unique.length < 2) return '至少选择两项食物，才能合并成一份食物名清单。'
  return null
}

/** 提交体：binding 原样回传，food_indices 去重并升序。 */
export function foodListConfirmationPayload(
  pending: PendingFoodList,
  selected: number[],
): FoodListConfirmationInput {
  return {
    binding: pending.binding,
    food_indices: [...new Set(selected)].sort((left, right) => left - right),
  }
}

function trimmed(value: string | null | undefined): string {
  return (value ?? '').trim()
}

/** 单件食品的解决入参；空串按 null 提交，不猜单位或数量。 */
export function resolveIngredient(input: FoodEventIngredient): FoodEventIngredient {
  const name = trimmed(input.name)
  const quantity = trimmed(input.quantity)
  const unit = trimmed(input.unit)
  const lotId = trimmed(input.lot_id)
  return {
    name,
    quantity: quantity === '' ? null : quantity,
    unit: unit === '' ? null : unit,
    lot_id: lotId === '' ? null : lotId,
  }
}

/**
 * 解决事件前的本地校验：后端只接受单件且带数量的食品，
 * 取出时还必须给出原库存批次，否则会 422。
 */
export function resolveInputError(input: ResolveInput): string | null {
  const [item] = input.items
  if (input.items.length !== 1 || !item) {
    return '这一版只支持一次确认单件食品。'
  }
  const name = trimmed(item.name)
  if (!name) return '请填写食品名称。'
  if (name.length > 255) return '食品名称最多 255 个字。'
  const quantity = trimmed(item.quantity)
  if (!quantity) return '请填写数量，后端要求单件食品带数量。'
  if (!foodQuantityPattern.test(quantity)) {
    return '数量格式不对：最多 14 位整数、4 位小数。'
  }
  const unit = trimmed(item.unit)
  if (unit.length > 32) return '单位最多 32 个字。'
  if (input.direction === 'out' && !trimmed(item.lot_id)) {
    return '取出食品必须填写原库存批次编号（lot_id）。'
  }
  return null
}

/** 解决事件的提交体：服务端用 expected_event_version 做版本守卫。 */
export function resolvePayload(input: ResolveInput): ResolveInput {
  const [item] = input.items
  return {
    expected_event_version: input.expected_event_version,
    direction: input.direction,
    items: item ? [resolveIngredient(item)] : [],
  }
}

export function resolvableDirectionOf(event: FoodEvent): ResolvableDirection {
  return event.direction === 'out' ? 'out' : 'in'
}
