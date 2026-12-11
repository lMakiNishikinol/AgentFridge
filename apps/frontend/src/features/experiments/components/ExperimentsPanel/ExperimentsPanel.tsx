import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import DataState from '@/shared/components/DataState/DataState'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import {
  useExperimentCreate,
  useExperiments,
} from '@/features/experiments/hooks/useExperiments'
import {
  mergeExperimentPages,
  readExperimentPrefill,
} from '@/features/experiments/api/experimentsProtocol'
import {
  experimentFilterStates,
  experimentStateLabels,
  type ExperimentFilter,
} from '@/features/experiments/types/experiments'
import ExperimentCard from '@/features/experiments/components/ExperimentCard/ExperimentCard'
import styles from './ExperimentsPanel.module.css'

/**
 * 实验配方区：挂在菜谱页内，不新增路由与导航。
 * 建实验入口从 /recipes?experiment=<result_ref>&option=<option_id> 带入，
 * 用户不必再手输结果编号；option_id 仍可在此改选。
 */
export default function ExperimentsPanel() {
  const [searchParams, setSearchParams] = useSearchParams()
  const prefill = readExperimentPrefill(searchParams)
  // 只用于比较的两个参数值，避免把对象放进 effect 依赖。
  const prefillKey = `${prefill?.result_ref ?? ''}|${prefill?.option_id ?? ''}`
  const appliedPrefill = useRef<string | null>(null)
  const [state, setState] = useState<ExperimentFilter>('all')
  const [resultRef, setResultRef] = useState(prefill?.result_ref ?? '')
  const [optionId, setOptionId] = useState(prefill?.option_id ?? '')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const { query, available } = useExperiments(state)
  const create = useExperimentCreate()
  const { items, total } = mergeExperimentPages(query.data?.pages ?? [])

  // 提案卡的“加入实验”会带着参数跳进来；同一个 prefill 只填一次，
  // 之后用户手改的内容不会被覆盖。参数被清掉（建完实验）后允许再次带入。
  useEffect(() => {
    if (!prefill) {
      appliedPrefill.current = null
      return
    }
    if (appliedPrefill.current === prefillKey) return
    appliedPrefill.current = prefillKey
    setResultRef(prefill.result_ref)
    setOptionId(prefill.option_id ?? '')
    setNotice('已从提案带入实验结果，确认后即可建立实验。')
    setError('')
  }, [prefill, prefillKey])

  function submit(event: FormEvent) {
    event.preventDefault()
    const value = resultRef.trim()
    if (!value) return
    setNotice('')
    setError('')
    create.mutate(
      { result_ref: value, option_id: optionId },
      {
        onSuccess: () => {
          setResultRef('')
          setOptionId('')
          setNotice('实验已建立')
          // 清掉带入参数，重进菜谱页不会又冒出一份待建实验。
          if (searchParams.has('experiment') || searchParams.has('option')) {
            setSearchParams({}, { replace: true })
          }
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
          {query.data ? `${items.length} / ${total} 条` : ''}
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
        <Input
          aria-label="提案选项编号"
          placeholder="选项编号（option_id，可空）"
          maxLength={64}
          value={optionId}
          onChange={(event) => setOptionId(event.target.value)}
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
          onChange={(event) => {
            // state 进了 queryKey，筛选一换 offset 就从 0 重新开始。
            setState(event.target.value as ExperimentFilter)
          }}
        >
          <option value="all">全部状态</option>
          {experimentFilterStates.map((key) => (
            <option key={key} value={key}>
              {experimentStateLabels[key]}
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
        <>
          {items.map((item) => (
            <ExperimentCard summary={item} key={item.experiment_ref} />
          ))}
          {query.hasNextPage && (
            <div className={styles.more}>
              <Button
                size="sm"
                variant="outline"
                disabled={query.isFetchingNextPage}
                onClick={() => {
                  void query.fetchNextPage()
                }}
              >
                {query.isFetchingNextPage ? '加载中…' : '加载更多'}
              </Button>
              <span>
                已显示 {items.length} / {total} 条
              </span>
            </div>
          )}
        </>
      ) : (
        <DataState kind="empty" title="还没有实验配方" />
      )}
    </section>
  )
}
