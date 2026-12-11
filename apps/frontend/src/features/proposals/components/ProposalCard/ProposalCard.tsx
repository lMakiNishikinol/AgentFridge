import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { NavLink, useNavigate } from 'react-router'
import { z } from 'zod'
import { http } from '@/shared/api/http'
import { readApiData, requestErrorMessage } from '@/shared/api/apiResponse'
import { newOperationKey } from '@/shared/api/operationKey'
import { queryKeys } from '@/shared/query/queryKeys'
import { useSession } from '@/features/session/hooks/useSession'
import { Button } from '@/shared/components/ui/Button/Button'
import {
  confirmBlockReason,
  experimentOptionId,
  experimentPath,
  fieldLabels,
  issueTone,
  missingProfileVersion,
  proposalSchema,
  stateLabel,
  type ProposalIssue,
} from '@/features/proposals/api/proposalProtocol'
import styles from './ProposalCard.module.css'

const OPTION_FIELD = /^payload\.options\.\d+\./

function issueClass(issue: ProposalIssue) {
  return issueTone(issue.severity) === 'hard' ? styles.error : styles.warning
}

function IssueList({ issues }: { issues: ProposalIssue[] }) {
  if (issues.length === 0) return null
  return (
    <ul className={styles.issues}>
      {issues.map((issue, index) => (
        <li key={issue.code ?? `${index}`} className={issueClass(issue)}>
          {issue.message}
        </li>
      ))}
    </ul>
  )
}

export default function ProposalCard({ resultRef }: { resultRef: string }) {
  const { session } = useSession()
  const client = useQueryClient()
  const navigate = useNavigate()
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
        proposalSchema,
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
  // 画像版本缺失或复核被阻断时，确认必须停用并说明原因，而不是让整卡解析失败。
  const block = confirmBlockReason(data)
  const blocked = Boolean(block)
  const optionSelected =
    data.kind === 'meal' && data.confirmable_option_ids.includes(selected)
  const confirmable =
    ready && !blocked && !missingProfileVersion(data) && data.state !== 'rejected'
  const generalIssues = data.option_issues.filter(
    (issue) => !OPTION_FIELD.test(issue.field ?? ''),
  )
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
              {data.option_issues
                .filter((issue) =>
                  (issue.field ?? '').startsWith(`payload.options.${optionIndex}.`),
                )
                .map((issue, index) => (
                  <p className={issueClass(issue)} key={issue.code ?? index}>
                    {issue.message}
                  </p>
                ))}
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
      <IssueList issues={generalIssues} />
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
        {block && (
          <p className={styles.blocked} role="alert">
            {block}
          </p>
        )}
        {data.state !== 'confirmed' && data.kind !== 'profile_inference' && (
          <>
            <Button
              disabled={
                !confirmable ||
                decision.isPending ||
                (data.kind === 'meal' && !optionSelected)
              }
              onClick={() => decision.mutate('confirm')}
            >
              {decision.isPending
                ? '提交中…'
                : data.kind === 'meal'
                  ? '采用所选菜谱'
                  : '确认更新画像'}
            </Button>
            {data.state !== 'rejected' && (
              <Button
                variant="outline"
                disabled={decision.isPending}
                onClick={() => decision.mutate('reject')}
              >
                拒绝
              </Button>
            )}
            <Button variant="ghost" onClick={() => void query.refetch()}>
              刷新状态
            </Button>
          </>
        )}
        {data.kind === 'meal' &&
          (data.state === 'confirmed' || data.confirmable) && (
            <Button
              variant="outline"
              onClick={() =>
                navigate(
                  experimentPath(
                    data.result_ref,
                    experimentOptionId(data, selected),
                  ),
                )
              }
            >
              加入实验
            </Button>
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
