import { useState, type FormEvent } from 'react'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import Modal from '@/shared/components/Modal/Modal'
import FoodImage from '@/shared/components/FoodImage/FoodImage'
import DataState from '@/shared/components/DataState/DataState'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import { foodEventImageUrl } from '@/features/foodEvents/api/foodEventsApi'
import {
  foodListSelectionError,
  isFoodEventActionable,
  resolvableDirectionOf,
  resolveInputError,
} from '@/features/foodEvents/api/foodEventsProtocol'
import {
  foodEventDirectionLabels,
  foodEventStateLabels,
  resolvableDirectionLabels,
  resolvableDirections,
  type FoodEvent,
  type FoodEventIngredient,
  type ResolveInput,
} from '@/features/foodEvents/types/foodEvents'
import {
  useFoodEventActions,
  usePendingFoodList,
} from '@/features/foodEvents/hooks/useFoodEvents'
import styles from './FoodEventDrawer.module.css'

const emptyIngredient: FoodEventIngredient = {
  name: '',
  quantity: '',
  unit: '',
  lot_id: '',
}

/**
 * 事件详情抽屉：看裁图、提交食物名清单、标记解决。
 * 三个动作都只调用 openapi 里已存在的接口，不做客户端推导。
 */
export default function FoodEventDrawer({
  event,
  trigger,
  onClose,
}: {
  event: FoodEvent
  trigger: HTMLElement | null
  onClose: () => void
}) {
  const actionable = isFoodEventActionable(event)
  const [loadPending, setLoadPending] = useState(false)
  const [selected, setSelected] = useState<number[]>([])
  const [direction, setDirection] = useState(resolvableDirectionOf(event))
  const [item, setItem] = useState<FoodEventIngredient>(emptyIngredient)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const pending = usePendingFoodList(event.event_id, actionable && loadPending)
  const { confirmFoodList, resolve } = useFoodEventActions()

  function toggle(foodIndex: number) {
    setSelected((current) =>
      current.includes(foodIndex)
        ? current.filter((value) => value !== foodIndex)
        : [...current, foodIndex],
    )
  }

  async function submitFoodList(formEvent: FormEvent) {
    formEvent.preventDefault()
    if (!pending.data) return
    const problem = foodListSelectionError(pending.data, selected)
    if (problem) {
      setError(problem)
      return
    }
    setError('')
    setNotice('')
    try {
      const accepted = await confirmFoodList.mutateAsync({
        eventId: event.event_id,
        pending: pending.data,
        selected,
      })
      setNotice(`清单已提交，合并任务 ${accepted.task_id} 已排队。`)
    } catch (cause) {
      setError(requestErrorMessage(cause))
    }
  }

  async function submitResolve(formEvent: FormEvent) {
    formEvent.preventDefault()
    const input: ResolveInput = {
      // 版本守卫用当前拿到的 event_version，不由页面自己累加。
      expected_event_version: event.event_version,
      direction,
      items: [item],
    }
    const problem = resolveInputError(input)
    if (problem) {
      setError(problem)
      return
    }
    setError('')
    setNotice('')
    try {
      await resolve.mutateAsync({ eventId: event.event_id, input })
      setNotice('事件已标记为解决，库存与任务会按后端结果刷新。')
    } catch (cause) {
      setError(requestErrorMessage(cause))
    }
  }

  return (
    <Modal
      title={`食材事件 ${event.event_id}`}
      description={`版本 v${event.event_version} · 状态 ${foodEventStateLabels[event.state]} · 方向 ${foodEventDirectionLabels[event.direction]}`}
      returnFocus={trigger}
      onClose={onClose}
    >
      <div className={styles.body}>
        <section className={styles.block}>
          <h3>裁图</h3>
          {event.images.length ? (
            <div className={styles.images}>
              {event.images.map((image) => (
                <FoodImage
                  key={image.frame_id}
                  src={foodEventImageUrl(image.media_ref)}
                  name={`事件 ${event.event_id} 裁图`}
                />
              ))}
            </div>
          ) : (
            <p className={styles.muted}>这次事件没有留下裁图。</p>
          )}
          <p className={styles.muted}>
            识别来源：
            {event.resolution_source === 'vision'
              ? '视觉识别'
              : event.resolution_source === 'manual'
                ? '人工确认'
                : '未确认'}
            {event.inference_run_id ? ` · 识别 ${event.inference_run_id}` : ''}
          </p>
        </section>

        {event.questions.length > 0 && (
          <section className={styles.block}>
            <h3>待回答问题</h3>
            <ul className={styles.list}>
              {event.questions.map((question) => (
                <li key={question.field}>
                  <strong>{question.question}</strong>
                  {question.choices.length > 0 && (
                    <span>可选：{question.choices.join(' / ')}</span>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}

        {event.items.length > 0 && (
          <section className={styles.block}>
            <h3>识别到的食品</h3>
            <ul className={styles.list}>
              {event.items.map((entry) => (
                <li key={`${entry.name}-${entry.quantity ?? ''}`}>
                  <strong>{entry.name}</strong>
                  <span>
                    {entry.quantity ?? '数量未知'}
                    {entry.unit ? ` ${entry.unit}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {!actionable ? (
          <p className={styles.muted}>
            这个事件已经{foodEventStateLabels[event.state]}，不再接受新的动作。
          </p>
        ) : (
          <>
            <section className={styles.block}>
              <h3>食物名清单确认</h3>
              <p className={styles.muted}>
                把这次识别到的多个候选合并成一份清单，至少选择两项。
              </p>
              {!loadPending ? (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setLoadPending(true)}
                >
                  载入待确认清单
                </Button>
              ) : pending.isPending ? (
                <DataState kind="loading" title="正在读取待确认清单…" />
              ) : pending.isError ? (
                <DataState
                  kind="error"
                  title="没有待确认的食物名清单"
                  error={pending.error}
                  onRetry={() => {
                    void pending.refetch()
                  }}
                />
              ) : pending.data ? (
                <form onSubmit={submitFoodList}>
                  <ul className={styles.choices}>
                    {pending.data.items.map((candidate) => (
                      <li key={candidate.food_index}>
                        <label>
                          <input
                            type="checkbox"
                            checked={selected.includes(candidate.food_index)}
                            onChange={() => toggle(candidate.food_index)}
                          />
                          <span>
                            #{candidate.food_index}{' '}
                            {candidate.name ?? '未识别名称'}
                          </span>
                        </label>
                        {candidate.alternatives.length > 0 && (
                          <span className={styles.muted}>
                            备选：{candidate.alternatives.join(' / ')}
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                  <Button
                    type="submit"
                    size="sm"
                    disabled={confirmFoodList.isPending}
                  >
                    {confirmFoodList.isPending ? '提交中…' : '提交食物名清单'}
                  </Button>
                </form>
              ) : null}
            </section>

            <section className={styles.block}>
              <h3>标记解决</h3>
              <form className={styles.form} onSubmit={submitResolve}>
                <label>
                  方向
                  <select
                    value={direction}
                    onChange={(selectEvent) =>
                      setDirection(
                        selectEvent.target.value === 'out' ? 'out' : 'in',
                      )
                    }
                  >
                    {resolvableDirections.map((value) => (
                      <option key={value} value={value}>
                        {resolvableDirectionLabels[value]}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  食品名称
                  <Input
                    aria-label="食品名称"
                    maxLength={255}
                    value={item.name}
                    onChange={(inputEvent) =>
                      setItem((current) => ({
                        ...current,
                        name: inputEvent.target.value,
                      }))
                    }
                  />
                </label>
                <label>
                  数量
                  <Input
                    aria-label="数量"
                    inputMode="decimal"
                    placeholder="例如 500 或 0.5"
                    value={item.quantity ?? ''}
                    onChange={(inputEvent) =>
                      setItem((current) => ({
                        ...current,
                        quantity: inputEvent.target.value,
                      }))
                    }
                  />
                </label>
                <label>
                  单位
                  <Input
                    aria-label="单位"
                    maxLength={32}
                    placeholder="g / 个 / 盒"
                    value={item.unit ?? ''}
                    onChange={(inputEvent) =>
                      setItem((current) => ({
                        ...current,
                        unit: inputEvent.target.value,
                      }))
                    }
                  />
                </label>
                <label>
                  原库存批次（取出时必填）
                  <Input
                    aria-label="原库存批次编号"
                    maxLength={64}
                    value={item.lot_id ?? ''}
                    onChange={(inputEvent) =>
                      setItem((current) => ({
                        ...current,
                        lot_id: inputEvent.target.value,
                      }))
                    }
                  />
                </label>
                <p className={styles.muted}>
                  提交时按当前版本 v{event.event_version} 做版本校验。
                </p>
                <Button type="submit" size="sm" disabled={resolve.isPending}>
                  {resolve.isPending ? '提交中…' : '标记解决'}
                </Button>
              </form>
            </section>
          </>
        )}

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
      </div>
    </Modal>
  )
}
