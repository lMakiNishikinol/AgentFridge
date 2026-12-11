import { useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'
import { Camera, RefreshCw } from 'lucide-react'
import PageHeader from '@/shared/components/PageHeader/PageHeader'
import DataNotice from '@/shared/components/DataNotice/DataNotice'
import DataState from '@/shared/components/DataState/DataState'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import { useSession } from '@/features/session/hooks/useSession'
import {
  foodEventIdError,
  mergeFoodEventPages,
} from '@/features/foodEvents/api/foodEventsProtocol'
import {
  foodEventDirectionLabels,
  foodEventStateLabels,
  type FoodEventState,
} from '@/features/foodEvents/types/foodEvents'
import { useFoodEvent, useFoodEvents } from '@/features/foodEvents/hooks/useFoodEvents'
import FoodEventDrawer from '@/features/foodEvents/components/FoodEventDrawer/FoodEventDrawer'
import { displayTime } from '@/shared/utils/businessTime'
import styles from './FoodEventsPage.module.css'

/**
 * 食材事件页：服务端分页列表 + 按 event_id 打开的详情抽屉。
 * 列表走 GET /food-events（limit/offset/state 都由服务端处理），
 * 详情、食物名清单确认与解决仍用各自的 {event_id} 接口。
 */
export default function FoodEventsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { session } = useSession()
  const preview = session.mode === 'preview'
  const fromUrl = (searchParams.get('event') ?? '').trim()
  const [input, setInput] = useState(fromUrl)
  const [activeEventId, setActiveEventId] = useState<string | null>(
    fromUrl && !foodEventIdError(fromUrl) ? fromUrl : null,
  )
  const [trigger, setTrigger] = useState<HTMLElement | null>(null)
  const [stateFilter, setStateFilter] = useState<FoodEventState | 'all'>('all')
  const [error, setError] = useState('')
  const { query, available } = useFoodEvents(stateFilter)
  const detail = useFoodEvent(activeEventId)
  const { items, total } = mergeFoodEventPages(query.data?.pages ?? [])

  function open(eventId: string, nextTrigger: HTMLElement | null) {
    const problem = foodEventIdError(eventId)
    if (problem) {
      setError(problem)
      return
    }
    setError('')
    setTrigger(nextTrigger)
    setActiveEventId(eventId.trim())
    // 写回地址栏，刷新或分享后仍停在同一个事件上。
    setSearchParams({ event: eventId.trim() }, { replace: true })
  }

  function submitLookup(formEvent: FormEvent) {
    formEvent.preventDefault()
    open(input, null)
  }

  return (
    <main className={styles.page}>
      <title>食材事件 · AgentFridge</title>
      <PageHeader
        eyebrow="FRIDGE EVENTS / 食材事件"
        title="每一次放入与取出。"
        description="设备自动上报食材事件；识别不确定时在这里补充名称并确认。"
      >
        <Button
          variant="outline"
          size="sm"
          disabled={!available || query.isFetching}
          onClick={() => {
            void query.refetch()
          }}
        >
          <RefreshCw size={14} />
          刷新列表
        </Button>
      </PageHeader>
      <DataNotice preview={preview}>
        {preview
          ? '预览模式不读写真实设备事件，也不会改动库存。'
          : '状态由任务与确认结果派生；列表只显示当前家庭的事件。'}
      </DataNotice>
      <section className={styles.lookup} aria-label="打开食材事件">
        <form onSubmit={submitLookup}>
          <label className={styles.visuallyHidden} htmlFor="food-event-id">
            事件编号
          </label>
          <Input
            id="food-event-id"
            aria-label="事件编号"
            placeholder="设备事件编号（event_id）"
            maxLength={64}
            value={input}
            onChange={(inputEvent) => setInput(inputEvent.target.value)}
          />
          <Button type="submit" size="sm" disabled={!available}>
            <Camera size={14} />
            打开事件
          </Button>
        </form>
        <div className={styles.filters}>
          <label className={styles.visuallyHidden} htmlFor="food-event-state">
            事件状态
          </label>
          <select
            id="food-event-state"
            value={stateFilter}
            onChange={(selectEvent) => {
              // state 进 queryKey：换筛选就是新查询，offset 自然回到 0。
              setStateFilter(selectEvent.target.value as FoodEventState | 'all')
            }}
          >
            <option value="all">全部状态</option>
            {Object.entries(foodEventStateLabels).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
          <span>{query.data ? `${items.length} / ${total} 条` : ''}</span>
        </div>
      </section>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {!available ? (
        <DataState kind="empty" title="预览或未登录时不读取食材事件" />
      ) : query.isPending ? (
        <DataState kind="loading" title="正在读取食材事件…" />
      ) : query.isError ? (
        <DataState
          kind="error"
          title="食材事件暂不可用"
          error={query.error}
          onRetry={() => {
            void query.refetch()
          }}
        />
      ) : (
        <section className={styles.list} aria-label="食材事件列表">
          <div className={styles.listHeading}>
            <div>
              <h2>事件列表</h2>
              <p>按接收时间倒序；识别不确定的事件需要人工确认。</p>
            </div>
            <span>
              {items.length} / {total} 条
            </span>
          </div>
          {items.length ? (
            <>
              <ul>
                {items.map((event) => (
                  <li key={event.event_id}>
                    <button
                      type="button"
                      onClick={(clickEvent) =>
                        open(event.event_id, clickEvent.currentTarget)
                      }
                    >
                      <strong>{event.event_id}</strong>
                      <span>
                        {foodEventStateLabels[event.state]} ·{' '}
                        {foodEventDirectionLabels[event.direction]} ·{' '}
                        {event.item_count} 项 · v{event.event_version} ·{' '}
                        {displayTime(event.received_at)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {query.hasNextPage && (
                <div className={styles.more}>
                  <Button
                    variant="outline"
                    size="sm"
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
            <DataState
              kind="empty"
              title={
                stateFilter === 'all'
                  ? '还没有食材事件'
                  : `没有状态为“${foodEventStateLabels[stateFilter]}”的事件`
              }
            />
          )}
        </section>
      )}
      {activeEventId && detail.isError && (
        <DataState
          kind="error"
          title="这个事件暂时读不到"
          error={detail.error}
          onRetry={() => {
            void detail.refetch()
          }}
        />
      )}
      {activeEventId && !detail.isError && detail.isPending && (
        <DataState kind="loading" title="正在读取事件详情…" />
      )}
      {activeEventId && detail.data && (
        <FoodEventDrawer
          event={detail.data}
          trigger={trigger}
          onClose={() => {
            setActiveEventId(null)
            // 关闭抽屉同时清掉地址栏参数，刷新后不会又弹回同一事件。
            if (searchParams.has('event')) setSearchParams({}, { replace: true })
          }}
        />
      )}
      <p className={styles.footnote}>
        事件编号、版本与条数原样来自后端；错误码按中文提示展示。
      </p>
    </main>
  )
}
