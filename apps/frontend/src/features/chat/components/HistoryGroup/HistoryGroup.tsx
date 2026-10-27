import { useState } from 'react'
import { NavLink } from 'react-router'
import { ChevronDown, FolderOpen, Pin } from 'lucide-react'
import type { AgentDefinition } from '@/features/chat/config/agents'
import type { Conversation } from '@/features/chat/types/chat'
import { conversationPath } from '@/features/chat/utils/conversationId'
import { usePinConversation } from '@/features/chat/hooks/useChat'
import { cn } from '@/shared/utils/cn'
import styles from './HistoryGroup.module.css'

export default function HistoryGroup({
  agent,
  conversations,
  searching,
  onSelect,
}: {
  agent: AgentDefinition
  conversations: Conversation[]
  searching: boolean
  onSelect?: () => void
}) {
  const [collapsed, setCollapsed] = useState(false)
  const pin = usePinConversation()
  if (!conversations.length) return null
  const open = searching || !collapsed
  return (
    <section className={styles.group} aria-label={`${agent.name}聊天记录`}>
      <button
        type="button"
        className={styles.groupButton}
        onClick={() => setCollapsed(!collapsed)}
        aria-expanded={open}
      >
        <FolderOpen size={17} strokeWidth={1.6} />
        <span>{agent.name}</span>
        <ChevronDown size={13} className={cn(styles.chevron, !open && styles.collapsed)} />
      </button>
      {open && (
        <ul className={styles.list}>
          {conversations.map((conversation) => (
            <li key={conversation.id} className={styles.row}>
              <NavLink
                end
                to={conversationPath(agent.slug, conversation.id)}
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
                onClick={() => pin.mutate({ agent: agent.slug, id: conversation.id })}
              >
                <Pin size={13} strokeWidth={1.5} />
              </button>
            </li>
          ))}
        </ul>
      )}
      {pin.isError && (
        <p className={styles.pinError} role="alert">
          暂时无法更改置顶状态。
        </p>
      )}
    </section>
  )
}
