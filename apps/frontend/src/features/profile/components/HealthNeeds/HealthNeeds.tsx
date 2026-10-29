import { ArrowUpRight, CircleDot, ShieldCheck } from 'lucide-react'
import { NavLink } from 'react-router'
import type { HealthView } from '@/features/profile/types/health'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { displayDecimal } from '@/shared/nutrition/nutrition'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './HealthNeeds.module.css'

export default function HealthNeeds({ view }: { view: HealthView }) {
  const reset = useChatDraftStore((state) => state.reset)
  return (
    <div className={styles.needs}>
      <div className={styles.heading}>
        <span>YOUR NUTRITION NEEDS</span>
        <h2>
          {view.mode === 'default'
            ? '从默认参考开始。'
            : view.mode === 'personalized'
              ? '了解需求，也保留依据。'
              : '根据已记录资料查看。'}
        </h2>
        <p>
          {view.mode === 'default'
            ? '默认，未个性化 · 参考目标与实际摄入分开展示。'
            : '对话中的推测独立保留，明确目标与限制需要你的确认。'}
        </p>
      </div>
      <div className={styles.targets}>
        {view.targets.map((target) => (
          <section key={target.label}>
            <h3>{target.label}</h3>
            <div>
              {target.value === null ? (
                <span className={styles.pending}>尚未设定</span>
              ) : (
                <>
                  {displayDecimal(target.value)}
                  <small>{target.unit}</small>
                </>
              )}
            </div>
            <p>{target.note}</p>
          </section>
        ))}
      </div>
      <div className={styles.list}>
        {view.needs.map((need, index) => (
          <section key={index}>
            <span className={styles.icon}>
              {need.state === 'confirmed' ? <ShieldCheck size={16} /> : <CircleDot size={16} />}
            </span>
            <div>
              <h3>
                {need.title}
                <small>
                  {need.state === 'pending'
                    ? '推测 · 待确认'
                    : need.state === 'reference'
                      ? '参考 / 资料说明'
                      : '已记录'}
                </small>
              </h3>
              <p>{need.description}</p>
              <span>依据：{need.source}</span>
            </div>
          </section>
        ))}
      </div>
      <Button asChild className={styles.chat}>
        <NavLink to="/chat" onClick={() => reset('health')}>
          与健康助手聊聊
          <ArrowUpRight size={15} />
        </NavLink>
      </Button>
      <p className={styles.note}>新的目标先讨论、再审阅确认。推测不会自动覆盖明确的饮食限制。</p>
    </div>
  )
}
