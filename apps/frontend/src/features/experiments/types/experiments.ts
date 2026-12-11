// 实验配方区的前端视图模型。字段名沿用业务契约的 snake_case，
// 与 features/proposals 一致，避免再做一层重命名。
export const experimentStateLabels = {
  saved: '已保存',
  tried: '已试做',
  rated: '已评价',
  promoted: '已转历史',
  discarded: '已放弃',
} as const
export type ExperimentState = keyof typeof experimentStateLabels

// 口感三选：好吃 / 一般 / 不好吃 ↔ tasty true / null / false。
// null 表示没有给出明确口感，不能当作“一般”之外的事实。
export const tastyChoices = ['tasty', 'neutral', 'not_tasty'] as const
export type TastyChoice = (typeof tastyChoices)[number]
export const tastyChoiceLabels: Record<TastyChoice, string> = {
  tasty: '好吃',
  neutral: '一般',
  not_tasty: '不好吃',
}
export const tastyChoiceValues: Record<TastyChoice, boolean | null> = {
  tasty: true,
  neutral: null,
  not_tasty: false,
}
export function isTastyChoice(value: string): value is TastyChoice {
  return (tastyChoices as readonly string[]).includes(value)
}

export interface ExperimentRating {
  score: number
  tasty: boolean | null
  comment?: string | null
}

export interface ExperimentSummary {
  experiment_ref: string
  state: ExperimentState
  // 提案选项标题，可能为空。
  title: string | null
  version: number
  recipe_id?: string | null
  result_ref?: string | null
  trial_count: number
  // 只给当前版本最近一次评分；改版后旧评分不会出现在这里。
  latest_rating?: ExperimentRating | null
  created_at: string
  updated_at: string
}

export interface TrialChange {
  field: string
  // 后端把改动值当作任意 JSON 存，展示时按实际类型格式化。
  from?: unknown
  to?: unknown
}

// 用户填写改动时只输入文本；空值提交为 null。
export interface TrialChangeInput {
  field: string
  from?: string | null
  to?: string | null
}

export interface ExperimentTrial {
  made_at: string
  changes: TrialChange[]
  note?: string | null
}

export interface ExperimentDetail extends ExperimentSummary {
  trials: ExperimentTrial[]
  ratings: ExperimentRating[]
  /** 配方快照，形状由业务侧决定；当前只保留，不在页面上渲染。 */
  payload: unknown
}

export interface ExperimentPage {
  items: ExperimentSummary[]
  total: number
}

export interface ExperimentListQuery {
  state?: ExperimentState
  limit?: number
  offset?: number
}

export interface CreateExperimentInput {
  result_ref: string
  option_id?: string
}

export interface TrialInput {
  made_at: string
  changes: TrialChangeInput[]
  note?: string
}

export interface RatingInput {
  score: number
  tasty: boolean | null
  comment?: string
}
