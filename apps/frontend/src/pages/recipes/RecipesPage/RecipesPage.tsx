import RecipeManageDialog from '@/features/recipes/components/RecipeManageDialog/RecipeManageDialog'
import IntakeDeleteDialog from '@/features/recipes/components/IntakeDeleteDialog/IntakeDeleteDialog'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import type { Intake, RecipeFilters } from '@/features/recipes/types/recipes'
import { useMemo, useState } from 'react'
import { NavLink } from 'react-router'
import { ArrowUpRight, Plus, RefreshCw, Search, Utensils } from 'lucide-react'
import { useRecipes } from '@/features/recipes/hooks/useRecipes'
import { useDebouncedValue } from '@/shared/hooks/useDebouncedValue'
import {
  recipeStatusLabels,
  type Recipe,
} from '@/features/recipes/types/recipes'
import { intakeSummary } from '@/features/recipes/utils/intakeSummary'
import NutritionOverview from '@/features/recipes/components/NutritionOverview/NutritionOverview'
import RecipeCard from '@/features/recipes/components/RecipeCard/RecipeCard'
import RecipeDetailsDialog from '@/features/recipes/components/RecipeDetailsDialog/RecipeDetailsDialog'
import IntakeDialog from '@/features/recipes/components/IntakeDialog/IntakeDialog'
import PreferencesPanel from '@/features/recipes/components/PreferencesPanel/PreferencesPanel'
import ExperimentsPanel from '@/features/experiments/components/ExperimentsPanel/ExperimentsPanel'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { businessDate, dateRange } from '@/shared/utils/businessTime'
import { displayDecimal } from '@/shared/nutrition/nutrition'
import PageHeader from '@/shared/components/PageHeader/PageHeader'
import DataNotice from '@/shared/components/DataNotice/DataNotice'
import DataState from '@/shared/components/DataState/DataState'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import { cn } from '@/shared/utils/cn'
import styles from './RecipesPage.module.css'

