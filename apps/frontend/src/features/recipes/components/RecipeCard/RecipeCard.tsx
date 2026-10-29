import { ArrowUpRight, Clock3 } from 'lucide-react'
import { recipeStatusLabels, type Recipe } from '@/features/recipes/types/recipes'
import { displayTime } from '@/shared/utils/businessTime'
import FoodImage from '@/shared/components/FoodImage/FoodImage'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './RecipeCard.module.css'

export default function RecipeCard({
  recipe,
  preview,
  onOpen,
}: {
  recipe: Recipe
  preview: boolean
  onOpen: (recipe: Recipe, trigger: HTMLElement) => void
}) {
  return (
    <article className={styles.card}>
      <div className={styles.image}>
        <FoodImage src={recipe.photo} name={recipe.name} illustration={preview} />
      </div>
      <div className={styles.content}>
        <div className={styles.meta}>
          <span>{recipe.mode}</span>
          <span className={styles.status}>{recipeStatusLabels[recipe.status]}</span>
        </div>
        <h3>{recipe.name}</h3>
        <p>{recipe.description}</p>
        <div className={styles.time}>
          <Clock3 size={12} />
          {recipe.duration}
          <span>{displayTime(recipe.createdAt)}</span>
        </div>
      </div>
      <Button
        className={styles.open}
        variant="ghost"
        size="icon"
        aria-label={`查看${recipe.name}菜谱详情`}
        onClick={(event) => onOpen(recipe, event.currentTarget)}
      >
        <ArrowUpRight size={18} />
      </Button>
    </article>
  )
}
