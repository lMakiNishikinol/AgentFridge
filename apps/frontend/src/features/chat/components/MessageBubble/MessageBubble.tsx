import { Loader2, Refrigerator } from 'lucide-react'
import type { AgentDefinition } from '@/features/chat/config/agents'
import { DEGRADED_LABEL, type ThreadMessage } from '@/features/chat/utils/sendState'
import { Button } from '@/shared/components/ui/Button/Button'
import { cn } from '@/shared/utils/cn'
import styles from './MessageBubble.module.css'

export default function MessageBubble({
  message,
  agent,
  preview,
  onRetry,
}: {
  message: ThreadMessage
  agent: AgentDefinition
  preview: boolean
  onRetry?: () => void
}) {
  const user = message.role === 'user'
  const pending = message.pending
  return (
    <article
      className={cn(styles.message, user && styles.user)}
      aria-label={user ? '你的消息' : `${agent.label}的回复`}
    >
      {!user && (
        <span className={styles.avatar} aria-hidden="true">
          <Refrigerator size={17} />
        </span>
      )}
      <div className={styles.content}>
        {!user && (
          <p className={styles.author}>
            {agent.label}
            {preview && <span>预览回复</span>}
          </p>
        )}
        {pending ? (
          <div className={cn(styles.pending, pending.status === 'failed' && styles.failed)}>
            {pending.status === 'failed' ? (
              <>
                <p className={styles.failure} role="alert">
                  {pending.errorMessage ?? '云端处理失败，请点重试。'}
                </p>
                <Button variant="outline" size="sm" onClick={onRetry} disabled={!pending.canRetry}>
                  重试
                </Button>
              </>
            ) : (
              <>
                <p className={styles.stage} role="status">
                  <Loader2 className={styles.spinner} size={14} aria-hidden="true" />
                  {pending.stageLabel && !pending.degraded
                    ? `${pending.stageLabel}（已 ${pending.elapsedSeconds}s）`
                    : `${DEGRADED_LABEL}（已 ${pending.elapsedSeconds}s）`}
                </p>
                <p className={styles.hint}>{pending.hint}</p>
              </>
            )}
          </div>
        ) : (
          <div className={styles.text}>{message.content}</div>
        )}
      </div>
    </article>
  )
}
