import { ArrowUpRight } from 'lucide-react'
import { NavLink } from 'react-router'
import type { intakeSummary } from '@/features/recipes/utils/intakeSummary'
import { displayDecimal } from '@/shared/nutrition/nutrition'
import styles from './NutritionOverview.module.css'

export default function NutritionOverview({
  summary,
  preview,
}: {
  summary: ReturnType<typeof intakeSummary>
  preview: boolean
}) {
  return (
    <section className={styles.overview} aria-label="确认摄入概览">
      <div className={styles.energy}>
        <p>{preview ? '演示记录中的摄入能量' : '已记录的确认摄入'}</p>
        <div>
          {displayDecimal(summary.energy)}
          <span>{summary.energy === null ? '' : 'kcal'}</span>
        </div>
        <small>
          {summary.count} 条食用记录 ·{' '}
          {summary.missingEnergy ? `${summary.missingEnergy} 条热量资料不完整` : '仅代表已记录部分'}
        </small>
      </div>
      <div className={styles.macros}>
        {(['protein', 'carbs', 'fat'] as const).map((key) => (
          <div key={key}>
            <span>{key === 'protein' ? '蛋白质' : key === 'carbs' ? '碳水化合物' : '脂肪'}</span>
            <strong>
              {displayDecimal(summary[key])}
              <small>{summary[key] === null ? '' : 'g'}</small>
            </strong>
            <span>有记录的部分总量</span>
          </div>
        ))}
      </div>
      <footer>
        <span>不含未确认份量与未记录饮食；接受菜谱不会自动计入。</span>
        <NavLink to="/profile">
          查看健康需求
          <ArrowUpRight size={12} />
        </NavLink>
      </footer>
    </section>
  )
}
