import { useState } from 'react'
import { NavLink } from 'react-router'
import { MoreHorizontal, Pin } from 'lucide-react'
import type {
  Conversation,
  ConversationAction,
} from '@/features/chat/types/chat'
import { conversationPath } from '@/features/chat/utils/conversationId'
import {
  useChatManagement,
  usePinConversation,
} from '@/features/chat/hooks/useChat'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import Modal from '@/shared/components/Modal/Modal'
import { Button } from '@/shared/components/ui/Button/Button'
import { cn } from '@/shared/utils/cn'
import styles from './HistoryGroup.module.css'

export default function HistoryGroup({
  conversations,
  onSelect,
  selection,
}: {
  conversations: Conversation[]
  onSelect?: () => void
  selection?: {
    ids: ReadonlySet<string>
    disabled: boolean
    onToggle: (id: string) => void
  }
}) {
  const pin = usePinConversation()
  const { folders, manage } = useChatManagement()
  const [deleting, setDeleting] = useState<Conversation | null>(null)
  const act = (
    conversation: Conversation,
    action: ConversationAction,
    folderId?: string | null,
  ) => manage.mutate({ conversation, action, folderId })
  return (
    <section className={styles.group} aria-label="历史对话">
      <ul className={styles.list}>
        {conversations.map((conversation) => (
          <li key={conversation.id} className={styles.row}>
            {selection ? (
              <label
                className={styles.checkRow}
                data-checked={selection.ids.has(conversation.id)}
              >
                <input
                  type="checkbox"
                  aria-label={`选择对话：${conversation.title}`}
                  checked={selection.ids.has(conversation.id)}
                  disabled={selection.disabled}
                  onChange={() => selection.onToggle(conversation.id)}
                />
                <span>{conversation.title}</span>
              </label>
            ) : conversation.deletedAt ? (
              <span className={styles.historyLink}>{conversation.title}</span>
            ) : (
              <NavLink
                end
                to={conversationPath(conversation.id)}
                onClick={onSelect}
                className={({ isActive }) =>
                  cn(styles.historyLink, isActive && styles.selected)
                }
                title={conversation.title}
              >
                {conversation.title}
              </NavLink>
            )}
            {!selection && (
              <>
                {!conversation.deletedAt && (
                  <button
                    type="button"
                    className={cn(
                      styles.pinButton,
                      conversation.pinned && styles.pinned,
                    )}
                    aria-label={`${conversation.pinned ? '取消置顶' : '置顶'}：${conversation.title}`}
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
                    <Pin size={13} />
                  </button>
                )}
                <details className={styles.menu}>
                  <summary aria-label={`管理对话：${conversation.title}`}>
                    <MoreHorizontal size={16} />
                  </summary>
                  <div className={styles.menuContent}>
                    {conversation.deletedAt ? (
                      <button
                        disabled={manage.isPending}
                        onClick={() => act(conversation, 'restore')}
                      >
                        恢复对话
                      </button>
                    ) : (
                      <>
                        <button
                          disabled={manage.isPending}
                          onClick={() =>
                            act(
                              conversation,
                              conversation.archived ? 'unarchive' : 'archive',
                            )
                          }
                        >
                          {conversation.archived ? '取消归档' : '归档'}
                        </button>
                        <label>
                          移动至
                          <select
                            aria-label={`移动对话：${conversation.title}`}
                            value={conversation.folderId ?? ''}
                            disabled={manage.isPending}
                            onChange={(event) =>
                              act(
                                conversation,
                                'move',
                                event.target.value || null,
                              )
                            }
                          >
                            <option value="">未分类</option>
                            {folders.data?.map((folder) => (
                              <option key={folder.id} value={folder.id}>
                                {folder.name}
                              </option>
                            ))}
                          </select>
                        </label>
                        <button
                          disabled={manage.isPending}
                          onClick={() => setDeleting(conversation)}
                        >
                          删除
                        </button>
                      </>
                    )}
                  </div>
                </details>
              </>
            )}
          </li>
        ))}
      </ul>
      {(manage.isError || pin.isError) && (
        <p className={styles.pinError} role="alert">
          {requestErrorMessage(manage.error ?? pin.error)}
        </p>
      )}
      {deleting && (
        <Modal
          title="删除这段对话？"
          description="对话将移入回收站，可随时恢复。"
          onClose={() => {
            if (!manage.isPending) setDeleting(null)
          }}
        >
          <div className={styles.confirm}>
            <Button
              variant="outline"
              disabled={manage.isPending}
              onClick={() => setDeleting(null)}
            >
              取消
            </Button>
            <Button
              variant="destructive"
              disabled={manage.isPending}
              onClick={() =>
                manage.mutate(
                  { conversation: deleting, action: 'delete' },
                  { onSuccess: () => setDeleting(null) },
                )
              }
            >
              移入回收站
            </Button>
          </div>
        </Modal>
      )}
    </section>
  )
}
