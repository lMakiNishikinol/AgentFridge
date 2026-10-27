import { Refrigerator } from 'lucide-react'
import { cn } from '@/shared/utils/cn'
import styles from './BrandMark.module.css'

export default function BrandMark({
  compact = false,
  className,
}: {
  compact?: boolean
  className?: string
}) {
  return (
    <div className={cn(styles.brand, className)}>
      <span className={styles.symbol}>
        <Refrigerator size={23} strokeWidth={1.7} aria-hidden="true" />
      </span>
      {!compact && (
        <span className={styles.wordmark}>
          AgentFridge<span>家庭冰箱助手</span>
        </span>
      )}
    </div>
  )
}
