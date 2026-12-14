import { useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { createConversationId } from '@/features/chat/utils/conversationId'
import { newOperationKey } from '@/shared/api/operationKey'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendChatGateway } from '@/features/chat/api/chatApi'
import { previewChatGateway } from '@/features/chat/preview/previewChatGateway'
import { queryKeys } from '@/shared/query/queryKeys'
import { getTask } from '@/features/tasks/api/taskApi'
import type { TaskSnapshot } from '@/features/tasks/api/taskProtocol'
import {
  SEND_FAILED_FALLBACK,
  sendErrorMessage,
  sendFailureMessage,
  taskFailureMessage,
  taskReplyText,
} from '@/features/chat/api/sendProtocol'
import {
  ELAPSED_TICK_MS,
  TASK_POLL_INTERVAL_MS,
  applyTaskStage,
  attachTaskId,
  createPendingSend,
  degradeTaskPolling,
  failPendingSend,
  settlePendingSend,
  taskOutcome,
  visiblePending,
  type PendingSend,
  type TaskOutcome,
} from '@/features/chat/utils/sendState'
import type { Conversation, SendMessageInput } from '@/features/chat/types/chat'

export function useChatGateway() {
  const { session } = useSession()
  return {
    gateway:
      session.mode === 'preview' ? previewChatGateway : backendChatGateway,
    scope: session.mode === 'preview' ? 'preview' : 'household',
  }
}

export function useConversations() {
  const { gateway, scope } = useChatGateway()
  return useQuery({
    queryKey: queryKeys.conversations(scope),
    queryFn: ({ signal }) => gateway.list(signal),
    retry: false,
  })
}

export function useConversation(agent: string, id?: string) {
  const { gateway, scope } = useChatGateway()
  return useQuery({
    queryKey: queryKeys.conversation(scope, agent, id ?? ''),
    queryFn: ({ signal }) => gateway.get(agent, id!, signal),
    enabled: Boolean(id),
    retry: false,
  })
}

interface SendAttempt {
  text: string
  conversationId?: string
  routeId: string
  operationKey: string
}

function taskNotFound(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 404
}

/**
 * 发送一条消息：立即插入用户消息与 assistant 占位气泡，POST（W08 异步受理）
 * 返回 202 后按回执的 task_id 从第一秒轮询任务状态，显示真实阶段与已用秒数。
 */
