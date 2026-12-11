// 食材事件的前端视图模型。字段名沿用 app/devices/contracts.py 的 snake_case，
// 与 features/experiments 一致，避免再做一层重命名。

// 事件状态枚举以 openapi（FoodEvent.state）为准，不另外派生取值。
export const foodEventStateLabels = {
  queued: '已接收',
  recognizing: '识别中',
  waiting_user: '待人工确认',
  resolved: '已解决',
  rejected: '已拒绝',
} as const
export type FoodEventState = keyof typeof foodEventStateLabels

export const foodEventDirectionLabels = {
  in: '放入',
  out: '取出',
  ambiguous: '方向待定',
} as const
export type FoodEventDirection = keyof typeof foodEventDirectionLabels

// 只有这两种方向能作为解决结果的入参（EventResolution.direction）。
export const resolvableDirections = ['in', 'out'] as const
export type ResolvableDirection = (typeof resolvableDirections)[number]
export const resolvableDirectionLabels: Record<ResolvableDirection, string> = {
  in: '放入冰箱',
  out: '从冰箱取出',
}
export interface FoodEventImage {
  frame_id: string
  media_ref: string
  sha256: string
}

export interface FoodEventQuestion {
  field: string
  question: string
  choices: string[]
}

export interface FoodEventIngredient {
  name: string
  quantity?: string | null
  unit?: string | null
  lot_id?: string | null
}

/** GET /food-events/{event_id} 的回包（openapi FoodEvent）。 */
export interface FoodEvent {
  event_id: string
  event_version: number
  state: FoodEventState
  direction: FoodEventDirection
  questions: FoodEventQuestion[]
  items: FoodEventIngredient[]
  inference_run_id: string | null
  resolution_source: 'vision' | 'manual' | null
  /** openapi 里 images 不在 required 中，缺失按空数组处理。 */
  images: FoodEventImage[]
}

/** GET /food-events 的列表项（openapi FoodEventSummary）：正文走单条详情接口。 */
export interface FoodEventSummary {
  event_id: string
  event_version: number
  state: FoodEventState
  direction: FoodEventDirection
  item_count: number
  received_at: string
  /** 列表接口目前恒为空数组；裁图仍从详情 images[].media_ref 取。 */
  images: FoodEventImage[]
}

export interface FoodEventPage {
  items: FoodEventSummary[]
  total: number
}

export interface FoodEventListQuery {
  state?: FoodEventState
  limit?: number
  offset?: number
}

/** 固定观测：提交确认时必须原样回传，不能用当前事件重新拼。 */
export interface FixedObservation {
  event_id: string
  observed_event_version: number
  inference_run_id: string
  observation_ref: string
  observation_version: number
  observation_sha256: string
}

export interface FoodListCandidate {
  food_index: number
  name: string | null
  alternatives: string[]
}

/** GET /food-events/{event_id}/food-list-confirmation 的回包。 */
export interface PendingFoodList {
  binding: FixedObservation
  items: FoodListCandidate[]
}

/** POST food-list-confirmation 的回执：只表示已排入任务。 */
export interface FoodListAccepted {
  task_id: string
}

export interface FoodListConfirmationInput {
  binding: FixedObservation
  food_indices: number[]
}

export interface ResolveInput {
  expected_event_version: number
  direction: ResolvableDirection
  items: FoodEventIngredient[]
}
