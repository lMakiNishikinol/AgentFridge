import { NavLink } from 'react-router'
import { Pin } from 'lucide-react'
import type { Conversation } from '@/features/chat/types/chat'
import { conversationPath } from '@/features/chat/utils/conversationId'
import { usePinConversation } from '@/features/chat/hooks/useChat'
import { cn } from '@/shared/utils/cn'
import styles from './HistoryGroup.module.css'

export default function HistoryGroup({
  conversations,
  onSelect,
}: {
  conversations: Conversation[]
  onSelect?: () => void
}) {
  const pin = usePinConversation()
  if (!conversations.length) return null
  return (
    <section className={styles.group} aria-label="历史对话">
      <ul className={styles.list}>
        {conversations.map((conversation) => (
          <li key={conversation.id} className={styles.row}>
            <NavLink
              end
              to={conversationPath(conversation.id)}
              onClick={onSelect}
              className={({ isActive }) => cn(styles.historyLink, isActive && styles.selected)}
              title={conversation.title}
              aria-label={`打开对话：${conversation.title}`}
            >
              <span>{conversation.title}</span>
            </NavLink>
            <button
              type="button"
              className={cn(styles.pinButton, conversation.pinned && styles.pinned)}
              aria-label={
                conversation.pinned
                  ? `取消置顶：${conversation.title}`
                  : `置顶：${conversation.title}`
              }
              aria-pressed={conversation.pinned}
              disabled={pin.isPending}
              onClick={() =>
                pin.mutate({
                  agent: conversation.agent,
                  id: conversation.id,
                  expectedVersion: conversation.version,
                  pinned: !conversation.pinned,
                })
              }
            >
              <Pin size={13} strokeWidth={1.5} />
            </button>
          </li>
        ))}
      </ul>
      {pin.isError && (
        <p className={styles.pinError} role="alert">
          暂时无法更改置顶状态。
        </p>
      )}
    </section>
  )
}
