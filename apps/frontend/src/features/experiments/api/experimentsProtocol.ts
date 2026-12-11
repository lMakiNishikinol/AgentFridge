import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import type {
  CreateExperimentInput,
  ExperimentDetail,
  ExperimentPage,
  ExperimentSummary,
  RatingInput,
  TrialChange,
  TrialInput,
} from '../types/experiments.ts'

// 回包形状对齐 app/experiments/schemas.py；写回执多出的字段由 zod 丢弃。
export const experimentStateSchema = z.enum([
  'saved',
  'tried',
  'rated',
  'promoted',
  'discarded',
])

const ratingSchema = z.object({
  score: z.number().int().min(1).max(5),
  // 缺失口感与“一般”不同，这里补成显式 null，页面无需再分支。
  tasty: z.boolean().nullable().default(null),
  comment: z.string().nullable().optional(),
})

const summarySchema = z.object({
  experiment_ref: z.string().min(1),
  state: experimentStateSchema,
  // 来自提案选项标题；提案选项没有标题时为 null。
  title: z.string().nullable(),
  version: z.number().int().nonnegative(),
  recipe_id: z.string().nullable().optional(),
  result_ref: z.string().nullable().optional(),
  trial_count: z.number().int().nonnegative(),
  latest_rating: ratingSchema.nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
})

const trialChangeSchema = z.object({
  field: z.string(),
  // 后端 ExperimentChange 的 from/to 是 Any，不能假设一定是字符串。
  from: z.unknown().optional(),
  to: z.unknown().optional(),
})

const trialSchema = z.object({
  made_at: z.string(),
  changes: z.array(trialChangeSchema).default([]),
  note: z.string().nullable().optional(),
})

const pageSchema = z.object({
  items: z.array(summarySchema),
  total: z.number().int().nonnegative(),
})

const detailSchema = summarySchema.extend({
  trials: z.array(trialSchema),
  ratings: z.array(ratingSchema),
  payload: z.unknown(),
})

export function readExperimentPage(body: unknown): ExperimentPage {
  return readApiData(body, pageSchema)
}

export function readExperimentDetail(body: unknown): ExperimentDetail {
  return readApiData(body, detailSchema)
}

/** GET /experiments 的查询参数；state 为空表示不筛选。 */
export function experimentListParams(query: {
  state?: string
  limit?: number
  offset?: number
}): Record<string, string | number> {
  const { state, limit = 20, offset = 0 } = query
  const params: Record<string, string | number> = { limit, offset }
  if (state && state !== 'all') params.state = state
  return params
}

export interface TrialPayload {
  made_at: string
  changes?: { field: string; from: string | null; to: string | null }[]
  note?: string
}

/** 记录试做：改动可以全空，此时只提交日期（与可选 note）。 */
export function trialPayload(input: TrialInput): TrialPayload {
  const changes = input.changes
    .map((change) => ({
      field: change.field.trim(),
      from: change.from?.trim() ?? '',
      to: change.to?.trim() ?? '',
    }))
    // 只填了一半的行不算一条改动记录。
    .filter((change) => change.field !== '')
    .map((change) => ({
      field: change.field,
      from: change.from === '' ? null : change.from,
      to: change.to === '' ? null : change.to,
    }))
  const note = input.note?.trim() ?? ''
  const payload: TrialPayload = { made_at: input.made_at.trim() }
  if (changes.length) payload.changes = changes
  if (note) payload.note = note
  return payload
}

export interface RatingPayload {
  score: number
  tasty: boolean | null
  comment?: string
}

/** 评价：score 1..5，tasty 三选已在调用侧转成 boolean|null。 */
export function ratingPayload(input: RatingInput): RatingPayload {
  const comment = input.comment?.trim() ?? ''
  const payload: RatingPayload = { score: input.score, tasty: input.tasty }
  if (comment) payload.comment = comment
  return payload
}

export interface CreateExperimentPayload {
  result_ref: string
  option_id?: string
}

export function createExperimentPayload(
  input: CreateExperimentInput,
): CreateExperimentPayload {
  const optionId = input.option_id?.trim() ?? ''
  const payload: CreateExperimentPayload = { result_ref: input.result_ref.trim() }
  if (optionId) payload.option_id = optionId
  return payload
}

/**
 * “转历史”需要当前版本有“明确好吃”的评分。明确不好吃、或只有“一般”，
 * 都不显示按钮；还没有评分时保留按钮，让后端 409 说明缺哪一步。
 * 已转历史或已放弃不再提供该操作。
 */
export function canPromote(summary: ExperimentSummary): boolean {
  if (summary.state === 'promoted' || summary.state === 'discarded') return false
  const latest = summary.latest_rating
  return !latest || latest.tasty === true
}

function displayChangeValue(value: unknown): string {
  if (value === null || value === undefined) return '未记录'
  if (typeof value === 'string') return value.trim() === '' ? '未记录' : value
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** 试做改动的一行展示文案。 */
export function changeSummary(change: TrialChange): string {
  return `${change.field}：${displayChangeValue(change.from)} → ${displayChangeValue(change.to)}`
}