export default function RecipesPage() {
  const [days, setDays] = useState<1 | 7 | 30 | 90>(1)
  const [status, setStatus] = useState<RecipeFilters['status']>('all')
  const [search, setSearch] = useState('')
  // 300ms debounce keeps one request per pause, not per keystroke.
  const debouncedSearch = useDebouncedValue(search, 300)
  const filters = useMemo<RecipeFilters>(
    () => ({ q: debouncedSearch.trim(), status }),
    [debouncedSearch, status],
  )
  const [details, setDetails] = useState<{
    recipe: Recipe
    trigger: HTMLElement
  } | null>(null)
  const [intake, setIntake] = useState<{
    recipe: Recipe | null
    trigger: HTMLElement
  } | null>(null)
  const [managingRecipe, setManagingRecipe] = useState<{
    recipe: Recipe
    deleting: boolean
    trigger: HTMLElement | null
  } | null>(null)
  const [editingIntake, setEditingIntake] = useState<{
    intake: Intake
    trigger: HTMLElement
  } | null>(null)
  const [deletingIntake, setDeletingIntake] = useState<{
    intake: Intake
    trigger: HTMLElement
  } | null>(null)
  const [notice, setNotice] = useState('')
  const range = dateRange(days)
  const {
    records,
    summary: summaryQuery,
    list,
    recordIntake,
    changeRecipe,
    changeIntake,
    exportRecords,
    refreshList,
    preview,
  } = useRecipes(range, filters)
  const resetDraft = useChatDraftStore((state) => state.reset)
  // Server totals cover the whole range; the loaded pages are only a fallback
  // while the summary request is pending or unavailable.
  const summary =
    summaryQuery.data ?? intakeSummary(records.data?.intakes ?? [], range)
  // q/status are applied by the server, so only the local business range remains.
  const recipes = (list.data ?? []).filter((recipe) => {
    const date = businessDate(recipe.createdAt)
    return date >= range.start && date <= range.end
  })
  const intakes = (records.data?.intakes ?? []).filter(
    (entry) => entry.date >= range.start && entry.date <= range.end,
  )
  return (
    <main className={styles.page}>
      <title>菜谱 · AgentFridge</title>
      <PageHeader
        eyebrow="MEALS & MEMORIES / 菜谱与饮食"
        title="每一餐，都值得记住。"
        description="回看做过的菜，核对实际摄入，让饮食偏好慢慢清晰。"
      >
        <Button
          variant="outline"
          size="sm"
          disabled={records.isFetching}
          onClick={() => {
            void records.refetch()
          }}
        >
          <RefreshCw size={14} />
          刷新
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={exportRecords.isPending}
          onClick={() => {
            void exportRecords
              .mutateAsync()
              .then((data) => {
                const output = {
                  range,
                  recipes: data.recipes.filter(
                    (item) =>
                      (filters.status === 'all' ||
                        item.status === filters.status) &&
                      item.name.includes(filters.q),
                  ),
                  intakes: data.intakes,
                }
                const url = URL.createObjectURL(
                  new Blob([JSON.stringify(output, null, 2)], {
                    type: 'application/json',
                  }),
                )
                const link = document.createElement('a')
                link.href = url
                link.download = `饮食记录_${range.start}_${range.end}.json`
                document.body.append(link)
                link.click()
                link.remove()
                setTimeout(() => URL.revokeObjectURL(url), 1000)
                setNotice('记录已导出')
              })
              .catch((cause: unknown) => setNotice(requestErrorMessage(cause)))
          }}
        >
          {exportRecords.isPending ? '导出中…' : '导出当前范围'}
        </Button>
        <Button asChild size="sm">
          <NavLink to="/chat" onClick={resetDraft}>
            和助手规划一餐
            <ArrowUpRight size={14} />
          </NavLink>
        </Button>
      </PageHeader>
      <DataNotice preview={preview}>
        {preview
          ? '菜谱、摄入和偏好均为示例；不会修改真实库存或健康资料。'
          : '摄入仅代表已记录部分；营养汇总只含已知份量，不代表完整饮食。'}
      </DataNotice>
      <div className={styles.period}>
        <div>
          <span>饮食概览</span>
          <small>
            {range.start} — {range.end} · 上海时间
          </small>
        </div>
        <div className={styles.segment} aria-label="日期范围">
          {([1, 7, 30, 90] as const).map((count) => (
            <button
              type="button"
              key={count}
              aria-pressed={days === count}
              className={cn(days === count && styles.selected)}
              onClick={() => setDays(count)}
            >
              {count === 1 ? '今日' : `近${count}天`}
            </button>
          ))}
        </div>
      </div>
      {records.isPending ? (
        <DataState kind="loading" title="正在整理饮食记录…" />
      ) : records.isError ? (
        <DataState
          kind="error"
          title="饮食记录暂不可用"
          error={records.error}
          onRetry={() => {
            void records.refetch()
          }}
        />
      ) : (
        <>
          <NutritionOverview summary={summary} preview={preview} />
          <div className={styles.columns}>
            <div className={styles.mainColumn}>
              <section>
                <div className={styles.sectionHeading}>
                  <div>
                    <h2>历史菜谱</h2>
                    <p>接受、制作与食用，分别记录。</p>
                  </div>
                  <span>{list.isPending ? '查询中…' : `${recipes.length} 条`}</span>
                </div>
                <div className={styles.filters}>
                  <div>
                    <label
                      className={styles.visuallyHidden}
                      htmlFor="recipe-status"
                    >
                      菜谱状态
                    </label>
                    <select
                      id="recipe-status"
                      value={status}
                      onChange={(event) => {
                        const next = event.target.value
                        setStatus(
                          next === 'accepted' ||
                            next === 'prepared' ||
                            next === 'eaten'
                            ? next
                            : 'all',
                        )
                      }}
                    >
                      <option value="all">全部状态</option>
                      {Object.entries(recipeStatusLabels).map(
                        ([key, label]) => (
                          <option key={key} value={key}>
                            {label}
                          </option>
                        ),
                      )}
                    </select>
                  </div>
                  <label className={styles.search}>
                    <Search size={13} />
                    <Input
                      aria-label="搜索菜谱名称"
                      placeholder="搜索菜谱"
                      value={search}
                      onChange={(event) => setSearch(event.target.value)}
                    />
                  </label>
                </div>
                {list.isPending ? (
                  <DataState kind="loading" title="正在搜索菜谱…" />
                ) : list.isError ? (
                  <DataState
                    kind="error"
                    title="菜谱列表暂不可用"
                    error={list.error}
                    onRetry={() => {
                      void list.refetch()
                    }}
                  />
                ) : recipes.length ? (
                  recipes.map((recipe) => (
                    <RecipeCard
                      recipe={recipe}
                      preview={preview}
                      key={recipe.id}
                      onOpen={(item, trigger) =>
                        setDetails({ recipe: item, trigger })
                      }
                    />
                  ))
                ) : (
                  <DataState
                    kind="empty"
                    title={
                      filters.q || filters.status !== 'all'
                        ? '没有匹配的菜谱'
                        : '所选范围内没有菜谱记录'
                    }
                  />
                )}
              </section>
              <ExperimentsPanel />
              <section className={styles.intakes}>
                <div className={styles.sectionHeading}>
                  <div>
                    <h2>实际食用记录</h2>
                    <p>份量明确后记录，营养未知也如实保留。</p>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={(event) => {
                      setIntake({ recipe: null, trigger: event.currentTarget })
                      setNotice('')
                    }}
                  >
                    <Plus size={13} />
                    补录饮食
                  </Button>
                </div>
                {notice && (
                  <p className={styles.notice} role="status">
                    {notice}
                  </p>
                )}
                {intakes.length ? (
                  <ul className={styles.intakeList}>
                    {intakes.map((entry) => (
                      <li key={entry.id}>
                        <span className={styles.intakeIcon}>
                          <Utensils size={15} />
                        </span>
                        <div>
                          <strong>{entry.name}</strong>
                          <span>
                            {entry.date} · {entry.portion} ·{' '}
                            {entry.origin === 'outside'
                              ? '手动补录'
                              : '菜谱食用'}
                          </span>
                        </div>
                        <span>
                          {displayDecimal(entry.nutrition.energy)}
                          <small>
                            {entry.nutrition.energy === null ? '' : ' kcal'}
                          </small>
                        </span>
                        <div className={styles.recordActions}>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={(event) =>
                              setEditingIntake({
                                intake: entry,
                                trigger: event.currentTarget,
                              })
                            }
                            aria-label={`修正摄入：${entry.name}`}
                          >
                            修正
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={(event) =>
                              setDeletingIntake({
                                intake: entry,
                                trigger: event.currentTarget,
                              })
                            }
                            aria-label={`删除摄入：${entry.name}`}
                          >
                            删除
                          </Button>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <DataState kind="empty" title="还没有确认食用的记录" />
                )}
              </section>
            </div>
            <PreferencesPanel />
          </div>
        </>
      )}
      <p className={styles.footnote}>
        当前资料按授权家庭读取。家庭汇总不能自动代表某一位成员的完整摄入。
      </p>
      {details && (
        <RecipeDetailsDialog
          recipe={details.recipe}
          preview={preview}
          returnFocus={details.trigger}
          onClose={() => setDetails(null)}
          onGone={() => {
            void refreshList()
            setNotice('该菜谱已删除，列表已刷新')
          }}
          onManage={(deleting, recipe) => {
            // The dialog passes its fetched detail so version-driven edits stay current.
            setManagingRecipe({
              recipe,
              deleting,
              trigger: details.trigger,
            })
            setDetails(null)
          }}
          onRecord={(recipe) => {
            setIntake({ recipe, trigger: details.trigger })
            setDetails(null)
            setNotice('')
          }}
        />
      )}
      {managingRecipe && (
        <RecipeManageDialog
          {...managingRecipe}
          onClose={() => setManagingRecipe(null)}
          onSave={async (input) => {
            await changeRecipe.mutateAsync(input)
            setManagingRecipe(null)
            setNotice(input.deleting ? '菜谱已删除' : '菜谱信息已更新')
          }}
        />
      )}
      {deletingIntake && (
        <IntakeDeleteDialog
          intake={deletingIntake.intake}
          trigger={deletingIntake.trigger}
          onClose={() => setDeletingIntake(null)}
          onSave={async (input) => {
            await changeIntake.mutateAsync(input)
            setDeletingIntake(null)
            setNotice('摄入记录已删除')
          }}
        />
      )}
      {editingIntake && (
        <IntakeDialog
          initial={editingIntake.intake}
          recipe={null}
          preview={preview}
          returnFocus={editingIntake.trigger}
          onClose={() => setEditingIntake(null)}
          onSave={async (input) => {
            await changeIntake.mutateAsync({
              intake: editingIntake.intake,
              input,
              reason: '用户修正实际摄入',
            })
            setEditingIntake(null)
            setNotice('摄入记录已更新')
          }}
        />
      )}
      {intake && (
        <IntakeDialog
          recipe={intake.recipe}
          preview={preview}
          returnFocus={intake.trigger}
          onClose={() => setIntake(null)}
          onSave={async (input) => {
            await recordIntake.mutateAsync(input)
            setIntake(null)
            setNotice(
              preview
                ? '演示摄入已记录；未写入真实饮食资料。'
                : '实际摄入已记录，可在本页核对。',
            )
          }}
        />
      )}
    </main>
  )
}