export function useChatSend(conversationId?: string) {
  const client = useQueryClient()
  const { gateway, scope } = useChatGateway()
  const [pending, setPending] = useState<PendingSend | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [createdId, setCreatedId] = useState<string | null>(null)
  const attempt = useRef<SendAttempt | null>(null)
  const retryable = useRef<SendMessageInput | null>(null)
  // 本轮所属会话与输入：任务终态时用它回读会话、拼出重试参数。
  const active = useRef<{ sessionId: string; input: SendMessageInput } | null>(null)
  // 已经结算过的 task：重放同一回执时不再重复拉取或重派发。
  const handled = useRef<string | null>(null)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  // 切到别的会话即丢弃本轮本地气泡并停止轮询；新对话落地后 activeId=createdId，仍保持可见。
  useEffect(() => {
    setPending((value) =>
      visiblePending(value, conversationId ?? createdId ?? undefined, createdId)
        ? value
        : null,
    )
  }, [conversationId, createdId])

  useEffect(() => {
    if (!pending || pending.settled || pending.status !== 'running') return
    const handle = window.setInterval(() => setNow(Date.now()), ELAPSED_TICK_MS)
    return () => window.clearInterval(handle)
  }, [pending])

  const cacheConversation = (conversation: Conversation) => {
    const key = queryKeys.conversation(
      scope,
      conversation.agent,
      conversation.id,
    )
    client.setQueryData(key, conversation)
    // 回执/终态后再拉一次会话，确认服务端最终形态（含补问回复与提案引用）。
    void client.invalidateQueries({ queryKey: key })
    if (mounted.current) setCreatedId(conversation.id)
  }

  /** 任务终态收尾：成功/补问替换占位气泡；失败/retryable 翻错误态可重试。 */
  const finishRound = async (
    outcome: Exclude<TaskOutcome, 'polling'>,
    snapshot: TaskSnapshot['data'] | null,
  ) => {
    const info = active.current
    if (outcome === 'failed') {
      if (info) retryable.current = { ...info.input, conversationId: info.sessionId }
      const message =
        taskFailureMessage(snapshot?.state ?? 'failed', snapshot?.error) ??
        SEND_FAILED_FALLBACK
      if (mounted.current)
        setPending((value) =>
          value
            ? failPendingSend(value, {
                code: snapshot?.error?.code,
                message,
              })
            : value,
        )
      return
    }
    let conversation: Conversation | null = null
    if (info) {
      try {
        conversation = await gateway.get('main', info.sessionId)
      } catch {
        // 读取失败不阻断替换：用任务结果里的 reply 兜底。
        conversation = null
      }
    }
    if (!mounted.current) return
    if (conversation) cacheConversation(conversation)
    void client.invalidateQueries({ queryKey: queryKeys.conversations(scope) })
    retryable.current = null
    const last = conversation?.messages.at(-1)
    const reply =
      last?.role === 'assistant' && last.content.trim()
        ? last.content
        : taskReplyText(snapshot?.result)
    setPending((value) => (value ? settlePendingSend(value, reply) : value))
  }

  // 任务阶段只读真实接口；连续 404 达到上限后由状态机退化为「处理中」。
  const taskId = pending?.taskId ?? null
  useEffect(() => {
    if (!taskId || !pending || pending.settled || pending.status !== 'running') return
    if (handled.current === taskId) return
    const controller = new AbortController()
    let misses = 0
    let stopped = false
    const poll = async () => {
      if (stopped || controller.signal.aborted) return
      try {
        const snapshot = await getTask(taskId, controller.signal)
        if (stopped || controller.signal.aborted || !mounted.current) return
        const outcome = taskOutcome(snapshot.data.state)
        if (outcome === 'polling') {
          setPending((value) =>
            value ? applyTaskStage(value, snapshot.data.state) : value,
          )
          return
        }
        stopped = true
        handled.current = taskId
        window.clearInterval(handle)
        await finishRound(outcome, snapshot.data)
      } catch (error) {
        if (stopped || controller.signal.aborted || !taskNotFound(error)) return
        misses += 1
        setPending((value) => (value ? degradeTaskPolling(value, misses) : value))
      }
    }
    void poll()
    const handle = window.setInterval(() => void poll(), TASK_POLL_INTERVAL_MS)
    return () => {
      stopped = true
      controller.abort()
      window.clearInterval(handle)
    }
  // 只按任务标识与终态切换重建轮询；阶段变化不应重启同一次轮询。
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, pending?.settled, pending?.status])

  const dispatch = async (input: SendMessageInput, current: SendAttempt) => {
    const startedAt = Date.now()
    const sessionId = current.conversationId ?? current.routeId
    setNow(startedAt)
    handled.current = null
    active.current = { sessionId, input: { ...input, conversationId: current.conversationId } }
    setPending(
      createPendingSend({
        key: current.operationKey,
        text: input.message.trim(),
        startedAt,
        conversationId: current.conversationId,
        // 补答沿用的既有任务标识：首个 POST 还没回来也能读真实阶段。
        taskId: input.taskId ?? null,
      }),
    )
    try {
      const result = await gateway.send({
        ...input,
        // 路由是稳定的会话 id；只有既有会话才需要先读等待回合。
        routeId: current.routeId,
        conversationId: input.conversationId,
        operationKey: current.operationKey,
      })
      // 受理成功；同一幂等键的重放由后端保证不重派发，这里只接管回执。
      attempt.current = null
      if (result.conversation) cacheConversation(result.conversation)
      const accepted = result.send
      if (!accepted) {
        // 预览模式没有真实任务：直接用会话结果结算。
        if (mounted.current)
          setPending((value) => (value ? settlePendingSend(value, null) : value))
        return
      }
      // 202 受理即代表后端已建立该会话：立刻把它作为当前会话，后续消息沿用同一路由。
      // 只等任务终态才置 createdId 会让失败/慢回合之后的发送落到新会话。
      if (mounted.current) setCreatedId(current.routeId)
      if (mounted.current)
        setPending((value) => (value ? attachTaskId(value, result.taskId) : value))
      const failure = sendFailureMessage(accepted)
      if (failure) {
        retryable.current = { ...input, conversationId: sessionId }
        if (mounted.current)
          setPending((value) =>
            value
              ? failPendingSend(value, {
                  code: accepted.error?.code,
                  message: failure,
                })
              : value,
          )
        return
      }
      if (accepted.state !== 'queued') {
        // 重放/兼容同步实现：回执已是终态，按它收尾，不再重派发。
        if (result.taskId) handled.current = result.taskId
        await finishRound(
          accepted.state === 'succeeded' ? 'succeeded' : 'waiting_user',
          null,
        )
      }
    } catch (error) {
      retryable.current = { ...input, conversationId: sessionId }
      if (mounted.current)
        setPending((value) =>
          value
            ? failPendingSend(value, { message: sendErrorMessage(error) })
            : value,
        )
    }
  }

  const send = async (input: SendMessageInput) => {
    const existing = attempt.current
    // 同一会话沿用已创建的路由：每条消息都换 route_id 会让后端把它们当成新会话，
    // 上下文（等待中的补问）永远接不上。
    const routeId =
      input.conversationId ?? createdId ?? existing?.routeId ?? createConversationId([])
    const current: SendAttempt =
      existing && existing.text === input.message && existing.conversationId === input.conversationId
        ? existing
        : {
            text: input.message,
            conversationId: input.conversationId ?? routeId,
            routeId,
            operationKey: newOperationKey(),
          }
    attempt.current = current
    await dispatch(input, current)
  }

  // 重试复用同一回合理路，但必须换新的幂等键：旧键只会重放已落库的失败回执。
  const retry = () => {
    const info = active.current
    const target = retryable.current ?? (info ? { ...info.input } : null)
    if (!target) return
    const routeId =
      info?.sessionId ?? attempt.current?.routeId ?? target.conversationId ?? createConversationId([])
    const current: SendAttempt = {
      text: target.message,
      conversationId: target.conversationId ?? routeId,
      routeId,
      operationKey: newOperationKey(),
    }
    retryable.current = { ...target, conversationId: current.conversationId }
    void dispatch(target, current)
  }

  return {
    pending,
    now,
    send,
    retry,
    createdId,
    isRunning: Boolean(pending && pending.status === 'running' && !pending.settled),
    canRetry: Boolean(pending?.failure),
  }
}

