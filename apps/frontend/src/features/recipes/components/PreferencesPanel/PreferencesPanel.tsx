import { NavLink } from 'react-router'
import { ArrowUpRight, Sparkles } from 'lucide-react'
import { useHealthProfile } from '@/features/profile/hooks/useHealthProfile'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import DataState from '@/shared/components/DataState/DataState'
import styles from './PreferencesPanel.module.css'

export default function PreferencesPanel() {
  const { profile, preview } = useHealthProfile()
  const reset = useChatDraftStore((state) => state.reset)
  return (
    <aside className={styles.panel}>
      <header>
        <Sparkles size={15} />
        <h2>逐渐了解你的口味</h2>
      </header>
      <p className={styles.description}>明确设置与推测分别保留，每一条推测都可以重新核对。</p>
      {profile.isPending ? (
        <DataState kind="loading" />
      ) : profile.isError ? (
        <div className={styles.error}>
          偏好暂不可用。<NavLink to="/profile">查看健康资料</NavLink>
        </div>
      ) : (
        <>
          <section>
            <h3>你明确设置的</h3>
            <ul>
              {profile.data.explicit.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          </section>
          <section>
            <h3>
              <span className={styles.dot} />
              系统推测 · 待确认
            </h3>
            {profile.data.inferred.length ? (
              <ul>
                {profile.data.inferred.map((item, index) => (
                  <li key={index}>{item}</li>
                ))}
              </ul>
            ) : (
              <p>还没有可展示的偏好推测。</p>
            )}
            <p className={styles.hint}>
              {preview
                ? '切换个人健康页的“个性化示例”可审查推测效果。'
                : '推测不能覆盖明确的饮食限制。'}
            </p>
          </section>
          {profile.data.inferred.length > 0 && (
            <details className={styles.sources}>
              <summary>查看依据</summary>
              {profile.data.sources.map((source, index) => (
                <p key={index}>{source}</p>
              ))}
            </details>
          )}
        </>
      )}
      <NavLink className={styles.link} to="/chat" onClick={() => reset('health')}>
        与健康助手核对偏好
        <ArrowUpRight size={13} />
      </NavLink>
      <p className={styles.footnote}>接受一次菜谱，不代表你已经喜欢它。</p>
    </aside>
  )
}
