import ProposalCard from '@/features/proposals/components/ProposalCard/ProposalCard'
import { NavLink, useParams } from 'react-router'
import { useEffect } from 'react'
import { Loader2, MessageSquare } from 'lucide-react'
import { z } from 'zod'
import { mainAgent } from '@/features/chat/config/agents'
import { useChatSend, useConversation } from '@/features/chat/hooks/useChat'
import { conversationPath } from '@/features/chat/utils/conversationId'
import { buildThreadMessages, visiblePending } from '@/features/chat/utils/sendState'
import { useSession } from '@/features/session/hooks/useSession'
import ChatWelcome from '@/features/chat/components/ChatWelcome/ChatWelcome'
import ChatComposer, {
  type MessageValues,
} from '@/features/chat/components/ChatComposer/ChatComposer'
import ConversationThread from '@/features/chat/components/ConversationThread/ConversationThread'
import { useAppForm } from '@/shared/forms/useAppForm'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import { Button } from '@/shared/components/ui/Button/Button'
import TaskStatus from '@/features/tasks/components/TaskStatus/TaskStatus'
import styles from './ChatPage.module.css'

const messageSchema = z.object({
  message: z
    .string()
    .trim()
    .min(1, '先写下一点想说的内容吧。')
    .max(4000, '请将消息控制在 4000 字以内。'),
})

export default function ChatPage() {
  const params = useParams<{ id: string }>()
  const activeAgent = mainAgent
  const chat = useChatSend(params.id)
  // 首条消息在 202 回执后即拿到稳定会话 id；地址栏与后续消息都用它，
  // 这样新对话在首轮运行期间就已经是“同一条会话”。
  const activeId = params.id ?? chat.createdId ?? undefined
  const conversation = useConversation(activeAgent.slug, activeId)
  const { session } = useSession()
  const form = useAppForm(messageSchema, { defaultValues: { message: '' } })
  const selected = Boolean(activeId)
  // 首条消息创建会话后只改地址栏，不重挂页面：一旦 <Navigate> 跳转，
  // useChatSend 的乐观消息与运行态会被卸载，用户消息要等回复落库才出现。
  useEffect(() => {
    if (!params.id && chat.createdId) {
      // 只同步地址栏，不做路由跳转：<Navigate>/useNavigate 会重挂页面，
      // useChatSend 的乐观消息与运行态被卸载，用户消息要等回复落库才出现。
      // eslint-disable-next-line no-restricted-properties -- 地址栏同步，不是页面导航
      window.history.replaceState(null, '', conversationPath(chat.createdId))
    }
  }, [params.id, chat.createdId])

  const send = async ({ message }: MessageValues) => {
    // 先清空输入并发起发送：用户消息已作为乐观气泡进入线程，不等请求返回。
    form.reset({ message: '' })
    void chat.send({
      agent: activeAgent.slug,
      conversationId: activeId,
      message,
      taskId: conversation.data?.taskId ?? null,
    })
  }
  const canSend = !selected || Boolean(conversation.data)
  const pending = visiblePending(chat.pending, activeId, chat.createdId)
  const running = Boolean(pending && pending.status === 'running' && !pending.settled)
  const threadVisible = selected || Boolean(pending)
  const messages = buildThreadMessages(
    conversation.data ?? null,
    pending,
    chat.now,
  )
  return (
    <main className={styles.page}>
      <title>{`${conversation.data?.title ?? activeAgent.label} · AgentFridge`}</title>
      <div className={styles.readingArea}>
        {!selected && !pending && (
          <div className={styles.welcomeArea}>
            <ChatWelcome
              agent={activeAgent}
              onPrompt={(message) => {
                form.setValue('message', message, { shouldDirty: true })
                form.setFocus('message')
              }}
            />
          </div>
        )}
        {selected && conversation.isPending && !pending && (
          <div className={styles.state} role="status">
            <Loader2 className={styles.spinner} size={22} />
            <p>正在打开这段对话…</p>
          </div>
        )}
        {selected && conversation.isError && (
          <div className={styles.state}>
            <MessageSquare size={27} />
            <h1>暂时无法读取这段对话</h1>
            <p>{requestErrorMessage(conversation.error)}</p>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                void conversation.refetch()
              }}
            >
              重新读取
            </Button>
          </div>
        )}
        {selected && conversation.isSuccess && !conversation.data && (
          <div className={styles.state}>
            <MessageSquare size={27} />
            <h1>这段对话暂时找不到了</h1>
            <p>记录可能已清除或暂不可用。</p>
            <NavLink to="/chat">开始一段新对话</NavLink>
          </div>
        )}
        {threadVisible && (
          <ConversationThread
            title={conversation.data?.title ?? ''}
            messages={messages}
            agent={activeAgent}
            preview={session.mode === 'preview'}
            onRetry={chat.retry}
          />
        )}
        {conversation.data?.proposalRefs?.map((ref) => (
          <ProposalCard key={ref} resultRef={ref} />
        ))}
      </div>
      <div className={styles.taskArea}>
        <TaskStatus taskId={conversation.data?.taskId} />
      </div>
      <ChatComposer
        form={form}
        agentName={activeAgent.label}
        preview={session.mode === 'preview'}
        disabled={!canSend || running}
        onSend={send}
      />
    </main>
  )
}
