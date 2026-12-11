import { z } from 'zod'

// 提案读接口（GET /api/v1/proposals/{result_ref}）的前端契约与展示映射。
// 只放纯数据与纯函数，组件与测试共用同一份口径。
const ingredientSchema = z.object({
  name: z.string(),
  quantity: z.string().nullable().optional(),
  unit: z.string().nullable().optional(),
})
const issueSchema = z.object({
  code: z.string().optional(),
  message: z.string(),
  field: z.string().nullable().optional(),
  severity: z.enum(['hard', 'missing', 'warning']).optional(),
})
const mealSchema = z.object({
  options: z.array(
    z.object({
      option_id: z.string(),
      title: z.string(),
      mode: z.string(),
      ingredients: z.array(ingredientSchema),
      additional_ingredients: z.array(ingredientSchema).optional(),
      steps: z.array(z.string()),
    }),
  ),
  recommended_option_id: z.string().nullable().optional(),
})
const healthSchema = z.object({
  source_text: z.string(),
  changes: z.object({
    energy_kcal_target: z.string().optional(),
    protein_g_target: z.string().optional(),
    preferences: z.array(z.string()).optional(),
    excluded_foods: z.array(z.string()).optional(),
    vitamin_targets: z
      .array(
        z.object({
          vitamin_id: z.string(),
          value: z.string(),
          unit: z.string(),
        }),
      )
      .optional(),
  }),
})
const common = z.object({
  confirmable: z.boolean(),
  confirmable_option_ids: z.array(z.string()),
  option_issues: z.array(issueSchema),
  result_ref: z.string(),
  proposal_version: z.number().int(),
  payload_hash: z.string(),
  state: z.enum([
    'draft',
    'needs_input',
    'reviewed',
    'confirmed',
    'rejected',
    'expired',
  ]),
  hard_ok: z.boolean().nullable(),
  review_status: z.string().optional(),
  expires_at: z.string(),
  expected_versions: z.object({
    inventory_version: z.number().nullable().optional(),
    // 画像版本可能缺失：旧提案没有绑定画像版本，卡片仍要能正常解析。
    profile_version: z.number().int().nullable(),
  }),
  sources: z.array(z.object({ title: z.string(), source_ref: z.string() })),
})
export const proposalSchema = z.discriminatedUnion('kind', [
  common.extend({ kind: z.literal('meal'), payload: mealSchema }),
  common.extend({ kind: z.literal('health'), payload: healthSchema }),
  common.extend({
    kind: z.literal('profile_inference'),
    payload: z.object({ summary: z.string() }),
  }),
])
export type ProposalData = z.infer<typeof proposalSchema>
export type ProposalKind = ProposalData['kind']
export type ProposalIssue = z.infer<typeof issueSchema>

export const proposalStatusLabels = {
  draft: '草稿',
  needs_input: '待补充',
  reviewed: '已复核',
  confirmed: '已确认',
  rejected: '已拒绝',
  expired: '已过期',
} as const
export type ProposalState = keyof typeof proposalStatusLabels

// 后端 T05 把复核未通过落成 state=rejected；它不是用户拒绝，文案必须分开。
export function stateLabel(state: ProposalState, reviewStatus?: string): string {
  if (state === 'rejected' && reviewStatus === 'blocked') return '复核未通过'
  return proposalStatusLabels[state]
}

export const fieldLabels: Record<string, string> = {
  energy_kcal_target: '每日能量目标（kcal）',
  protein_g_target: '每日蛋白质目标（g）',
  preferences: '明确偏好',
  excluded_foods: '排除食物',
  vitamin_targets: '维生素目标',
}

export const proposalKindLabels: Record<ProposalKind, string> = {
  meal: '菜谱',
  health: '画像变更',
  profile_inference: '偏好推测',
}

export function proposalKindLabel(kind: ProposalKind): string {
  return proposalKindLabels[kind]
}

/** hard 项红色，其余（missing/warning）黄色。 */
export function issueTone(severity: ProposalIssue['severity']): 'hard' | 'warning' {
  return severity === 'hard' ? 'hard' : 'warning'
}

export function missingProfileVersion(data: ProposalData): boolean {
  return data.expected_versions.profile_version === null
}

/** 确认被明确阻断时的原因；其他不可确认情形沿用原有状态说明。 */
export function confirmBlockReason(data: ProposalData): string | null {
  if (data.state === 'rejected' && data.review_status === 'blocked') {
    return '复核未通过，不能确认。'
  }
  if (missingProfileVersion(data)) return '缺少画像版本，需重新生成提案。'
  return null
}

export function experimentOptionId(
  data: ProposalData,
  selected?: string | null,
): string | null {
  if (data.kind !== 'meal') return null
  if (selected && data.confirmable_option_ids.includes(selected)) return selected
  return data.confirmable_option_ids[0] ?? null
}

/** 加入实验：菜谱页按 experiment/option 查询参数接入既有实验流程。 */
export function experimentPath(resultRef: string, optionId?: string | null): string {
  const query = `experiment=${encodeURIComponent(resultRef)}`
  return optionId ? `/recipes?${query}&option=${encodeURIComponent(optionId)}` : `/recipes?${query}`
}