export function usePinConversation() {
  const client = useQueryClient()
  const { gateway, scope } = useChatGateway()
  return useMutation({
    mutationFn: ({
      agent,
      id,
      expectedVersion,
      pinned,
    }: {
      agent: string
      id: string
      expectedVersion: number
      pinned: boolean
    }) => gateway.pin(agent, id, { expectedVersion, pinned }),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.conversations(scope) }),
  })
}

export function useChatManagement() {
  const { gateway, scope } = useChatGateway()
  const client = useQueryClient()
  const folders = useQuery({
    queryKey: [...queryKeys.scope(scope), 'chatFolders'],
    queryFn: () => gateway.folders(),
  })
  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.conversations(scope) }),
      client.invalidateQueries({
        queryKey: [...queryKeys.scope(scope), 'chatFolders'],
      }),
    ])
    await client.invalidateQueries({
      queryKey: [...queryKeys.scope(scope), 'conversation'],
    })
  }
  const manage = useMutation({
    mutationFn: ({
      conversation,
      action,
      folderId,
    }: {
      conversation: import('../types/chat').Conversation
      action: import('../types/chat').ConversationAction
      folderId?: string | null
    }) => gateway.manage(conversation, action, folderId),
    onSuccess: refresh,
  })
  const saveFolder = useMutation({
    mutationFn: ({ id, name }: { id: string | null; name: string | null }) =>
      gateway.saveFolder(id, name),
    onSuccess: refresh,
  })
  return { folders, manage, saveFolder }
}
