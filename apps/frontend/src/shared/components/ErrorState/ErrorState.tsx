import { useEffect, useId, useRef } from 'react'
import { NavLink } from 'react-router'
import styles from './ErrorState.module.css'

interface ErrorStateProps {
  status: number
  title: string
  description: string
  requestId?: string
  onRetry?: () => void
  isRetrying?: boolean
}

export default function ErrorState({
  status,
  title,
  description,
  requestId,
  onRetry,
  isRetrying = false,
}: ErrorStateProps) {
  const titleId = useId()
  const titleRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    titleRef.current?.focus()
  }, [status, title])

  return (
    <section className={styles.errorState} aria-labelledby={titleId}>
      <div className={styles.identity}>
        <p className={styles.brand}>AgentFridge</p>
        <p className={styles.status} aria-label={`错误状态 ${status}`}>{status}</p>
      </div>
      <div className={styles.content}>
        <h1 className={styles.title} id={titleId} ref={titleRef} tabIndex={-1}>{title}</h1>
        <p className={styles.description}>{description}</p>
        {requestId && (
          <p className={styles.requestId}>问题编号：<code>{requestId}</code></p>
        )}
        <div className={styles.actions}>
          <NavLink className={styles.homeLink} to="/" replace>返回首页</NavLink>
          {onRetry && (
            <button
              className={styles.retryButton}
              type="button"
              onClick={onRetry}
              disabled={isRetrying}
              aria-busy={isRetrying}
            >
              {isRetrying ? '正在重试…' : '重新尝试'}
            </button>
          )}
        </div>
        {onRetry && <p className={styles.hint}>如果问题仍然存在，请稍后再试。</p>}
      </div>
    </section>
  )
}
