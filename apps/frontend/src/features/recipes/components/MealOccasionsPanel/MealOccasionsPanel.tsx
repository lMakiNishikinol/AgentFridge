import { queryKeys } from '@/shared/query/queryKeys'
import styles from './MealOccasionsPanel.module.css'
import { useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  createMealOccasion,
  correctMealOccasion,
  deleteMealOccasion,
  listMealOccasions,
  recordMealActivity,
  type MealOccasion,
} from '@/features/recipes/api/mealOccasionsApi'
import { apiFailure } from '@/shared/api/apiResponse'
import { newOperationKey } from '@/shared/api/operationKey'
import { Button } from '@/shared/components/ui/Button/Button'
import { businessDate } from '@/shared/utils/businessTime'

export default function MealOccasionsPanel({ recipeId }: { recipeId: string }) {
  const client = useQueryClient()
  const [deleting, setDeleting] = useState(false)
  const history = useQuery({
    queryKey: [...queryKeys.recipes('household'), 'meal-occasions', recipeId],
    queryFn: ({ signal }) => listMealOccasions(recipeId, signal),
  })
  const [selection, setSelection] = useState<MealOccasion | null>(null)
  const [day, setDay] = useState(businessDate)
  const [feedback, setFeedback] = useState(false)
  const [tasted, setTasted] = useState(false)
  const [taste, setTaste] = useState('')
  const [effort, setEffort] = useState('')
  const [reason, setReason] = useState('')
  const [consensus, setConsensus] = useState(false)
  const [recipeVersion, setRecipeVersion] = useState<
    'unknown' | 'unchanged' | 'changed'
  >('unknown')
  const [changed, setChanged] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const lastAttempt = useRef<{ signature: string; key: string } | null>(null)
  const submitting = useRef(false)

  function resetFeedback() {
    setFeedback(false)
    setTasted(false)
    setTaste('')
    setEffort('')
    setReason('')
    setConsensus(false)
    setRecipeVersion('unknown')
    setChanged('')
  }

  async function submit(
    signature: string,
    action: (key: string) => Promise<MealOccasion>,
  ) {
    if (submitting.current) return false
    submitting.current = true
    if (lastAttempt.current?.signature !== signature) {
      lastAttempt.current = { signature, key: newOperationKey() }
    }
    setBusy(true)
    setMessage('')
    try {
      const saved = await action(lastAttempt.current.key)
      lastAttempt.current = null
      setSelection(saved)
      setMessage('已记录')
      void client.invalidateQueries({
        queryKey: queryKeys.recipes('household'),
      })
      return true
    } catch (error) {
      if (apiFailure(error)?.code === 'VERSION_CONFLICT') {
        lastAttempt.current = null
        setSelection(null)
        void history.refetch()
        setMessage('这顿已更新，请重新选择后再提交。')
      } else {
        setMessage('这次记录未确认，可重试。')
      }
      return false
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  function newMeal(reusePreparation: boolean) {
    const from = reusePreparation ? (selection?.id ?? null) : null
    void submit(JSON.stringify(['new', day, from]), (key) =>
      createMealOccasion(recipeId, day || null, from, key),
    )
    resetFeedback()
  }

  async function record(kind: 'prepared' | 'eaten' | 'evaluation') {
    if (!selection) return
    const input =
      kind === 'evaluation'
        ? {
            kind,
            tasted,
            taste: tasted ? taste || null : null,
            willingness: effort || null,
            feedback: reason.trim() || null,
            recipe_unchanged: recipeVersion === 'unchanged',
            actual_changes:
              recipeVersion === 'changed' ? changed.trim() || null : null,
            modification_mentioned: recipeVersion === 'changed',
            household_consensus: consensus,
          }
        : { kind }
    const meal = selection
    const saved = await submit(
      JSON.stringify([meal.id, meal.version, input]),
      (key) => recordMealActivity(meal, input, key),
    )
    if (!saved) return
    if (kind === 'evaluation') {
      resetFeedback()
    } else {
      setTasted(kind === 'eaten')
      setFeedback(true)
    }
  }

  return (
    <section className={styles.panel}>
      <h3>实际用餐</h3>
      {history.isError && <p role="status">用餐记录暂时读不到。</p>}
      <label>
        当前这顿
        <select
          value={selection?.id ?? ''}
          disabled={busy}
          onChange={(event) => {
            const item =
              history.data?.find((item) => item.id === event.target.value) ??
              null
            setSelection(item)
            setDay(item?.occurred_on ?? businessDate())
            setDeleting(false)
            resetFeedback()
          }}
        >
          <option value="">选择已有的一顿</option>
          {history.data?.map((item) => (
            <option value={item.id} key={item.id}>
              {item.occurred_on ?? '日期未确认'} · {item.id.slice(-6)}
            </option>
          ))}
        </select>
      </label>
      <label>
        实际用餐日期
        <input
          type="date"
          max={businessDate()}
          value={day}
          onChange={(event) => setDay(event.target.value)}
        />
      </label>
      <Button variant="outline" disabled={busy} onClick={() => newMeal(false)}>
        记录另一顿
      </Button>
      {selection?.preparation_id && (
        <Button variant="outline" disabled={busy} onClick={() => newMeal(true)}>
          同锅另吃一顿
        </Button>
      )}
      {selection && (
        <div className={styles.actions}>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => {
              const meal = selection
              void submit(
                JSON.stringify(['correct-date', meal.id, meal.version, day]),
                (key) => correctMealOccasion(meal, day || null, key),
              )
            }}
          >
            修正日期
          </Button>
          {!deleting ? (
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => setDeleting(true)}
            >
              删除这顿记录
            </Button>
          ) : (
            <>
              <span>删除后重新核算有效记录日。</span>
              <Button
                variant="destructive"
                disabled={busy}
                onClick={() => {
                  const meal = selection
                  void submit(
                    JSON.stringify(['delete', meal.id, meal.version]),
                    (key) => deleteMealOccasion(meal, key),
                  ).then((saved) => {
                    if (saved) {
                      setSelection(null)
                      setDeleting(false)
                      resetFeedback()
                    }
                  })
                }}
              >
                确认删除这顿
              </Button>
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => setDeleting(false)}
              >
                取消
              </Button>
            </>
          )}
        </div>
      )}
      {selection && !feedback && (
        <div>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => void record('prepared')}
          >
            已做
          </Button>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => void record('eaten')}
          >
            已吃
          </Button>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => setFeedback(true)}
          >
            补评这顿
          </Button>
        </div>
      )}
      {selection && feedback && (
        <fieldset disabled={busy}>
          <legend>给这顿补充反馈（可跳过）</legend>
          <label>
            <input
              type="checkbox"
              checked={tasted}
              onChange={(e) => setTasted(e.target.checked)}
            />
            实际尝过
          </label>
          <label>
            口味
            <select
              value={taste}
              disabled={!tasted}
              onChange={(e) => setTaste(e.target.value)}
            >
              <option value="">不评价</option>
              <option value="for">好吃</option>
              <option value="against">不合口味</option>
            </select>
          </label>
          <label>
            以后愿不愿做
            <select value={effort} onChange={(e) => setEffort(e.target.value)}>
              <option value="">不评价</option>
              <option value="for">愿意</option>
              <option value="against">不愿意</option>
            </select>
          </label>
          <label>
            原因（选填）
            <input value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <label>
            实际做法
            <select
              value={recipeVersion}
              onChange={(event) => {
                const value = event.target.value
                setRecipeVersion(
                  value === 'unchanged' || value === 'changed'
                    ? value
                    : 'unknown',
                )
              }}
            >
              <option value="unknown">未确认</option>
              <option value="unchanged">按原菜谱做</option>
              <option value="changed">改过做法</option>
            </select>
          </label>
          {recipeVersion === 'changed' && (
            <label>
              实际改法（选填）
              <input
                value={changed}
                onChange={(e) => setChanged(e.target.value)}
              />
            </label>
          )}
          <label>
            <input
              type="checkbox"
              checked={consensus}
              onChange={(e) => setConsensus(e.target.checked)}
            />
            这是已确认的家庭共识
          </label>
          <Button
            disabled={busy || !(reason.trim() || effort || (tasted && taste))}
            onClick={() => void record('evaluation')}
          >
            保存评价
          </Button>
          <Button variant="outline" onClick={resetFeedback}>
            跳过
          </Button>
        </fieldset>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  )
}
