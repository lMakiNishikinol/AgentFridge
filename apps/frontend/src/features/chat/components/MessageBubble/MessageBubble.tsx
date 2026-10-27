import { Leaf, Refrigerator } from 'lucide-react'
import type { ChatMessage } from '@/features/chat/types/chat'
import type { AgentDefinition } from '@/features/chat/config/agents'
import { cn } from '@/shared/utils/cn'
import styles from './MessageBubble.module.css'

export default function MessageBubble({
  message,
  agent,
  preview,
}: {
  message: ChatMessage
  agent: AgentDefinition
  preview: boolean
}) {
  const user = message.role === 'user'
  return (
    <article
      className={cn(styles.message, user && styles.user)}
      aria-label={user ? '你的消息' : `${agent.label}的回复`}
    >
      {!user && (
        <span className={styles.avatar} aria-hidden="true">
          {agent.slug === 'health' ? <Leaf size={17} /> : <Refrigerator size={17} />}
        </span>
      )}
      <div className={styles.content}>
        {!user && (
          <p className={styles.author}>
            {agent.label}
            {preview && <span>预览回复</span>}
          </p>
        )}
        <div className={styles.text}>{message.content}</div>
      </div>
    </article>
  )
}
