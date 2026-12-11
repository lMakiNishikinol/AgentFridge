import { useState, type FormEvent } from 'react'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import DataState from '@/shared/components/DataState/DataState'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import {
  useExperimentCreate,
  useExperiments,
} from '@/features/experiments/hooks/useExperiments'
import {
  experimentStateLabels,
  type ExperimentState,
} from '@/features/experiments/types/experiments'
import ExperimentCard from '@/features/experiments/components/ExperimentCard/ExperimentCard'
import styles from './ExperimentsPanel.module.css'

/** 实验配方区：挂在菜谱页内，不新增路由与导航。 */
export default function ExperimentsPanel() {
  const [state, setState] = useState<ExperimentState | 'all'>('all')
  const [resultRef, setResultRef] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const { query, available } = useExperiments(state)
  const create = useExperimentCreate()
  const items = query.data?.items ?? []

  function submit(event: FormEvent) {
    event.preventDefault()
    const value = resultRef.trim()
    if (!value) return
    setNotice('')
    setError('')
    create.mutate(
      { result_ref: value },
      {
        onSuccess: () => {
          setResultRef('')
          setNotice('实验已建立')
        },
        onError: (cause) => setError(requestErrorMessage(cause)),
      },
    )
  }

  return (
    <section className={styles.panel} aria-label="实验配方区">
      <div className={styles.heading}>
        <div>
          <h2>实验配方区</h2>
          <p>先记录试做，再评价口感；被评为“好吃”后才能转为历史菜谱。</p>
        </div>
        <span>
          {query.data ? `${items.length} / ${query.data.total} 条` : ''}
        </span>
      </div>
      <form className={styles.controls} onSubmit={submit}>
        <Input
          aria-label="提案结果编号"
          placeholder="提案结果编号（result_ref）"
          maxLength={64}
          value={resultRef}
          onChange={(event) => setResultRef(event.target.value)}
        />
        <Button
          type="submit"
          size="sm"
          variant="outline"
          disabled={create.isPending || !available || !resultRef.trim()}
        >
          {create.isPending ? '建立中…' : '建立实验'}
        </Button>
        <label className={styles.visuallyHidden} htmlFor="experiment-state">
          实验状态
        </label>
        <select
          id="experiment-state"
          value={state}
          onChange={(event) =>
            setState(event.target.value as ExperimentState | 'all')
          }
        >
          <option value="all">全部状态</option>
          {Object.entries(experimentStateLabels).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </form>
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
      {!available ? (
        <DataState kind="empty" title="预览或未登录时不读取实验配方" />
      ) : query.isPending ? (
        <DataState kind="loading" title="正在读取实验配方…" />
      ) : query.isError ? (
        <DataState
          kind="error"
          title="实验配方暂不可用"
          error={query.error}
          onRetry={() => {
            void query.refetch()
          }}
        />
      ) : items.length ? (
        items.map((item) => (
          <ExperimentCard summary={item} key={item.experiment_ref} />
        ))
      ) : (
        <DataState kind="empty" title="还没有实验配方" />
      )}
    </section>
  )
}
