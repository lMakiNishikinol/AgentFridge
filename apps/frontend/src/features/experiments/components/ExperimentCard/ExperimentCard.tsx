import { useState } from 'react'
import { BookOpen, Plus } from 'lucide-react'
import { Button } from '@/shared/components/ui/Button/Button'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import { useExperimentActions, useExperimentDetail } from '@/features/experiments/hooks/useExperiments'
import {
  canPromote,
  changeSummary,
} from '@/features/experiments/api/experimentsProtocol'
import {
  experimentStateLabels,
  tastyChoiceLabels,
  type ExperimentSummary,
} from '@/features/experiments/types/experiments'
import { businessDate, displayTime } from '@/shared/utils/businessTime'
import TrialDialog from '@/features/experiments/components/TrialDialog/TrialDialog'
import RatingDialog from '@/features/experiments/components/RatingDialog/RatingDialog'
import styles from './ExperimentCard.module.css'

function tastyLabel(tasty: boolean | null): string {
  if (tasty === true) return tastyChoiceLabels.tasty
  if (tasty === false) return tastyChoiceLabels.not_tasty
  return '口感未评价'
}

export default function ExperimentCard({
  summary,
}: {
  summary: ExperimentSummary
}) {
  const { trial, rating, promote } = useExperimentActions()
  const [trialTrigger, setTrialTrigger] = useState<HTMLElement | null>(null)
  const [ratingTrigger, setRatingTrigger] = useState<HTMLElement | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  // 回执 already_promoted 表示这次没有重复写库；按钮就地收起，不再给第二次机会。
  const [promotedAlready, setPromotedAlready] = useState(false)
  const detail = useExperimentDetail(summary.experiment_ref, expanded)
  // 只认当前版本的最近评分；title 可能为空。
  const latest = summary.latest_rating ?? null
  const title = summary.title ?? '未命名实验配方'

  function runPromote() {
    setNotice('')
    setError('')
    promote.mutate(summary.experiment_ref, {
      onSuccess: (result) => {
        if (result.already_promoted) {
          setPromotedAlready(true)
          setNotice('这个实验之前已经转过历史，本次没有重复写入。')
          return
        }
        setNotice('已转为历史菜谱')
      },
      // 409 EXPERIMENT_NOT_TASTY / NOT_TRIED 在这里按中文提示露出，不吞错。
      onError: (cause) => setError(requestErrorMessage(cause)),
    })
  }

  return (
    <article className={styles.card}>
      <div className={styles.meta}>
        <span className={styles.state}>
          {experimentStateLabels[summary.state]}
        </span>
        <span>v{summary.version}</span>
        <span>试做 {summary.trial_count} 次</span>
        <span>
          {latest
            ? `最近评分 ${latest.score}/5 · ${tastyLabel(latest.tasty)}`
            : '暂无评分'}
        </span>
      </div>
      <h3>{title}</h3>
      <p className={styles.ref}>
        {summary.experiment_ref} · 更新于 {displayTime(summary.updated_at)}
      </p>
      <div className={styles.actions}>
        <Button
          size="sm"
          variant="outline"
          disabled={trial.isPending}
          onClick={(event) => {
            setNotice('')
            setError('')
            setTrialTrigger(event.currentTarget)
          }}
        >
          <Plus size={13} />
          记录试做
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={rating.isPending}
          onClick={(event) => {
            setNotice('')
            setError('')
            setRatingTrigger(event.currentTarget)
          }}
        >
          评价
        </Button>
        {canPromote(summary) && !promotedAlready && (
          <Button size="sm" disabled={promote.isPending} onClick={runPromote}>
            {promote.isPending ? '转换中…' : '转历史'}
          </Button>
        )}
        {promotedAlready && <span className={styles.muted}>已转过历史</span>}
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={expanded}
          onClick={() => setExpanded((current) => !current)}
        >
          <BookOpen size={13} />
          {expanded ? '收起记录' : '试做记录'}
        </Button>
      </div>
      {notice && (
        <p className={styles.notice} role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {expanded && (
        <div className={styles.detail}>
          {detail.isError ? (
            <p className={styles.error} role="alert">
              {requestErrorMessage(detail.error)}
            </p>
          ) : !detail.data ? (
            <p className={styles.muted}>正在读取试做记录…</p>
          ) : (
            <>
              {detail.data.trials.length ? (
                <ul className={styles.trials}>
                  {detail.data.trials.map((item) => (
                    <li key={item.trial_ref}>
                      <strong>{businessDate(item.made_at)}</strong>
                      <span>
                        {item.changes.length
                          ? item.changes.map(changeSummary).join('；')
                          : '记录试做，未填写改动'}
                      </span>
                      {item.note && <span>{item.note}</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className={styles.muted}>还没有试做记录</p>
              )}
              <p className={styles.muted}>
                评价记录 {detail.data.ratings.length} 条
              </p>
            </>
          )}
        </div>
      )}
      {trialTrigger && (
        <TrialDialog
          title={title}
          trigger={trialTrigger}
          onClose={() => setTrialTrigger(null)}
          onSave={async (input) => {
            await trial.mutateAsync({
              experimentRef: summary.experiment_ref,
              input,
            })
            setTrialTrigger(null)
            setNotice('试做已记录')
          }}
        />
      )}
      {ratingTrigger && (
        <RatingDialog
          title={title}
          trigger={ratingTrigger}
          onClose={() => setRatingTrigger(null)}
          onSave={async (input) => {
            await rating.mutateAsync({
              experimentRef: summary.experiment_ref,
              input,
            })
            setRatingTrigger(null)
            setNotice('评价已保存')
          }}
        />
      )}
    </article>
  )
}
