import { useEffect, useRef } from 'react'
import type { Conversation } from '@/features/chat/types/chat'
import type { AgentDefinition } from '@/features/chat/config/agents'
import MessageBubble from '@/features/chat/components/MessageBubble/MessageBubble'
import styles from './ConversationThread.module.css'

export default function ConversationThread({
  conversation,
  agent,
  preview,
}: {
  conversation: Conversation
  agent: AgentDefinition
  preview: boolean
}) {
  const bottom = useRef<HTMLDivElement>(null)
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [conversation.id, conversation.messages.length])
  return (
    <section className={styles.thread} aria-label="对话消息">
      <div className={styles.conversationTitle}>{conversation.title}</div>
      {conversation.messages.map((message) => (
        <MessageBubble key={message.id} message={message} agent={agent} preview={preview} />
      ))}
      <div ref={bottom} />
    </section>
  )
}
