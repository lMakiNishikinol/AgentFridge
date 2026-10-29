import { displayDecimal, nutrientLabels, type Nutrition } from '@/shared/nutrition/nutrition'
import styles from './NutritionFacts.module.css'

export default function NutritionFacts({
  nutrition,
  compact = false,
}: {
  nutrition: Nutrition | null
  compact?: boolean
}) {
  const keys = compact
    ? (['energy', 'protein'] as const)
    : (['energy', 'protein', 'fat', 'carbs', 'sodium'] as const)
  return (
    <div className={styles.facts}>
      <dl className={compact ? styles.compact : styles.grid}>
        {keys.map((key) => (
          <div key={key}>
            <dt>{nutrientLabels[key].label}</dt>
            <dd>
              {displayDecimal(nutrition?.[key])}
              <small>{nutrition?.[key] != null ? nutrientLabels[key].unit : ''}</small>
            </dd>
          </div>
        ))}
      </dl>
      <p>
        {nutrition?.basis ?? '营养信息待补充'}
        {nutrition && <span> · {nutrition.source}</span>}
      </p>
    </div>
  )
}
