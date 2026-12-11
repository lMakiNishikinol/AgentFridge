import { useEffect, useMemo, useState } from 'react'
import { RefreshCw, Search, ArrowUpRight, CircleAlert } from 'lucide-react'
import { NavLink } from 'react-router'
import { useFridge } from '@/features/fridge/hooks/useFridge'
import {
  categoryLabels,
  foodCategories,
  type Food,
  type InventoryFilters,
} from '@/features/fridge/types/fridge'
import {
  foodStatus,
  mergeInventoryPages,
} from '@/features/fridge/utils/foodStatus'
import FoodCard from '@/features/fridge/components/FoodCard/FoodCard'
import FoodRemoveDialog from '@/features/fridge/components/FoodRemoveDialog/FoodRemoveDialog'
import FoodEditDialog from '@/features/fridge/components/FoodEditDialog/FoodEditDialog'
import PageHeader from '@/shared/components/PageHeader/PageHeader'
import DataNotice from '@/shared/components/DataNotice/DataNotice'
import DataState from '@/shared/components/DataState/DataState'
import { Input } from '@/shared/components/ui/Input/Input'
import { Button } from '@/shared/components/ui/Button/Button'
import { useDebouncedValue } from '@/shared/hooks/useDebouncedValue'
import { cn } from '@/shared/utils/cn'
import styles from './FridgePage.module.css'

export default function FridgePage() {
  const [category, setCategory] = useState('all')
  const [search, setSearch] = useState('')
  // The server filters the whole inventory; typing is debounced so one query
  // runs per pause instead of per keystroke.
  const debouncedSearch = useDebouncedValue(search, 300)
  const filters = useMemo<InventoryFilters | undefined>(() => {
    const q = debouncedSearch.trim()
    if (!q && category === 'all') return undefined
    return {
      category: category === 'all' ? undefined : (category as Food['category']),
      q: q || undefined,
    }
  }, [category, debouncedSearch])
  const { inventory, update, remove, preview } = useFridge(filters)
  const [selected, setSelected] = useState<{
    food: Food
    trigger: HTMLElement
  } | null>(null)
  const [removing, setRemoving] = useState<{
    food: Food
    trigger: HTMLElement
  } | null>(null)
  const [notice, setNotice] = useState('')
  const [tick, setTick] = useState(0)
  useEffect(() => {
    const timer = setInterval(() => setTick((value) => value + 1), 60_000)
    return () => clearInterval(timer)
  }, [])
  const merged = mergeInventoryPages(inventory.data?.pages ?? [])
  const visible = merged.items
  const risks = merged.items.filter((food) => foodStatus(food).danger).length
  return (
    <main className={styles.page} data-time-tick={tick}>
      <title>冰箱 · AgentFridge</title>
      <PageHeader
        eyebrow="YOUR FRIDGE / 食物与时间"
        title="把新鲜，留在眼前。"
        description="查看每一份食物的保存记录，及时补充那些还不确定的信息。"
      >
        <Button
          variant="outline"
          size="sm"
          disabled={inventory.isFetching}
          onClick={() => {
            void inventory.refetch()
          }}
        >
          <RefreshCw size={14} />
          刷新
        </Button>
        <Button asChild size="sm">
          <NavLink to="/recipes">
            看看今天吃什么
            <ArrowUpRight size={14} />
          </NavLink>
        </Button>
      </PageHeader>
      <DataNotice preview={preview}>
        {preview
          ? '食物、营养和保存时间均为虚构示例；修改只在本标签页有效，退出后清除。'
          : '按批次读取库存。缺少的图片、预计过期和营养资料显示待补充。'}
      </DataNotice>
      <div className={styles.overview}>
        <div>
          <span className={styles.large}>
            {merged.items.length.toString().padStart(2, '0')}
          </span>
          <span>{preview ? '份演示库存批次' : '个已加载批次'}</span>
        </div>
        <p>
          <CircleAlert size={15} />
          <strong>{risks}</strong> 个已加载批次需要关注
          <span>剩菜与长期存放单独标记 · 红色提示临期和过期</span>
        </p>
      </div>
      <div className={styles.toolbar}>
        <div className={styles.filters} aria-label="筛选食物类别">
          {(['all', ...foodCategories] as const).map((entry) => (
            <button
              type="button"
              key={entry}
              aria-pressed={category === entry}
              className={cn(styles.filter, category === entry && styles.active)}
              onClick={() => setCategory(entry)}
            >
              {entry === 'all' ? '全部' : categoryLabels[entry]}
            </button>
          ))}
        </div>
        <label className={styles.search}>
          <Search size={14} />
          <Input
            placeholder="搜索食物名称"
            aria-label="搜索食物名称"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
      </div>
      <p className={styles.scope}>
        {preview
          ? '演示数据 · 在当前标签页内筛选'
          : '筛选作用于整个授权库存；列表按批次加载，未加载批次不计入上方数量。'}
      </p>
      {notice && (
        <p className={styles.success} role="status">
          {notice}
        </p>
      )}
      {inventory.isPending ? (
        <DataState kind="loading" title="正在读取冰箱…" />
      ) : inventory.isError ? (
        <DataState
          kind="error"
          error={inventory.error}
          onRetry={() => {
            void inventory.refetch()
          }}
        />
      ) : !merged.consistent ? (
        <DataState
          kind="error"
          title="库存版本发生变化，请刷新后查看"
          onRetry={() => {
            void inventory.refetch()
          }}
        />
      ) : visible.length === 0 ? (
        <DataState
          kind="empty"
          title={
            search || category !== 'all' ? '没有匹配的食物' : '冰箱里还没有记录'
          }
        />
      ) : (
        <div className={styles.grid}>
          {visible.map((food) => (
            <FoodCard
              food={food}
              key={food.id}
              onRemove={(food, trigger) => setRemoving({ food, trigger })}
              onEdit={(item, trigger) => {
                setSelected({ food: item, trigger })
                setNotice('')
              }}
            />
          ))}
        </div>
      )}
      {inventory.hasNextPage && (
        <div className={styles.more}>
          <Button
            variant="outline"
            disabled={inventory.isFetching}
            onClick={() => {
              void inventory.fetchNextPage()
            }}
          >
            {inventory.isFetchingNextPage ? '正在读取…' : '加载更多批次'}
          </Button>
        </div>
      )}
      <p className={styles.footnote}>
        预计保存时间不等于食品安全保证。信息不足时，请先核实制作、开封和保存情况。
      </p>
      {removing && (
        <FoodRemoveDialog
          food={removing.food}
          trigger={removing.trigger}
          onClose={() => setRemoving(null)}
          onRemove={async (input) => {
            await remove.mutateAsync(input)
            setRemoving(null)
            setNotice('已移出库存')
          }}
        />
      )}
      {selected && (
        <FoodEditDialog
          key={selected.food.id}
          food={selected.food}
          preview={preview}
          returnFocus={selected.trigger}
          onClose={() => setSelected(null)}
          onSave={async (input) => {
            await update.mutateAsync(input)
            setSelected(null)
            setNotice('资料已更新')
          }}
        />
      )}
    </main>
  )
}
