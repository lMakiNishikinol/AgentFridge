import { useEffect, useRef } from 'react'
import type { AgentDefinition } from '@/features/chat/config/agents'
import type { ThreadMessage } from '@/features/chat/utils/sendState'
import MessageBubble from '@/features/chat/components/MessageBubble/MessageBubble'
import styles from './ConversationThread.module.css'

export default function ConversationThread({
  title,
  messages,
  agent,
  preview,
  onRetry,
}: {
  title: string
  messages: ThreadMessage[]
  agent: AgentDefinition
  preview: boolean
  onRetry?: () => void
}) {
  const bottom = useRef<HTMLDivElement>(null)
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [title, messages.length])
  return (
    <section className={styles.thread} aria-label="对话消息">
      <div className={styles.conversationTitle}>{title}</div>
      {messages.map((message) => (
        <MessageBubble
          key={message.id}
          message={message}
          agent={agent}
          preview={preview}
          onRetry={onRetry}
        />
      ))}
      <div ref={bottom} />
    </section>
  )
}
