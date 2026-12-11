import { useEffect, useRef } from 'react'
import { LoaderCircle } from 'lucide-react'
import {
  recipeStatusLabels,
  type Recipe,
} from '@/features/recipes/types/recipes'
import { useRecipeDetail } from '@/features/recipes/hooks/useRecipes'
import { displayTime } from '@/shared/utils/businessTime'
import Modal from '@/shared/components/Modal/Modal'
import NutritionFacts from '@/shared/components/NutritionFacts/NutritionFacts'
import { Button } from '@/shared/components/ui/Button/Button'
import MealOccasionsPanel from '@/features/recipes/components/MealOccasionsPanel/MealOccasionsPanel'
import styles from './RecipeDetailsDialog.module.css'

export default function RecipeDetailsDialog({
  recipe: listRecipe,
  preview,
  onClose,
  onRecord,
  onManage,
  onGone,
  returnFocus,
}: {
  /** The list row is only the first paint; the fetched detail wins. */
  recipe: Recipe
  preview: boolean
  onClose: () => void
  onRecord: (recipe: Recipe) => void
  onManage: (deleting: boolean, recipe: Recipe) => void
  /** Called once when the detail request proves the recipe was deleted. */
  onGone: () => void
  returnFocus: HTMLElement | null
}) {
  const detail = useRecipeDetail(listRecipe)
  const goneReported = useRef(false)
  useEffect(() => {
    if (!detail.notFound || goneReported.current) return
    goneReported.current = true
    onGone()
  }, [detail.notFound, onGone])

  if (detail.notFound)
    return (
      <Modal
        title="该菜谱已删除"
        description="GET /api/v1/recipes/{recipe_id} 返回 404"
        onClose={onClose}
        returnFocus={returnFocus}
      >
        <div className={styles.body}>
          <p className={styles.deleted} role="status">
            该菜谱已删除，列表已刷新。
          </p>
          <footer>
            <Button onClick={onClose}>关闭</Button>
          </footer>
        </div>
      </Modal>
    )

  const recipe = detail.recipe
  const pending = detail.pending
  return (
    <Modal
      title={recipe.name}
      description={`${recipeStatusLabels[recipe.status]} · ${displayTime(recipe.createdAt)}${preview ? ' · 开发演示' : ''}`}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className={styles.body} aria-busy={pending || undefined}>
        {pending && (
          <p className={styles.loading} role="status">
            <LoaderCircle className={styles.spin} size={13} />
            正在读取菜谱最新详情…
          </p>
        )}
        {!pending && detail.error && (
          <p className={styles.loadFailed} role="alert">
            暂时无法读取最新详情，当前显示列表中的信息。
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                void detail.refetch()
              }}
            >
              重试
            </Button>
          </p>
        )}
        <div className={pending ? styles.placeholder : styles.content}>
          <p className={styles.description}>{recipe.description}</p>
          <section>
            <h3>食材与份量</h3>
            <ul>
              {recipe.ingredients.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </section>
          <section>
            <h3>制作步骤</h3>
            <ol>
              {recipe.steps.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ol>
          </section>
          <section>
            <h3>营养资料</h3>
            <NutritionFacts nutrition={recipe.nutrition} />
          </section>
          <section>
            <h3>来源与说明</h3>
            {recipe.sources.map((source) => (
              <p key={source}>{source}</p>
            ))}
          </section>
        </div>
        <p className={styles.note}>
          在实际用餐里可补记制作、食用和评价。摄入份量由实际吃下的食物计算。
        </p>
        {!preview && (
          <MealOccasionsPanel key={recipe.id} recipeId={recipe.id} />
        )}
        <footer>
          <Button
            variant="outline"
            disabled={pending}
            onClick={() => onManage(false, recipe)}
          >
            修正信息
          </Button>
          <Button
            variant="ghost"
            disabled={pending}
            onClick={() => onManage(true, recipe)}
          >
            删除菜谱
          </Button>
          <Button variant="outline" onClick={onClose}>
            关闭
          </Button>
          <Button disabled={pending} onClick={() => onRecord(recipe)}>
            记录摄入份量
          </Button>
        </footer>
      </div>
    </Modal>
  )
}
