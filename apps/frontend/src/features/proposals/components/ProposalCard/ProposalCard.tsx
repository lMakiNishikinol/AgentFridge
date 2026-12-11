import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { NavLink } from 'react-router'
import { z } from 'zod'
import { http } from '@/shared/api/http'
import { readApiData, requestErrorMessage } from '@/shared/api/apiResponse'
import { newOperationKey } from '@/shared/api/operationKey'
import { queryKeys } from '@/shared/query/queryKeys'
import { useSession } from '@/features/session/hooks/useSession'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './ProposalCard.module.css'
const ingredient = z.object({
  name: z.string(),
  quantity: z.string().nullable().optional(),
  unit: z.string().nullable().optional(),
})
const meal = z.object({
  options: z.array(
    z.object({
      option_id: z.string(),
      title: z.string(),
      mode: z.string(),
      ingredients: z.array(ingredient),
      additional_ingredients: z.array(ingredient).optional(),
      steps: z.array(z.string()),
    }),
  ),
  recommended_option_id: z.string().nullable().optional(),
})
const health = z.object({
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
  option_issues: z.array(z.object({ message: z.string(), field: z.string().nullable().optional() })),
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
    profile_version: z.number(),
  }),
  sources: z.array(z.object({ title: z.string(), source_ref: z.string() })),
})
const schema = z.discriminatedUnion('kind', [
  common.extend({ kind: z.literal('meal'), payload: meal }),
  common.extend({ kind: z.literal('health'), payload: health }),
  common.extend({
    kind: z.literal('profile_inference'),
    payload: z.object({ summary: z.string() }),
  }),
])
const statuses = {
  draft: '草稿',
  needs_input: '待补充',
  reviewed: '已复核',
  confirmed: '已确认',
  rejected: '已拒绝',
  expired: '已过期',
}
// 后端 T05 把复核未通过落成 state=rejected；它不是用户拒绝，文案必须分开。
function stateLabel(state: keyof typeof statuses, reviewStatus?: string) {
  if (state === 'rejected' && reviewStatus === 'blocked') return '复核未通过'
  return statuses[state]
}
const fieldLabels: Record<string, string> = {
  energy_kcal_target: '每日能量目标（kcal）',
  protein_g_target: '每日蛋白质目标（g）',
  preferences: '明确偏好',
  excluded_foods: '排除食物',
  vitamin_targets: '维生素目标',
}
export default function ProposalCard({ resultRef }: { resultRef: string }) {
  const { session } = useSession()
  const client = useQueryClient()
  const [choice, setChoice] = useState<{ hash: string; id: string } | null>(
    null,
  )
  const scope = session.mode === 'preview' ? 'preview' : 'household'
  const query = useQuery({
    queryKey: queryKeys.proposal(scope, resultRef),
    enabled: session.mode === 'api',
    queryFn: async ({ signal }) =>
      readApiData(
        (
          await http.get<unknown>(
            `/proposals/${encodeURIComponent(resultRef)}`,
            { signal },
          )
        ).data,
        schema,
      ),
    retry: false,
  })
  const data = query.data
  const decision = useMutation({
    mutationFn: async (action: 'confirm' | 'reject') => {
      if (!data) return
      const response = await http.post<unknown>(
        `/proposals/${encodeURIComponent(resultRef)}/${action}`,
        {
          result_ref: data.result_ref,
          expected_proposal_version: data.proposal_version,
          payload_hash: data.payload_hash,
          expected_inventory_version:
            data.expected_versions.inventory_version ?? null,
          expected_profile_version: data.expected_versions.profile_version,
          selected_option_id:
            data.kind === 'meal' ? (choice?.id ?? null) : null,
        },
        { headers: { 'Idempotency-Key': newOperationKey() } },
      )
      readApiData(response.data, z.object({ result_ref: z.string() }))
    },
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.scope(scope) }),
  })
  if (query.isPending)
    return (
      <section className={styles.card} role="status">
        正在读取提案…
      </section>
    )
  if (query.isError || !data)
    return (
      <section className={styles.card}>
        <p role="alert">{requestErrorMessage(query.error)}</p>
        <Button variant="outline" onClick={() => void query.refetch()}>
          重新读取
        </Button>
      </section>
    )
  const ready = data.confirmable
  const selected = choice?.hash === data.payload_hash ? choice.id : ''
  return (
    <section
      className={styles.card}
      aria-label={data.kind === 'meal' ? '菜谱提案' : '画像提案'}
    >
      <header>
        <h2>
          {data.kind === 'meal'
            ? '选择这一餐'
            : data.kind === 'health'
              ? '核对家庭画像变更'
              : '偏好推测'}
        </h2>
        <span>{stateLabel(data.state, data.review_status)}</span>
      </header>
      {data.kind === 'meal' ? (
        <div className={styles.options}>
          {data.payload.options.map((option, optionIndex) => (
            <label key={option.option_id} className={styles.option}>
              <span className={styles.optionTitle}>
                <input
                  type="radio"
                  name={`proposal-${resultRef}`}
                  checked={selected === option.option_id}
                  disabled={!data.confirmable_option_ids.includes(option.option_id) || decision.isPending}
                  onChange={() =>
                    setChoice({ hash: data.payload_hash, id: option.option_id })
                  }
                />
                {option.title}
                {data.payload.recommended_option_id === option.option_id && (
                  <small>推荐</small>
                )}
              </span>
              <p>
                {option.ingredients
                  .map((item) =>
                    `${item.name} ${item.quantity ?? ''}${item.unit ?? ''}`.trim(),
                  )
                  .join('、')}
              </p>
              {Boolean(option.additional_ingredients?.length) && (
                <p>
                  需补充：
                  {option.additional_ingredients
                    ?.map((item) => item.name)
                    .join('、')}
                </p>
              )}
              <ol>
                {option.steps.map((step, index) => (
                  <li key={index}>{step}</li>
                ))}
              </ol>
              {data.option_issues.filter((issue) => (issue.field ?? '').startsWith(`payload.options.${optionIndex}.`)).map((issue, index) => <p className={styles.error} key={index}>{issue.message}</p>)}
            </label>
          ))}
        </div>
      ) : data.kind === 'health' ? (
        <>
          <p>依据：{data.payload.source_text}</p>
          <dl className={styles.changes}>
            {Object.entries(data.payload.changes).map(([field, value]) => (
              <div key={field}>
                <dt>{fieldLabels[field] ?? field}</dt>
                <dd>
                  {Array.isArray(value)
                    ? value.length
                      ? value
                          .map((item) =>
                            typeof item === 'string'
                              ? item
                              : `${item.vitamin_id} ${item.value}${item.unit}`,
                          )
                          .join('、')
                      : '清空'
                    : value}
                </dd>
              </div>
            ))}
          </dl>
        </>
      ) : (
        <p>{data.payload.summary}</p>
      )}
      {data.sources.length > 0 && (
        <details>
          <summary>依据与来源</summary>
          {data.sources.map((source) => (
            <p key={source.source_ref}>
              {source.title} · {source.source_ref}
            </p>
          ))}
        </details>
      )}
      {decision.isError && (
        <p className={styles.error} role="alert">
          {requestErrorMessage(decision.error)}
        </p>
      )}
      <footer>
        {data.kind !== 'profile_inference' &&
          data.state !== 'confirmed' &&
          data.state !== 'rejected' && (
            <>
              <Button
                disabled={
                  !ready ||
                  decision.isPending ||
                  (data.kind === 'meal' && !data.confirmable_option_ids.includes(selected))
                }
                onClick={() => decision.mutate('confirm')}
              >
                {decision.isPending
                  ? '提交中…'
                  : data.kind === 'meal'
                    ? '采用所选菜谱'
                    : '确认更新画像'}
              </Button>
              <Button
                variant="outline"
                disabled={decision.isPending}
                onClick={() => decision.mutate('reject')}
              >
                拒绝
              </Button>
              <Button variant="ghost" onClick={() => void query.refetch()}>
                刷新状态
              </Button>
            </>
          )}
        {data.state === 'confirmed' && (
          <NavLink to={data.kind === 'meal' ? '/recipes' : '/profile'}>
            查看{data.kind === 'meal' ? '菜谱记录' : '家庭画像'}
          </NavLink>
        )}
        {!ready && data.state !== 'confirmed' && data.state !== 'rejected' && (
          <span>
            当前状态：{stateLabel(data.state, data.review_status)} ·{' '}
            {data.review_status === 'passed' ? '已通过复核' : '尚未通过复核'}
          </span>
        )}
      </footer>
    </section>
  )
}
