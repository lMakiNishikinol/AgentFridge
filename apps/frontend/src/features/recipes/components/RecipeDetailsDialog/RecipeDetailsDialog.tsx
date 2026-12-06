import { recipeStatusLabels, type Recipe } from '@/features/recipes/types/recipes'
import { displayTime } from '@/shared/utils/businessTime'
import Modal from '@/shared/components/Modal/Modal'
import NutritionFacts from '@/shared/components/NutritionFacts/NutritionFacts'
import { Button } from '@/shared/components/ui/Button/Button'
import MealOccasionsPanel from './MealOccasionsPanel'
import styles from './RecipeDetailsDialog.module.css'

export default function RecipeDetailsDialog({
  recipe,
  preview,
  onClose,
  onRecord,
  returnFocus,
}: {
  recipe: Recipe
  preview: boolean
  onClose: () => void
  onRecord: (recipe: Recipe) => void
  returnFocus: HTMLElement | null
}) {
  return (
    <Modal
      title={recipe.name}
      description={`${recipeStatusLabels[recipe.status]} · ${displayTime(recipe.createdAt)}${preview ? ' · 开发演示' : ''}`}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className={styles.body}>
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
        <p className={styles.note}>
          接受、制作与食用是不同记录。这里只确认本次实际食用，不修改库存或将菜谱自动记为喜欢。
        </p>
        {!preview && <MealOccasionsPanel key={recipe.id} recipeId={recipe.id} />}
        <footer>
          <Button variant="outline" onClick={onClose}>
            关闭
          </Button>
          <Button onClick={() => onRecord(recipe)}>记录实际食用</Button>
        </footer>
      </div>
    </Modal>
  )
}
