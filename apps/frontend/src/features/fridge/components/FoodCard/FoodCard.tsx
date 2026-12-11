import { CircleAlert, Clock3, PencilLine } from 'lucide-react'
import { categoryLabels, type Food } from '@/features/fridge/types/fridge'
import { foodStatus } from '@/features/fridge/utils/foodStatus'
import { displayTime } from '@/shared/utils/businessTime'
import { displayDecimal } from '@/shared/nutrition/nutrition'
import FoodImage from '@/shared/components/FoodImage/FoodImage'
import NutritionFacts from '@/shared/components/NutritionFacts/NutritionFacts'
import { Button } from '@/shared/components/ui/Button/Button'
import { cn } from '@/shared/utils/cn'
import styles from './FoodCard.module.css'

export default function FoodCard({
  food,
  onEdit,
  onRemove,
}: {
  food: Food
  onEdit: (food: Food, trigger: HTMLElement) => void
  onRemove: (food: Food, trigger: HTMLElement) => void
}) {
  const status = foodStatus(food)
  return (
    <article className={cn(styles.card, status.danger && styles.danger)}>
      <div className={styles.image}>
        <FoodImage
          src={food.photo}
          name={food.name}
          illustration={food.illustration}
        />
        <span className={styles.category}>{categoryLabels[food.category]}</span>
      </div>
      <div className={styles.body}>
        <div className={styles.title}>
          <h2>{food.name}</h2>
          <span>
            {displayDecimal(food.quantity)} {food.unit}
          </span>
        </div>
        <div className={cn(styles.status, status.danger && styles.dangerText)}>
          {status.danger ? <CircleAlert size={13} /> : <Clock3 size={13} />}
          {food.category === 'snack' && !status.danger
            ? '营养标签与份量待核对'
            : status.label}
        </div>
        {food.category !== 'snack' && (
          <dl className={styles.dates}>
            <div>
              <dt>进入时间</dt>
              <dd>{displayTime(food.storedAt)}</dd>
            </div>
            <div>
              <dt>预计过期</dt>
              <dd className={status.danger ? styles.dangerText : undefined}>
                {displayTime(food.expiresAt)}
              </dd>
            </div>
          </dl>
        )}
        {food.category === 'snack' && (
          <p className={styles.snackNote}>以包装标签和实际食用份量核对营养。</p>
        )}
        <div className={styles.nutrition}>
          <NutritionFacts nutrition={food.nutrition} compact />
        </div>
        <details className={styles.details}>
          <summary>展开营养与保存资料</summary>
          <NutritionFacts nutrition={food.nutrition} />
          {food.category !== 'snack' && (
            <p>
              制作：{displayTime(food.cookedAt)}
              <br />
              开封：{displayTime(food.openedAt)}
            </p>
          )}
          {food.note && <p>补充说明：{food.note}</p>}
        </details>
        {food.gaps.length > 0 && (
          <p className={styles.gaps}>待补充：{food.gaps.join('、')}</p>
        )}
      </div>
      <div className={styles.footer}>
        <Button
          variant="outline"
          size="sm"
          onClick={(event) => onEdit(food, event.currentTarget)}
          aria-label={`补充或修改${food.name}的信息`}
        >
          <PencilLine size={13} />
          补充 / 修改信息
        </Button>
        <Button
          variant="ghost"
          size="sm"
          onClick={(event) => onRemove(food, event.currentTarget)}
          aria-label={`删除${food.name}`}
        >
          删除
        </Button>
      </div>
    </article>
  )
}
